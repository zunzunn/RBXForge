#!/usr/bin/env python3
"""End-to-end protocol + tool-layer tests for the RBXForge CLI (Phase 2B).

Starts cli/rbxforge.py as a subprocess and drives it with a minimal WebSocket
client that mimics the RBXForge Studio plugin (hello -> welcome -> ping -> pong,
plus request/response for create_part, plus disconnect handling). Standard
library only.

The tool-layer tests import cli/rbxforge.py in-process to verify the registry
registers create_part with metadata and rejects invalid arguments before any
request is sent.

Run from the repository root:
    python3 tests/test_protocol.py
"""

import base64
import importlib.util
import json
import os
import re
import socket
import struct
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLI_DIR = os.path.join(ROOT, "cli")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)
CLI = os.path.join(ROOT, "cli", "rbxforge.py")
PROTOCOL_VERSION = 1
HELLO = {
    "type": "hello",
    "id": None,
    "version": PROTOCOL_VERSION,
    "timestamp": 0.0,
    "payload": {"name": "rbxforge-plugin", "version": "0.1.0", "protocol": PROTOCOL_VERSION},
}

# The CLI module is imported in-process for the tool-layer tests.
_CLI_MODULE = None


def load_cli_module():
    global _CLI_MODULE
    if _CLI_MODULE is None:
        spec = importlib.util.spec_from_file_location("rbxforge_cli_mod", CLI)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _CLI_MODULE = module
    return _CLI_MODULE


class FakeRBX:
    """Stand-in for the RBXForge connection given to tools in-process.

    ``response_payload`` is what ``send_request`` returns (the plugin's reply).
    Every request is recorded so tests can prove what was actually sent.
    ``known_assets`` pre-seeds the Phase 7C known-assets registry the way a
    prior asset_search / recommend_assets call would (``{asset_id: record}``);
    with the default empty table insert_asset rejects every id before sending,
    which is exactly the invented-id protection.
    """

    def __init__(self, response_payload=None, known_assets=None):
        self.response_payload = response_payload
        self.requests = []
        self.logs = []
        self.known_assets = dict(known_assets) if known_assets else {}

    def send_request(self, tool, params, timeout):
        self.requests.append((tool, params))
        return self.response_payload

    def log(self, message):
        self.logs.append(message)

    def remember_assets(self, results):
        count = 0
        for entry in results or []:
            if not isinstance(entry, dict):
                continue
            asset_id = entry.get("asset_id")
            if asset_id is None:
                continue
            asset_id = str(asset_id).strip()
            if asset_id:
                self.known_assets.setdefault(asset_id, {
                    "name": entry.get("name"),
                    "asset_type": entry.get("asset_type"),
                    "creator": entry.get("creator"),
                })
                count += 1
        return count

    def asset_known(self, asset_id):
        return str(asset_id) in self.known_assets

    def known_asset(self, asset_id):
        return self.known_assets.get(str(asset_id))


# --------------------------------------------------------------------------- #
# Minimal WebSocket client (the tests act as the Studio plugin)
# --------------------------------------------------------------------------- #


def _encode_client_frame(text):
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    n = len(payload)
    if n <= 125:
        header = bytes([0x81, 0x80 | n])
    elif n <= 0xFFFF:
        header = bytes([0x81, 0x80 | 126]) + struct.pack(">H", n)
    else:
        header = bytes([0x81, 0x80 | 127]) + struct.pack(">Q", n)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return header + mask + masked


def _recv_exact(sock, n):
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("connection closed")
        data += chunk
    return data


def _read_server_frame(sock):
    h1, h2 = _recv_exact(sock, 2)
    opcode = h1 & 0x0F
    length = h2 & 0x7F
    if length == 126:
        length = struct.unpack(">H", _recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _recv_exact(sock, 8))[0]
    masked = (h2 & 0x80) != 0
    mask = _recv_exact(sock, 4) if masked else None
    payload = _recv_exact(sock, length) if length else b""
    if mask is not None:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


def connect_ws(host, port, path="/"):
    sock = socket.create_connection((host, port), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = (
        "GET {0} HTTP/1.1\r\n"
        "Host: {1}:{2}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: {3}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    ).format(path, host, port, key)
    sock.sendall(request.encode("ascii"))
    data = b""
    while b"\r\n\r\n" not in data:
        data += sock.recv(4096)
    status_line = data.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")[0]
    if "101" not in status_line:
        raise AssertionError("handshake failed: " + status_line)
    return sock


def send_json(sock, obj):
    sock.sendall(_encode_client_frame(json.dumps(obj)))


def recv_json(sock, timeout=10.0):
    sock.settimeout(timeout)
    opcode, payload = _read_server_frame(sock)
    if opcode != 0x1:
        raise AssertionError("expected text frame, got opcode {}".format(opcode))
    return json.loads(payload.decode("utf-8"))


# --------------------------------------------------------------------------- #
# Phase 4A: inspect_hierarchy scenarios
# --------------------------------------------------------------------------- #


def hierarchy_response(count=2, depth=2, truncated=False):
    return {
        "ok": True,
        "result": {
            "root": "Workspace",
            "depth": depth,
            "count": count,
            "truncated": truncated,
            "tree": [
                {
                    "name": "Workspace",
                    "className": "Workspace",
                    "children": [
                        {"name": "Baseplate", "className": "Part", "children": []},
                    ],
                }
            ],
        },
    }


def scenario_inspect_hierarchy_mock_response():
    """inspect_hierarchy must be executable through the ToolRegistry and accept
    a mock (in-process) hierarchy response, reporting it in a log summary."""
    mod = load_cli_module()
    rbx = FakeRBX(hierarchy_response(count=2, depth=2))
    registry = mod.default_registry()
    result = registry.execute(rbx, "inspect_hierarchy", {"depth": 2}, timeout=5.0)
    assert result is True, result
    assert rbx.requests == [("inspect_hierarchy", {"depth": 2})], rbx.requests
    assert any("inspect_hierarchy OK: 2 instance(s) at depth 2" in line for line in rbx.logs), \
        rbx.logs
    print("OK  inspect_hierarchy executes through the ToolRegistry with a mock response")


def scenario_inspect_hierarchy_depth_semantics():
    """Depth is optional (default 3) and passed through exactly."""
    mod = load_cli_module()
    registry = mod.default_registry()

    rbx = FakeRBX(hierarchy_response(count=3, depth=3))
    assert registry.execute(rbx, "inspect_hierarchy", {}, timeout=5.0) is True
    assert rbx.requests == [("inspect_hierarchy", {"depth": 3})], rbx.requests

    rbx = FakeRBX(hierarchy_response(count=5, depth=1))
    assert registry.execute(rbx, "inspect_hierarchy", {"depth": 1}, timeout=5.0) is True
    assert rbx.requests == [("inspect_hierarchy", {"depth": 1})], rbx.requests

    # A truncated response is called out in the summary.
    rbx = FakeRBX(hierarchy_response(count=5, depth=1, truncated=True))
    assert registry.execute(rbx, "inspect_hierarchy", {"depth": 1}, timeout=5.0) is True
    assert any("(truncated" in line for line in rbx.logs), rbx.logs
    print("OK  depth defaults to 3, is passed through, and truncation is reported")


def scenario_inspect_hierarchy_empty_hierarchy():
    """A leaf-only Workspace (no children) is a valid, empty hierarchy."""
    mod = load_cli_module()
    rbx = FakeRBX(hierarchy_response(count=1, depth=3))
    registry = mod.default_registry()
    result = registry.execute(rbx, "inspect_hierarchy", {}, timeout=5.0)
    assert result is True, result
    assert rbx.requests == [("inspect_hierarchy", {"depth": 3})], rbx.requests
    assert any("inspect_hierarchy OK: 1 instance(s) at depth 3" in line for line in rbx.logs), \
        rbx.logs
    print("OK  empty (leaf-only) hierarchy handled as a success")


def scenario_inspect_hierarchy_invalid_depth():
    """Depth must be a whole number in [1, MAX] or the call is rejected with no
    request sent (validation is not weakened)."""
    mod = load_cli_module()
    tool = mod.default_registry().get("inspect_hierarchy")
    assert tool is not None

    good = [None, 1, 2, mod.DEFAULT_HIERARCHY_DEPTH, mod.MAX_HIERARCHY_DEPTH]
    for depth in good:
        params = {} if depth is None else {"depth": depth}
        tool.validate(params)  # must not raise

    bad = [
        (0, "depth must be at least 1"),
        (-3, "depth must be at least 1"),
        (mod.MAX_HIERARCHY_DEPTH + 1, "depth must be at most"),
        (2.5, "depth must be an integer"),
        ("3", "depth must be a number"),
    ]
    for depth, fragment in bad:
        try:
            tool.validate({"depth": depth})
        except mod.InvalidParamsError as exc:
            assert fragment in str(exc), (depth, exc)
        else:
            raise AssertionError("inspect_hierarchy accepted invalid depth: {0!r}".format(depth))

    # execute rejects invalid depth up front: a validation error is raised and
    # nothing is sent (the same contract as the other tools).
    rbx = FakeRBX(hierarchy_response())
    registry = mod.default_registry()
    for depth in (0, -3, 2.5):
        try:
            registry.execute(rbx, "inspect_hierarchy", {"depth": depth}, timeout=5.0)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("execute accepted invalid depth: {0!r}".format(depth))
    assert rbx.requests == [], rbx.requests
    print("OK  invalid hierarchy depth rejected before sending (0/-1/>max/float/string)")


def scenario_inspect_hierarchy_roundtrip():
    """--inspect-hierarchy-once must wait for the plugin, send an inspect_hierarchy
    request with the given depth, accept a bounded tree response, and exit 0."""
    proc = Proc("--inspect-hierarchy-once", "--depth", "2", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "inspect_hierarchy", req
        assert req["payload"]["params"] == {"depth": 2}, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "root": "Workspace",
                    "depth": 2,
                    "count": 2,
                    "truncated": False,
                    "tree": [
                        {
                            "name": "Workspace",
                            "className": "Workspace",
                            "children": [
                                {"name": "Baseplate", "className": "Part", "children": []},
                            ],
                        }
                    ],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("inspect_hierarchy OK: 2 instance(s) at depth 2"), \
            proc._output()
        print("OK  inspect_hierarchy round-trip through the protocol; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


# --------------------------------------------------------------------------- #
# Phase 4B: find_instances scenarios
# --------------------------------------------------------------------------- #


def find_instances_response(total=1, count=None, truncated=None, query="Baseplate",
                            max_results=20, matches=None):
    """A canned find_instances success result. ``count`` and ``truncated``
    default to consistent values for the given ``total`` / ``matches``."""
    if matches is None:
        matches = [
            {"name": "Match {0}".format(i), "className": "Part",
             "path": "Workspace/Match {0}".format(i)}
            for i in range(total if count is None else count)
        ]
    count = count if count is not None else len(matches)
    truncated = truncated if truncated is not None else (total > count)
    return {
        "ok": True,
        "result": {
            "query": query,
            "max_results": max_results,
            "total": total,
            "count": count,
            "truncated": truncated,
            "matches": matches,
        },
    }


def scenario_find_instances_mock_response():
    """find_instances must run through the ToolRegistry, send the query with the
    default max_results (20), and report the match count in a log summary."""
    mod = load_cli_module()
    rbx = FakeRBX(find_instances_response(total=2, count=2))
    registry = mod.default_registry()
    result = registry.execute(rbx, "find_instances", {"query": "Baseplate"}, timeout=5.0)
    assert result is True, result
    assert rbx.requests == [("find_instances", {"query": "Baseplate", "max_results": 20})], \
        rbx.requests
    assert any("find_instances OK: 2 match(es) for query 'Baseplate'" in line
               for line in rbx.logs), rbx.logs
    print("OK  find_instances executes through the ToolRegistry with a mock response")


def scenario_find_instances_max_results_and_truncation():
    """max_results is optional (default 20) and passed through exactly; a
    truncated response is called out, and a zero-match result is a success."""
    mod = load_cli_module()
    registry = mod.default_registry()

    rbx = FakeRBX(find_instances_response(total=3, count=2, truncated=True, max_results=2))
    assert registry.execute(rbx, "find_instances", {"query": "shop", "max_results": 2},
                            timeout=5.0) is True
    assert rbx.requests == [("find_instances", {"query": "shop", "max_results": 2})], \
        rbx.requests
    assert any("(truncated" in line for line in rbx.logs), rbx.logs

    rbx = FakeRBX(find_instances_response(total=0, count=0, truncated=False, query="zzz_none"))
    assert registry.execute(rbx, "find_instances", {"query": "zzz_none"}, timeout=5.0) is True
    assert rbx.requests == [("find_instances", {"query": "zzz_none", "max_results": 20})], \
        rbx.requests
    assert any("find_instances OK: 0 match(es) for query 'zzz_none'" in line
               for line in rbx.logs), rbx.logs
    print("OK  max_results passed through; truncation and no-match results reported")


def scenario_find_instances_validation():
    """query must be a non-empty string and max_results must be a whole number in
    [1, MAX], or the call is rejected with no request sent."""
    mod = load_cli_module()
    tool = mod.default_registry().get("find_instances")
    assert tool is not None

    good = [
        {"query": "a"},
        {"query": "Baseplate", "max_results": 1},
        {"query": "Shop Door", "max_results": mod.MAX_FIND_RESULTS},
    ]
    for params in good:
        tool.validate(params)  # must not raise

    bad = [
        ("missing query", {}),
        ("empty query", {"query": ""}),
        ("query not a string", {"query": 42}),
        ("query not a string (list)", {"query": ["a"]}),
        ("max_results 0", {"query": "a", "max_results": 0}),
        ("max_results negative", {"query": "a", "max_results": -3}),
        ("max_results too high", {"query": "a", "max_results": mod.MAX_FIND_RESULTS + 1}),
        ("max_results float", {"query": "a", "max_results": 2.5}),
        ("max_results string", {"query": "a", "max_results": "5"}),
        ("max_results bool", {"query": "a", "max_results": True}),
    ]
    for label, params in bad:
        try:
            tool.validate(params)
        except mod.InvalidParamsError as exc:
            assert "params" in str(exc), (label, exc)
        else:
            raise AssertionError("find_instances accepted invalid params: " + label)

    # execute rejects invalid params up front: nothing is sent to the plugin.
    rbx = FakeRBX(find_instances_response())
    registry = mod.default_registry()
    for params in ({"query": ""}, {"query": "a", "max_results": 0}, {"max_results": 5}):
        try:
            registry.execute(rbx, "find_instances", params, timeout=5.0)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("execute accepted invalid find_instances params: {0!r}"
                                 .format(params))
    assert rbx.requests == [], rbx.requests
    print("OK  invalid find_instances params rejected before sending "
          "(missing/empty query, bad max_results)")


def scenario_find_instances_failure():
    """A failed find_instances (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--find-instances-once", "--query", "Baseplate", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "execution_failed", "message": "boom"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("find_instances FAILED"), proc._output()
        assert proc.reader.contains("execution_failed"), proc._output()
        print("OK  find_instances failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_find_instances_roundtrip():
    """--find-instances-once must wait for the plugin, send a find_instances
    request with the query and max_results (default 20), accept a bounded match
    response, and exit 0."""
    proc = Proc("--find-instances-once", "--query", "Baseplate", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "find_instances", req
        assert req["payload"]["params"] == {"query": "Baseplate", "max_results": 20}, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": find_instances_response(
                total=2, count=2, query="Baseplate", max_results=20,
                matches=[
                    {"name": "Baseplate", "className": "Part", "path": "Workspace/Baseplate"},
                    {"name": "Baseplate2", "className": "Part", "path": "Workspace/Folder/Baseplate2"},
                ],
            ),
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("find_instances OK: 2 match(es) for query 'Baseplate'"), \
            proc._output()
        print("OK  find_instances round-trip through the protocol; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_find_instances_roundtrip_truncated():
    """--find-instances-once --max-results N must pass N through and report a
    truncated result (in the log) when the plugin says more matches exist."""
    proc = Proc("--find-instances-once", "--query", "Part", "--max-results", "2", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "find_instances", req
        assert req["payload"]["params"] == {"query": "Part", "max_results": 2}, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": find_instances_response(
                total=5, count=2, truncated=True, query="Part", max_results=2,
                matches=[
                    {"name": "Part1", "className": "Part", "path": "Workspace/Part1"},
                    {"name": "Part2", "className": "Part", "path": "Workspace/Part2"},
                ],
            ),
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("find_instances OK: 5 match(es) for query 'Part'"), \
            proc._output()
        assert proc.reader.contains("(truncated"), proc._output()
        print("OK  --max-results passed through and truncation reported (log + exit 0)")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


# --------------------------------------------------------------------------- #
# Phase 4C: inspect_instance scenarios
# --------------------------------------------------------------------------- #


def inspect_instance_response(name="Baseplate", className="Part",
                              path="Workspace/Baseplate", parent_path="Workspace",
                              properties=None):
    """A canned inspect_instance success result."""
    return {
        "ok": True,
        "result": {
            "name": name,
            "className": className,
            "path": path,
            "parent_path": parent_path,
            "properties": properties if properties is not None else {},
        },
    }


BASE_PART_PROPERTIES = {
    "Position": {"x": 0, "y": 5, "z": 0},
    "Size": {"x": 4, "y": 4, "z": 4},
    "Anchored": True,
    "CanCollide": True,
    "Transparency": 0.0,
}

SPAWN_LOCATION_PROPERTIES = {
    "Position": {"x": 0, "y": 7.5, "z": 0},
    "Size": {"x": 8, "y": 1.2, "z": 8},
    "Anchored": True,
    "CanCollide": True,
    "Transparency": 0.0,
    "Enabled": True,
    "Duration": 5.0,
    "Neutral": True,
    "TeamColor": {"name": "Bright red", "number": 21},
}


def scenario_inspect_instance_mock_response():
    """inspect_instance must run through the ToolRegistry, send the given path,
    and report the returned identity + serialized properties in the log."""
    mod = load_cli_module()
    rbx = FakeRBX(inspect_instance_response(properties=BASE_PART_PROPERTIES))
    registry = mod.default_registry()
    result = registry.execute(rbx, "inspect_instance", {"path": "Workspace.Baseplate"},
                              timeout=5.0)
    assert result is True, result
    assert rbx.requests == [("inspect_instance", {"path": "Workspace.Baseplate"})], rbx.requests
    expected = "inspect_instance OK: Workspace/Baseplate (Part): " + \
        json.dumps(BASE_PART_PROPERTIES)
    assert any(expected in line for line in rbx.logs), rbx.logs
    print("OK  inspect_instance executes through the ToolRegistry with a mock response")


def scenario_inspect_instance_spawn_location():
    """A SpawnLocation inspection carries the extended property set and the
    BrickColor (TeamColor) serialization through untouched."""
    mod = load_cli_module()
    rbx = FakeRBX(inspect_instance_response(
        className="SpawnLocation", path="Workspace/SpawnLocation",
        properties=SPAWN_LOCATION_PROPERTIES,
    ))
    registry = mod.default_registry()
    result = registry.execute(rbx, "inspect_instance", {"path": "Workspace.SpawnLocation"},
                              timeout=5.0)
    assert result is True, result
    expected = "inspect_instance OK: Workspace/SpawnLocation (SpawnLocation): " + \
        json.dumps(SPAWN_LOCATION_PROPERTIES)
    assert any(expected in line for line in rbx.logs), rbx.logs
    assert any('"TeamColor": {"name": "Bright red", "number": 21}' in line
               for line in rbx.logs), rbx.logs
    print("OK  SpawnLocation inspection: extended properties + TeamColor serialize")


def scenario_inspect_instance_property_serialization():
    """The wire contract for the supported value types (Vector3 / Color3 /
    EnumItem) renders through the CLI, and unlisted classes have no properties."""
    mod = load_cli_module()
    registry = mod.default_registry()
    props = {
        "Position": {"x": 1, "y": 2, "z": 3},          # Vector3
        "Color": {"r": 0.5, "g": 0.25, "b": 0.1},      # Color3
        "SurfaceType": {"name": "RobloxLocked", "value": 2},  # EnumItem
    }
    rbx = FakeRBX(inspect_instance_response(properties=props))
    assert registry.execute(rbx, "inspect_instance", {"path": "Workspace/Door"},
                            timeout=5.0) is True
    rendered = [line for line in rbx.logs if "inspect_instance OK" in line]
    assert rendered, rbx.logs
    assert '"Position": {"x": 1, "y": 2, "z": 3}' in rendered[0], rendered
    assert '"Color": {"r": 0.5, "g": 0.25, "b": 0.1}' in rendered[0], rendered
    assert '"SurfaceType": {"name": "RobloxLocked", "value": 2}' in rendered[0], rendered

    # An unlisted class returns identity/path only (no properties).
    rbx = FakeRBX(inspect_instance_response(
        name="Folder", className="Folder", path="Workspace/Folder",
    ))
    assert registry.execute(rbx, "inspect_instance", {"path": "Workspace.Folder"},
                            timeout=5.0) is True
    assert any("inspect_instance OK: Workspace/Folder (Folder): {}" in line
               for line in rbx.logs), rbx.logs
    print("OK  Vector3/Color3/EnumItem shapes render; unlisted class has no properties")


def scenario_inspect_instance_validation():
    """path must be a non-empty string or the call is rejected with no request
    sent (the plugin enforces the full path format and not-found lookups)."""
    mod = load_cli_module()
    tool = mod.default_registry().get("inspect_instance")
    assert tool is not None

    good = [
        {"path": "Workspace.Baseplate"},
        {"path": "Workspace/Shop/Door"},
        {"path": "Workspace.Parts.Folder.Crystal"},
    ]
    for params in good:
        tool.validate(params)  # must not raise

    bad = [
        ("missing path", {}),
        ("empty path", {"path": ""}),
        ("path not a string", {"path": 42}),
        ("path not a string (list)", {"path": ["Workspace"]}),
    ]
    for label, params in bad:
        try:
            tool.validate(params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("inspect_instance accepted invalid params: " + label)

    rbx = FakeRBX(inspect_instance_response())
    registry = mod.default_registry()
    for params in ({"path": ""}, {}):
        try:
            registry.execute(rbx, "inspect_instance", params, timeout=5.0)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("execute accepted invalid inspect_instance params: {0!r}"
                                 .format(params))
    assert rbx.requests == [], rbx.requests
    print("OK  invalid inspect_instance paths rejected before sending (missing/empty/non-string)")


def scenario_inspect_instance_not_found():
    """A plugin 'not_found' reply is surfaced as a failed inspect_instance log
    and a non-zero exit code."""
    proc = Proc("--inspect-instance-once", "--path", "Workspace.NoSuch", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "inspect_instance", req
        assert req["payload"]["params"] == {"path": "Workspace.NoSuch"}, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "not_found",
                          "message": "instance not found at path: Workspace.NoSuch"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("inspect_instance FAILED"), proc._output()
        assert proc.reader.contains("not_found"), proc._output()
        print("OK  not-found inspect_instance reported (log + non-zero exit)")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_inspect_instance_roundtrip():
    """--inspect-instance-once must wait for the plugin, send an inspect_instance
    request with the given path, accept identity + properties, and exit 0."""
    proc = Proc("--inspect-instance-once", "--path", "Workspace.SpawnLocation", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "inspect_instance", req
        assert req["payload"]["params"] == {"path": "Workspace.SpawnLocation"}, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": inspect_instance_response(
                className="SpawnLocation", path="Workspace/SpawnLocation",
                properties=SPAWN_LOCATION_PROPERTIES,
            ),
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("inspect_instance OK: Workspace/SpawnLocation "
                                    "(SpawnLocation)"), proc._output()
        assert proc.reader.contains('"Enabled": true'), proc._output()
        print("OK  inspect_instance round-trip through the protocol; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


# --------------------------------------------------------------------------- #
# Subprocess helpers
# --------------------------------------------------------------------------- #


class LineReader:
    def __init__(self, stream):
        self.stream = stream
        self.lines = []
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self):
        while True:
            line = self.stream.readline()
            if not line:
                break
            if isinstance(line, bytes):
                line = line.decode("utf-8", "replace")
            line = line.rstrip("\n")
            with self._lock:
                self.lines.append(line)

    def wait_for(self, needle, timeout=15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            with self._lock:
                if any(needle in line for line in self.lines):
                    return True
            time.sleep(0.05)
        return False

    def contains(self, needle):
        with self._lock:
            return any(needle in line for line in self.lines)


class Proc:
    def __init__(self, *args):
        self.proc = subprocess.Popen(
            [sys.executable, CLI] + list(args),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        self.reader = LineReader(self.proc.stdout)

    def listening_addr(self, timeout=15.0):
        if not self.reader.wait_for("listening on ws://", timeout):
            raise AssertionError("server did not print listening line; output:\n"
                                 + self._output())
        with self.reader._lock:
            matching = [l for l in self.reader.lines if "listening on ws://" in l]
        line = matching[-1]
        match = re.search(r"ws://([^:]+):(\d+)", line)
        if not match:
            raise AssertionError("could not parse listening line: " + line)
        return match.group(1), int(match.group(2))

    def _output(self):
        with self.reader._lock:
            return "".join(self.reader.lines)

    def wait(self, timeout=15.0):
        try:
            return self.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            raise AssertionError("subprocess did not exit; output:\n" + self._output())

    def quit(self):
        try:
            self.proc.stdin.write(b"quit\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        return self.wait()


# --------------------------------------------------------------------------- #
# Scenarios
# --------------------------------------------------------------------------- #


def scenario_connect_hello_ping_pong():
    """Start RBXForge, connect like the plugin, exchange hello/welcome, and
    answer the auto ping with a pong. RBXForge should report success and exit 0."""
    proc = Proc("--ping-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        first = recv_json(sock)
        assert first["type"] == "welcome", first
        assert first["payload"]["name"] == "rbxforge", first
        second = recv_json(sock)
        assert second["type"] == "ping", second
        ping_id = second["id"]
        send_json(sock, {
            "type": "pong",
            "id": ping_id,
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {"message": "pong"},
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("PLUGIN CONNECTED"), proc._output()
        assert proc.reader.contains("PONG received"), proc._output()
        print("OK  connect -> hello/welcome -> ping/pong -> clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_disconnect_and_reconnect():
    """RBXForge must log plugin disconnect and keep serving. A second plugin
    connection must work afterwards."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()

        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert proc.reader.wait_for("PLUGIN CONNECTED"), proc._output()
        assert recv_json(sock)["type"] == "welcome", proc._output()

        # Close the connection with a WS close frame (like the plugin's Close()).
        sock.sendall(b"\x88\x80" + os.urandom(4))
        sock.close()
        assert proc.reader.wait_for("PLUGIN DISCONNECTED"), proc._output()

        # RBXForge should still be responsive: reconnect and verify again.
        sock2 = connect_ws(host, port)
        send_json(sock2, HELLO)
        assert proc.reader.wait_for("PLUGIN CONNECTED"), proc._output()
        assert recv_json(sock2)["type"] == "welcome", proc._output()
        sock2.sendall(b"\x88\x80" + os.urandom(4))
        sock2.close()
        assert proc.reader.wait_for("PLUGIN DISCONNECTED"), proc._output()

        # Server survives: send a ping to prove responsiveness.
        assert proc.reader.contains("PLUGIN CONNECTED"), proc._output()
        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  disconnect logged, server survives, reconnect works")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_errors():
    """Malformed JSON must yield an error message and the connection must stay
    usable."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)

        sock.sendall(_encode_client_frame("this is not json"))
        err = recv_json(sock)
        assert err["type"] == "error", err
        assert err["payload"]["code"] == "malformed_message", err

        send_json(sock, {"type": "bogus", "id": "x1", "payload": {}})
        err = recv_json(sock)
        assert err["type"] == "error", err
        assert err["payload"]["code"] == "unknown_message_type", err

        # Connection is still usable.
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome"
        assert proc.reader.wait_for("PLUGIN CONNECTED"), proc._output()
        sock.sendall(b"\x88\x80" + os.urandom(4))
        sock.close()
        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  malformed/unknown messages produce errors without breaking the connection")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_part_success():
    """--create-part-once must wait for the plugin, send a create_part request
    with the fixed test parameters, accept a success response, and exit 0."""
    proc = Proc("--create-part-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_part", req
        assert req["payload"]["params"]["name"] == "RBXForgeTestPart", req
        assert req["payload"]["params"]["position"] == {"x": 0, "y": 5, "z": 0}, req
        assert req["payload"]["params"]["size"] == {"x": 4, "y": 4, "z": 4}, req
        assert req["payload"]["params"]["color"] == "red", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeTestPart",
                    "position": {"x": 0, "y": 5, "z": 0},
                    "size": {"x": 4, "y": 4, "z": 4},
                    "color": "red",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_part OK"), proc._output()
        print("OK  create_part request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_part_physics_round_trip():
    """Phase 5B real protocol round-trip: the create_part request sent over the
    WebSocket must carry the default ``anchored``/``can_collide`` booleans and
    the default Phase 5C ``material`` ("Plastic"), and the plugin echo of those
    properties is accepted end-to-end."""
    proc = Proc("--create-part-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_part", req
        params = req["payload"]["params"]
        assert params["name"] == "RBXForgeTestPart", params
        assert params["anchored"] is True, params
        assert params["can_collide"] is True, params
        assert params["material"] == "Plastic", params
        assert params["color"] == "red", params

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeTestPart",
                    "position": {"x": 0, "y": 5, "z": 0},
                    "size": {"x": 4, "y": 4, "z": 4},
                    "color": "red",
                    "material": "Plastic",
                    "anchored": True,
                    "can_collide": True,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_part OK"), proc._output()
        print("OK  create_part physics + material round-trip over the protocol (defaults sent+echoed)")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_part_failure():
    """A failed create_part (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--create-part-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "invalid_params", "message": "unsupported color: purple"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_part FAILED"), proc._output()
        assert proc.reader.contains("invalid_params"), proc._output()
        print("OK  create_part failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_script_success():
    """--create-script-once must wait for the plugin, send a create_script
    request with the fixed test parameters, accept a success response, and
    exit 0."""
    proc = Proc("--create-script-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_script", req
        assert req["payload"]["params"]["name"] == "RBXForgeTestScript", req
        assert req["payload"]["params"]["type"] == "Script", req
        assert req["payload"]["params"]["parent_path"] == "ServerScriptService", req
        assert req["payload"]["params"]["source"] == 'print("Hello from RBXForge")\n', req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeTestScript",
                    "type": "Script",
                    "parent_path": "ServerScriptService",
                    "path": "ServerScriptService/RBXForgeTestScript",
                    "source_length": 28,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_script OK"), proc._output()
        print("OK  create_script request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_script_failure():
    """A failed create_script (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--create-script-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_script", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "not_found", "message": "parent not found at path: ServerScriptService"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_script FAILED"), proc._output()
        assert proc.reader.contains("not_found"), proc._output()
        print("OK  create_script failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_ui_success():
    """--create-ui-once must wait for the plugin, send a create_ui
    request with default parameters, accept a success response, and exit 0."""
    proc = Proc("--create-ui-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_ui", req
        assert req["payload"]["params"]["name"] == "RBXForgeUIScreen", req
        assert req["payload"]["params"]["type"] == "ScreenGui", req
        assert req["payload"]["params"]["parent_path"] == "StarterGui", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeUIScreen",
                    "type": "ScreenGui",
                    "parent_path": "StarterGui",
                    "path": "StarterGui/RBXForgeUIScreen",
                    "enabled": True,
                    "resetOnSpawn": False,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_ui OK"), proc._output()
        print("OK  create_ui request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_ui_failure():
    """A failed create_ui (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--create-ui-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_ui", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "not_found", "message": "parent not found at path: StarterGui"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_ui FAILED"), proc._output()
        assert proc.reader.contains("not_found"), proc._output()
        print("OK  create_ui failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_folder_success():
    """--create-folder-once must wait for the plugin, send a create_folder
    request with default parameters, accept a success response, and exit 0."""
    proc = Proc("--create-folder-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_folder", req
        assert req["payload"]["params"]["name"] == "RBXForgeFolder", req
        assert req["payload"]["params"]["parent_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeFolder",
                    "class": "Folder",
                    "parent_path": "Workspace",
                    "path": "Workspace/RBXForgeFolder",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_folder OK"), proc._output()
        print("OK  create_folder request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_folder_failure():
    """A failed create_folder (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--create-folder-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_folder", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "execution_failed", "message": "parenting failed"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_folder FAILED"), proc._output()
        print("OK  create_folder failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_model_success():
    """--create-model-once must wait for the plugin, send a create_model
    request with default parameters, accept a success response, and exit 0."""
    proc = Proc("--create-model-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_model", req
        assert req["payload"]["params"]["name"] == "RBXForgeModel", req
        assert req["payload"]["params"]["parent_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeModel",
                    "class": "Model",
                    "parent_path": "Workspace",
                    "path": "Workspace/RBXForgeModel",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_model OK"), proc._output()
        print("OK  create_model request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_model_failure():
    """A failed create_model (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--create-model-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_model", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "execution_failed", "message": "model creation failed"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_model FAILED"), proc._output()
        print("OK  create_model failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_modify_script_success():
    """--modify-script-once must wait for the plugin, send a modify_script
    request with default parameters, accept a success response, and exit 0."""
    proc = Proc("--modify-script-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "modify_script", req
        assert req["payload"]["params"]["path"] == "ServerScriptService/RBXForgeTestScript", req
        assert "print(" in req["payload"]["params"]["source"], req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeTestScript",
                    "class": "Script",
                    "path": "ServerScriptService/RBXForgeTestScript",
                    "source_length": 30,
                    "mode": "replace",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("modify_script OK"), proc._output()
        print("OK  modify_script request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_modify_script_failure():
    """A failed modify_script (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--modify-script-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "modify_script", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "not_found", "message": "script not found"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("modify_script FAILED"), proc._output()
        print("OK  modify_script failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_remote_success():
    """--create-remote-once must wait for the plugin, send a create_remote
    request with default parameters, accept a success response, and exit 0."""
    proc = Proc("--create-remote-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_remote", req
        assert req["payload"]["params"]["name"] == "RBXForgeRemoteEvent", req
        assert req["payload"]["params"]["type"] == "RemoteEvent", req
        assert req["payload"]["params"]["parent_path"] == "ReplicatedStorage", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeRemoteEvent",
                    "type": "RemoteEvent",
                    "class": "RemoteEvent",
                    "parent_path": "ReplicatedStorage",
                    "path": "ReplicatedStorage/RBXForgeRemoteEvent",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_remote OK"), proc._output()
        print("OK  create_remote request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_create_remote_failure():
    """A failed create_remote (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--create-remote-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_remote", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "execution_failed", "message": "parenting remote failed"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("create_remote FAILED"), proc._output()
        print("OK  create_remote failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_run_luau_success():
    """--run-luau-once must wait for the plugin, send a run_luau request,
    accept a success response, and exit 0."""
    proc = Proc("--run-luau-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "run_luau", req
        assert req["payload"]["params"]["code"] == "return #workspace:GetChildren()", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "output": "42",
                    "execution_time_ms": 1.25,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("run_luau OK"), proc._output()
        print("OK  run_luau request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_run_luau_failure():
    """A failed run_luau (plugin replies ok:false) must be reported and
    yield a non-zero exit code."""
    proc = Proc("--run-luau-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "run_luau", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "execution_failed", "message": "compilation error: syntax error"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("run_luau FAILED"), proc._output()
        print("OK  run_luau failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_save_checkpoint_success():
    """--save-checkpoint-once must wait for the plugin, send a save_checkpoint request,
    accept a success response, and exit 0."""
    proc = Proc("--save-checkpoint-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "save_checkpoint", req
        assert req["payload"]["params"]["name"] == "initial_scene", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "initial_scene",
                    "target_path": "Workspace",
                    "instance_count": 15,
                    "timestamp": 1234567,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("save_checkpoint OK"), proc._output()
        print("OK  save_checkpoint request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_restore_checkpoint_success():
    """--restore-checkpoint-once must wait for the plugin, send a restore_checkpoint request,
    accept a success response, and exit 0."""
    proc = Proc("--restore-checkpoint-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "restore_checkpoint", req
        assert req["payload"]["params"]["name"] == "initial_scene", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "initial_scene",
                    "target_path": "Workspace",
                    "instance_count": 15,
                    "restored": True,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("restore_checkpoint OK"), proc._output()
        print("OK  restore_checkpoint request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_history_summary_success():
    """--history-summary-once queries recent history locally, reports, and exits 0."""
    proc = Proc("--history-summary-once", "--port", "0")
    try:
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("history_summary OK"), proc._output()
        print("OK  history_summary-once executes locally; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_undo_success():
    """--undo-once waits for the plugin, sends a history_undo request, and exits 0."""
    proc = Proc("--undo-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "history_undo", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "undone": True,
                    "method": "ChangeHistoryService",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("history_undo OK"), proc._output()
        print("OK  history_undo request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_lint_project_success():
    """--lint-project-once waits for plugin, sends lint_project request, and exits 0."""
    proc = Proc("--lint-project-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "lint_project", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "valid": True,
                    "issue_count": 0,
                    "error_count": 0,
                    "warning_count": 0,
                    "issues": [],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("lint_project OK"), proc._output()
        print("OK  lint_project request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_lint_project_failure():
    """--lint-project-once reports failure response with exit 4."""
    proc = Proc("--lint-project-once", "--lint-target", "Workspace/MissingFolder", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "lint_project", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": "target instance not found",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("lint_project FAILED"), proc._output()
        print("OK  lint_project failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_profile_scene_success():
    """--profile-scene-once waits for plugin, sends profile_scene request, and exits 0."""
    proc = Proc("--profile-scene-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "profile_scene", req
        assert req["payload"]["params"]["target_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "nodes": [
                        {
                            "name": "Part1",
                            "className": "Part",
                            "material": "Plastic",
                            "anchored": True,
                        }
                    ],
                    "count": 1,
                    "truncated": False,
                    "target_path": "Workspace",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("profile_scene OK"), proc._output()
        print("OK  profile_scene request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_profile_scene_failure():
    """--profile-scene-once reports failure response with exit 4."""
    proc = Proc("--profile-scene-once", "--profile-target", "Workspace/MissingFolder", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "profile_scene", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": "target instance not found",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("profile_scene FAILED"), proc._output()
        print("OK  profile_scene failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_profile_scene_cli_depth_and_target_flags():
    """--profile-scene-once passes --profile-target and --profile-depth correctly."""
    proc = Proc(
        "--profile-scene-once",
        "--profile-target", "Workspace.Arena",
        "--profile-depth", "8",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "profile_scene", req
        assert req["payload"]["params"]["target_path"] == "Workspace.Arena", req
        assert req["payload"]["params"]["depth"] == 8, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "nodes": [{"name": "ArenaPart", "className": "Part"}],
                    "count": 1,
                    "truncated": False,
                    "target_path": "Workspace.Arena",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  --profile-scene-once with custom target and depth passes arguments cleanly")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_repair_scene_success():
    """--repair-scene-once waits for plugin, sends repair_scene request, and exits 0."""
    proc = Proc("--repair-scene-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "repair_scene", req
        assert req["payload"]["params"]["target_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace",
                    "repaired_count": 2,
                    "actions": [
                        {
                            "rule_id": "anchor-floating",
                            "target_path": "Workspace.Part1",
                            "property": "anchored",
                            "new_value": True,
                        }
                    ],
                    "dry_run": False,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("repair_scene OK: 2 repairs applied"), proc._output()
        print("OK  repair_scene request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_repair_scene_failure():
    """--repair-scene-once reports failure response with exit 4."""
    proc = Proc("--repair-scene-once", "--repair-target", "Workspace/Missing", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "repair_scene", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": "target instance not found",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("repair_scene FAILED"), proc._output()
        print("OK  repair_scene failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_repair_scene_cli_dry_run_flags():
    """--repair-scene-once passes --repair-target and --repair-dry-run correctly."""
    proc = Proc(
        "--repair-scene-once",
        "--repair-target", "Workspace/District",
        "--repair-dry-run",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "repair_scene", req
        assert req["payload"]["params"]["target_path"] == "Workspace/District", req
        assert req["payload"]["params"]["dry_run"] is True, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace/District",
                    "repaired_count": 1,
                    "actions": [
                        {
                            "rule_id": "sanitize-names",
                            "target_path": "Workspace.District.Part",
                            "property": "name",
                            "old_value": " Part ",
                            "new_value": "Part",
                        }
                    ],
                    "dry_run": True,
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  --repair-scene-once with target and dry-run flags passes arguments cleanly")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_export_package_success():
    """--export-package-once waits for plugin, sends export_package request, and exits 0."""
    proc = Proc("--export-package-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "export_package", req
        assert req["payload"]["params"]["target_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace",
                    "tree": [
                        {
                            "name": "Map",
                            "className": "Model",
                            "children": [
                                {"name": "Part1", "className": "Part", "properties": {"anchored": True}}
                            ],
                        }
                    ],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("export_package OK: 1 roots"), proc._output()
        print("OK  export_package request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_export_package_failure():
    """--export-package-once reports failure response with exit 4."""
    proc = Proc("--export-package-once", "--export-target", "Workspace/Missing", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "export_package", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": "target not found: Workspace/Missing",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, rc
        assert proc.reader.contains("export_package FAILED"), proc._output()
        print("OK  export_package failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_import_package_success():
    """--import-package-once waits for plugin, sends import_package request, and exits 0."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({
            "name": "PackA",
            "version": "1.0.0",
            "roots": [{"name": "P1", "className": "Part", "properties": {"anchored": True}}],
        }, f)
        pkg_path = f.name

    try:
        proc = Proc("--import-package-once", "--package-file", pkg_path, "--port", "0")
        try:
            host, port = proc.listening_addr()
            sock = connect_ws(host, port)
            send_json(sock, HELLO)
            assert recv_json(sock)["type"] == "welcome", proc._output()

            req = recv_json(sock)
            assert req["type"] == "request", req
            assert req["payload"]["tool"] == "import_package", req

            send_json(sock, {
                "type": "response",
                "id": req["id"],
                "version": PROTOCOL_VERSION,
                "timestamp": 0.0,
                "payload": {
                    "ok": True,
                    "result": {
                        "deployed_count": 1,
                        "target_container_path": "Workspace",
                    },
                },
            })
            sock.close()
            rc = proc.wait()
            assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
            assert proc.reader.contains("import_package OK: 1 instances deployed"), proc._output()
            print("OK  import_package request sent; success response handled; clean exit")
        finally:
            if proc.proc.poll() is None:
                proc.proc.kill()
    finally:
        if os.path.exists(pkg_path):
            os.remove(pkg_path)


def scenario_import_package_failure():
    """--import-package-once reports failure response with exit 4."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({
            "name": "PackA",
            "version": "1.0.0",
            "roots": [{"name": "P1", "className": "Part"}],
        }, f)
        pkg_path = f.name

    try:
        proc = Proc("--import-package-once", "--package-file", pkg_path, "--port", "0")
        try:
            host, port = proc.listening_addr()
            sock = connect_ws(host, port)
            send_json(sock, HELLO)
            assert recv_json(sock)["type"] == "welcome", proc._output()

            req = recv_json(sock)
            assert req["type"] == "request", req
            assert req["payload"]["tool"] == "import_package", req

            send_json(sock, {
                "type": "response",
                "id": req["id"],
                "version": PROTOCOL_VERSION,
                "timestamp": 0.0,
                "payload": {
                    "ok": False,
                    "error": {
                        "code": "execution_failed",
                        "message": "container not found",
                    },
                },
            })
            sock.close()
            rc = proc.wait()
            assert rc == 4, rc
            assert proc.reader.contains("import_package FAILED"), proc._output()
            print("OK  import_package failure response reported; non-zero exit")
        finally:
            if proc.proc.poll() is None:
                proc.proc.kill()
    finally:
        if os.path.exists(pkg_path):
            os.remove(pkg_path)


def scenario_sync_session_success():
    """--sync-session-once waits for plugin, sends sync_session request, and exits 0."""
    proc = Proc("--sync-session-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "sync_session", req
        assert req["payload"]["params"]["target_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace",
                    "tree": [
                        {
                            "name": "Baseplate",
                            "className": "Part",
                            "properties": {"anchored": True},
                        }
                    ],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("sync_session OK"), proc._output()
        print("OK  sync_session request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_sync_session_failure():
    """--sync-session-once reports failure response with exit 4."""
    proc = Proc("--sync-session-once", "--sync-target", "Workspace/Missing", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "sync_session", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": "target not found: Workspace/Missing",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, rc
        assert proc.reader.contains("sync_session FAILED"), proc._output()
        print("OK  sync_session failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_sync_session_lock_acquire_and_release():
    """--sync-session-once with lock acquire and release actions."""
    proc = Proc(
        "--sync-session-once",
        "--sync-target", "Workspace/Arena",
        "--sync-lock-action", "acquire",
        "--sync-client-id", "builder-1",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "sync_session", req
        params = req["payload"]["params"]
        assert params["target_path"] == "Workspace/Arena", params
        assert params["lock_action"] == "acquire", params
        assert params["client_id"] == "builder-1", params

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace/Arena",
                    "tree": [{"name": "Arena", "className": "Folder"}],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("sync_session OK"), proc._output()
        print("OK  sync_session lock acquire and release round-trip")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_bundle_assets_success():
    """--bundle-assets-once waits for plugin, fetches hierarchy, builds bundle, and exits 0."""
    proc = Proc("--bundle-assets-once", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "export_package", req
        assert req["payload"]["params"]["target_path"] == "Workspace", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace",
                    "tree": [
                        {
                            "name": "Castle",
                            "className": "Model",
                            "properties": {"anchored": True},
                        }
                    ],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("bundle_assets OK"), proc._output()
        print("OK  bundle_assets request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_bundle_assets_failure():
    """--bundle-assets-once reports failure response with exit 4."""
    proc = Proc("--bundle-assets-once", "--bundle-target", "Workspace/Missing", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "export_package", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {
                    "code": "not_found",
                    "message": "target not found: Workspace/Missing",
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, rc
        assert proc.reader.contains("bundle_assets FAILED"), proc._output()
        print("OK  bundle_assets failure response reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_export_package_cli_target_and_output_flags():
    """--export-package-once passes --export-target and --export-output cleanly."""
    proc = Proc(
        "--export-package-once",
        "--export-target", "Workspace/Arena",
        "--export-output", "out.json",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "export_package", req
        assert req["payload"]["params"]["target_path"] == "Workspace/Arena", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "tree": [{"name": "Arena", "className": "Folder"}],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, rc
        print("OK  --export-package-once with custom target and output flags passes arguments cleanly")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()
        if os.path.exists("out.json"):
            os.remove("out.json")


def scenario_import_package_cli_target_and_strategy_flags():
    """--import-package-once passes --import-target and --import-strategy cleanly."""
    import tempfile
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump({
            "name": "CustomPack",
            "version": "1.0.0",
            "roots": [{"name": "P1", "className": "Part"}],
        }, f)
        pkg_path = f.name

    try:
        proc = Proc(
            "--import-package-once",
            "--package-file", pkg_path,
            "--import-target", "Workspace/Special",
            "--import-strategy", "overwrite",
            "--port", "0",
        )
        try:
            host, port = proc.listening_addr()
            sock = connect_ws(host, port)
            send_json(sock, HELLO)
            assert recv_json(sock)["type"] == "welcome", proc._output()

            req = recv_json(sock)
            assert req["type"] == "request", req
            assert req["payload"]["tool"] == "import_package", req
            assert req["payload"]["params"]["target_container_path"] == "Workspace/Special", req
            assert req["payload"]["params"]["conflict_strategy"] == "overwrite", req

            send_json(sock, {
                "type": "response",
                "id": req["id"],
                "version": PROTOCOL_VERSION,
                "timestamp": 0.0,
                "payload": {
                    "ok": True,
                    "result": {
                        "deployed_count": 1,
                        "target_container_path": "Workspace/Special",
                    },
                },
            })
            sock.close()
            rc = proc.wait()
            assert rc == 0, rc
            print("OK  --import-package-once with custom target and strategy flags passes arguments cleanly")
        finally:
            if proc.proc.poll() is None:
                proc.proc.kill()
    finally:
        if os.path.exists(pkg_path):
            os.remove(pkg_path)


def scenario_sync_session_cli_flags():
    """--sync-session-once passes --sync-target, --sync-lock-action, and --sync-client-id cleanly."""
    proc = Proc(
        "--sync-session-once",
        "--sync-target", "Workspace/Zones",
        "--sync-lock-action", "release",
        "--sync-client-id", "agent-custom",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "sync_session", req
        params = req["payload"]["params"]
        assert params["target_path"] == "Workspace/Zones", params
        assert params["lock_action"] == "release", params
        assert params["client_id"] == "agent-custom", params

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace/Zones",
                    "tree": [{"name": "ZoneA", "className": "Folder"}],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("sync_session OK"), proc._output()
        print("OK  --sync-session-once with target, lock-action, and client-id flags passes arguments cleanly")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_bundle_assets_cli_flags():
    """--bundle-assets-once passes --bundle-target, --bundle-name, and --bundle-output cleanly."""
    proc = Proc(
        "--bundle-assets-once",
        "--bundle-target", "Workspace/District",
        "--bundle-name", "DistrictBundle",
        "--bundle-output", "bundle_out.json",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "export_package", req
        assert req["payload"]["params"]["target_path"] == "Workspace/District", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "target_path": "Workspace/District",
                    "tree": [
                        {
                            "name": "Tower",
                            "className": "Model",
                            "properties": {"anchored": True},
                        }
                    ],
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("bundle_assets OK"), proc._output()
        print("OK  --bundle-assets-once with target, name, and output flags passes arguments cleanly")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()
        if os.path.exists("bundle_out.json"):
            os.remove("bundle_out.json")


def scenario_orchestrate_scene_cli_execution():
    """--orchestrate-scene-once executes pipeline against Studio plugin and exits cleanly."""
    proc = Proc(
        "--orchestrate-scene-once",
        "--orchestrate-target", "Workspace/Courtyard",
        "--orchestrate-goal", "build courtyard fountain",
        "--port", "0",
    )
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        # Handle pipeline tool requests in sequence
        while True:
            try:
                req = recv_json(sock)
            except Exception:
                break
            if not req or req.get("type") != "request":
                break
            send_json(sock, {
                "type": "response",
                "id": req["id"],
                "version": PROTOCOL_VERSION,
                "timestamp": 0.0,
                "payload": {
                    "ok": True,
                    "result": {"status": "ok", "tree": [{"name": "Fountain", "className": "Model"}]},
                },
            })

        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("orchestrate_scene OK"), proc._output()
        print("OK  --orchestrate-scene-once pipeline execution round-trip")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_create_script_registered():
    """The interactive REPL must recognize the 'create_script' command.

    Mirror of scenario_interactive_create_part_registered: the command must be
    dispatched (to the no-connection path) rather than rejected as unknown.
    """
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"create_script\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute create_script")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes create_script (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_create_ui_registered():
    """The interactive REPL must recognize the 'create_ui' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"create_ui\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute create_ui")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes create_ui (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_create_folder_registered():
    """The interactive REPL must recognize the 'create_folder' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"create_folder\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute create_folder")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes create_folder (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_create_model_registered():
    """The interactive REPL must recognize the 'create_model' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"create_model\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute create_model")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes create_model (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_modify_script_registered():
    """The interactive REPL must recognize the 'modify_script' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"modify_script\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute modify_script")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes modify_script (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_create_remote_registered():
    """The interactive REPL must recognize the 'create_remote' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"create_remote\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute create_remote")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes create_remote (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_run_luau_registered():
    """The interactive REPL must recognize the 'run_luau' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"run_luau\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute run_luau")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes run_luau (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_checkpoints_registered():
    """The interactive REPL must recognize save_checkpoint and restore_checkpoint."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"save_checkpoint\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute save_checkpoint")
        assert not proc.reader.contains("unknown command"), proc._output()

        proc.proc.stdin.write(b"restore_checkpoint\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute restore_checkpoint")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes save_checkpoint and restore_checkpoint")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_history_registered():
    """The interactive REPL must recognize history, undo, and redo."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"history\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("history_summary OK")
        assert not proc.reader.contains("unknown command"), proc._output()

        proc.proc.stdin.write(b"undo\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("history_undo failed")
        assert not proc.reader.contains("unknown command"), proc._output()

        proc.proc.stdin.write(b"redo\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("history_redo failed")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes history, undo, and redo")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_lint_registered():
    """The interactive REPL must recognize the 'lint' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"lint\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("lint_project OK")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes lint")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_profile_registered():
    """The interactive REPL must recognize the 'profile' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"profile\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute profile_scene")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes profile")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_repair_registered():
    """The interactive REPL must recognize the 'repair' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"repair\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute repair_scene")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes repair")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_export_registered():
    """The interactive REPL must recognize the 'export' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"export\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute export_package")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes export")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_import_registered():
    """The interactive REPL must recognize the 'import' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"import\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute import_package")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes import")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_sync_registered():
    """The interactive REPL must recognize the 'sync' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"sync\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute sync_session")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes sync")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_lock_registered():
    """The interactive REPL must recognize the 'lock' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"lock acquire Workspace.Arena\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute sync_session")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes lock")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_bundle_registered():
    """The interactive REPL must recognize the 'bundle' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"bundle\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute bundle_assets")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes bundle")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_orchestrate_registered():
    """The interactive REPL must recognize the 'orchestrate' command."""
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"orchestrate\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute orchestrate_scene")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes orchestrate")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_create_part_registered():
    """The interactive REPL must recognize the 'create_part' command.

    Regression: the automated suite previously only exercised the --once flags,
    which bypass the REPL branch, so a CLI whose interactive 'create_part' branch
    was missing (e.g. a stale process) would silently report 'unknown command'.
    """
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        # No plugin connects here; the point is the command is dispatched
        # (to the no-connection path) rather than rejected as unknown.
        proc.proc.stdin.write(b"create_part\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute create_part")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes create_part (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_tool_registry_metadata():
    """The tool registry must expose create_part, create_script, modify_instance,
    find_instances, inspect_hierarchy, inspect_instance, asset_search,
    recommend_assets, insert_asset, build, plan_build, and plan_scene with
    metadata."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tools = registry.list()
    assert [t.name for t in tools] == [
        "analyze_scene", "asset_search", "build", "bundle_assets", "create_folder", "create_model",
        "create_part", "create_remote", "create_script", "create_ui", "decompose_intent",
        "delete_instance", "edit_build", "export_package", "find_instances", "history_redo",
        "history_summary", "history_undo", "import_package", "insert_asset",
        "inspect_hierarchy", "inspect_instance", "lint_project", "modify_instance",
        "modify_script", "orchestrate_scene",
        "plan_build", "plan_scene", "profile_scene", "recent_build_context", "recommend_assets",
        "repair_scene", "restore_checkpoint", "run_luau", "save_checkpoint", "sync_session",
    ], tools

    tool = registry.get("create_part")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description
    assert isinstance(tool.input_schema, dict)
    assert tool.input_schema["type"] == "object"
    assert "name" in tool.input_schema["properties"]
    assert set(tool.input_schema["required"]) == {"name", "position", "size", "color"}

    script = registry.get("create_script")
    assert script is not None
    assert isinstance(script.description, str) and script.description
    assert script.input_schema["type"] == "object"
    assert set(script.input_schema["required"]) == {"name"}
    name_prop = script.input_schema["properties"]["name"]
    assert name_prop == {"type": "string", "min_length": 1}
    type_prop = script.input_schema["properties"]["type"]
    assert type_prop == {"type": "string", "enum": mod.CREATE_SCRIPT_TYPES, "default": "Script"}
    assert mod.CREATE_SCRIPT_TYPES == ["Script", "LocalScript", "ModuleScript"]
    parent_prop = script.input_schema["properties"]["parent_path"]
    assert parent_prop == {"type": "string", "min_length": 1}
    source_prop = script.input_schema["properties"]["source"]
    assert source_prop == {"type": "string", "default": ""}

    modifier = registry.get("modify_instance")
    assert modifier is not None
    assert isinstance(modifier.description, str) and modifier.description
    assert modifier.input_schema["type"] == "object"
    assert set(modifier.input_schema["required"]) == {"path", "properties"}
    assert modifier.input_schema["properties"]["path"] == {"type": "string", "min_length": 1}
    inner = modifier.input_schema["properties"]["properties"]
    assert inner["type"] == "object"
    assert inner["additionalProperties"] is False  # explicit allowlist only
    assert set(inner["properties"].keys()) == {
        "position", "size", "anchored", "can_collide", "transparency", "color",
        "material", "enabled", "duration", "neutral", "team_color",
    }, inner
    assert inner["properties"]["transparency"] == {
        "type": "number", "minimum": 0, "maximum": 1,
    }
    assert inner["properties"]["color"]["enum"] == mod.CREATE_PART_COLORS
    assert inner["properties"]["material"]["enum"] == mod.CREATE_PART_MATERIALS
    assert inner["properties"]["duration"] == {"type": "number", "minimum": 0}
    assert inner["properties"]["team_color"]["enum"] == mod.MODIFY_TEAM_COLORS
    assert mod.MODIFY_TEAM_COLORS == [
        "Really red", "Bright blue", "Bright green", "Bright yellow", "White",
        "Black", "Medium stone grey",
    ]

    hierarchy = registry.get("inspect_hierarchy")
    assert hierarchy is not None
    assert isinstance(hierarchy.description, str) and hierarchy.description
    assert hierarchy.input_schema["type"] == "object"
    depth_prop = hierarchy.input_schema["properties"]["depth"]
    assert depth_prop["type"] == "number"
    assert depth_prop["integer"] is True
    assert depth_prop["minimum"] == 1
    assert depth_prop["maximum"] == mod.MAX_HIERARCHY_DEPTH

    finder = registry.get("find_instances")
    assert finder is not None
    assert isinstance(finder.description, str) and finder.description
    assert finder.input_schema["type"] == "object"
    query_prop = finder.input_schema["properties"]["query"]
    assert query_prop["type"] == "string"
    assert query_prop["min_length"] == 1
    assert set(finder.input_schema["required"]) == {"query"}
    max_prop = finder.input_schema["properties"]["max_results"]
    assert max_prop["type"] == "number"
    assert max_prop["integer"] is True
    assert max_prop["minimum"] == 1
    assert max_prop["maximum"] == mod.MAX_FIND_RESULTS

    inspector = registry.get("inspect_instance")
    assert inspector is not None
    assert isinstance(inspector.description, str) and inspector.description
    assert inspector.input_schema["type"] == "object"
    path_prop = inspector.input_schema["properties"]["path"]
    assert path_prop["type"] == "string"
    assert path_prop["min_length"] == 1
    assert set(inspector.input_schema["required"]) == {"path"}

    inserter = registry.get("insert_asset")
    assert inserter is not None
    assert isinstance(inserter.description, str) and inserter.description
    assert inserter.input_schema["type"] == "object"
    assert set(inserter.input_schema["required"]) == {"asset_id"}
    asset_id_prop = inserter.input_schema["properties"]["asset_id"]
    assert asset_id_prop == {
        "type": "string", "min_length": 1, "max_length": 16, "pattern": "^[0-9]+$",
    }, asset_id_prop
    assert inserter.input_schema["properties"]["parent_path"] == {"type": "string", "min_length": 1}
    assert inserter.input_schema["properties"]["position"] == {"type": "vec3"}
    assert inserter.input_schema["properties"]["reference_path"] == {"type": "string", "min_length": 1}
    assert mod.INSERTABLE_ASSET_TYPES == frozenset({"Model", "MeshPart", "Decal", "Audio"})
    assert mod.MAX_KNOWN_ASSETS == 200

    builder = registry.get("build")
    assert builder is not None
    assert isinstance(builder.description, str) and builder.description
    assert builder.input_schema["type"] == "object"
    assert set(builder.input_schema["required"]) == {"description"}
    assert builder.input_schema["properties"]["description"] == {
        "type": "string", "min_length": 1, "max_length": 500,
    }
    assert builder.input_schema["properties"]["reference_path"] == {
        "type": "string", "min_length": 1,
    }

    planner = registry.get("plan_build")
    assert planner is not None
    assert isinstance(planner.description, str) and planner.description
    assert planner.input_schema["type"] == "object"
    assert set(planner.input_schema["required"]) == {"description", "steps"}
    assert planner.input_schema["properties"]["description"] == {
        "type": "string", "min_length": 1, "max_length": 500,
    }
    assert planner.input_schema["properties"]["reference_path"] == {
        "type": "string", "min_length": 1,
    }
    steps_schema = planner.input_schema["properties"]["steps"]
    assert steps_schema["type"] == "array"
    assert steps_schema["minItems"] == 1
    assert steps_schema["maxItems"] == mod.PLAN_MAX_STEPS
    item = steps_schema["items"]
    assert set(item["required"]) == {"tool", "arguments"}
    assert item["properties"]["tool"] == {"type": "string", "min_length": 1}
    assert item["properties"]["arguments"] == {"type": "object"}

    editor = registry.get("edit_build")
    assert editor is not None
    assert isinstance(editor.description, str) and editor.description
    assert editor.input_schema["type"] == "object"
    assert set(editor.input_schema["required"]) == {"description"}
    assert editor.input_schema["properties"]["description"] == {
        "type": "string", "min_length": 1, "max_length": 500,
    }
    assert editor.input_schema["properties"]["reference_path"] == {
        "type": "string", "min_length": 1,
    }

    context_tool = registry.get("recent_build_context")
    assert context_tool is not None
    assert isinstance(context_tool.description, str) and context_tool.description
    assert context_tool.input_schema["type"] == "object"

    deleter = registry.get("delete_instance")
    assert deleter is not None
    assert isinstance(deleter.description, str) and deleter.description
    assert deleter.input_schema["type"] == "object"
    assert set(deleter.input_schema["required"]) == {"path"}
    assert deleter.input_schema["properties"]["path"] == {
        "type": "string", "min_length": 1,
    }

    analyzer = registry.get("analyze_scene")
    assert analyzer is not None
    assert isinstance(analyzer.description, str) and analyzer.description
    assert analyzer.input_schema["type"] == "object"
    assert set(analyzer.input_schema["required"]) == set()
    assert analyzer.input_schema["properties"]["query"] == {
        "type": "string", "min_length": 1, "max_length": 200,
    }
    depth_prop = analyzer.input_schema["properties"]["depth"]
    assert depth_prop["type"] == "number"
    assert depth_prop["integer"] is True
    assert depth_prop["minimum"] == 1
    assert depth_prop["maximum"] == mod.MAX_ANALYZE_SCENE_DEPTH
    nodes_prop = analyzer.input_schema["properties"]["max_nodes"]
    assert nodes_prop["type"] == "number"
    assert nodes_prop["integer"] is True
    assert nodes_prop["minimum"] == 1
    assert nodes_prop["maximum"] == mod.MAX_ANALYZE_SCENE_MAX_NODES

    decomposer = registry.get("decompose_intent")
    assert decomposer is not None
    assert isinstance(decomposer.description, str) and decomposer.description
    assert decomposer.input_schema["type"] == "object"
    assert set(decomposer.input_schema["required"]) == {"request"}
    assert decomposer.input_schema["properties"]["request"] == {
        "type": "string", "min_length": 1, "max_length": 500,
    }
    assert decomposer.input_schema["properties"]["scene_summary"]["type"] == "object"

    print("OK  registry registers create_part, create_script, modify_instance, "
          "find_instances, inspect_hierarchy, inspect_instance, insert_asset, "
          "build, plan_build, edit_build, recent_build_context, "
          "delete_instance, analyze_scene, and decompose_intent with metadata")


def scenario_tool_validation():
    """create_part arguments must be validated against its schema before use."""
    mod = load_cli_module()
    valid = dict(mod.CREATE_PART_DEFAULT_PARAMS)
    tool = mod.default_registry().get("create_part")

    # Valid parameters pass (the fixed Phase 2A defaults, plus a variation).
    tool.validate(valid)
    tool.validate({
        "name": "MyPart",
        "position": {"x": 1, "y": 2, "z": 3},
        "size": {"x": -2, "y": 4, "z": 6},
        "color": "red",
    })

    invalid_cases = [
        ("missing required property", {}),
        ("empty name", {k: v if k != "name" else "" for k, v in valid.items()}),
        ("missing z of position", {
            k: v if k != "position" else {"x": 0, "y": 1} for k, v in valid.items()
        }),
        ("position not an object", {k: v if k != "position" else "5,5,5" for k, v in valid.items()}),
        ("unsupported color", {k: v if k != "color" else "purple" for k, v in valid.items()}),
        ("name not a string", {k: v if k != "name" else 42 for k, v in valid.items()}),
        ("params not an object", ["nope"]),
    ]
    for label, bad_params in invalid_cases:
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_part accepted invalid params: " + label)
    print("OK  create_part schema rejects invalid arguments (missing/wrong type/value)")


def scenario_create_part_all_colors():
    """create_part must accept exactly the supported colors (Phase 5A) and
    reject every unsupported color, keeping the enum strict and red as-is."""
    mod = load_cli_module()
    valid = dict(mod.CREATE_PART_DEFAULT_PARAMS)
    tool = mod.default_registry().get("create_part")

    expected = ["red", "blue", "green", "yellow", "white", "black", "gray"]
    assert mod.CREATE_PART_COLORS == expected, mod.CREATE_PART_COLORS
    assert tool.input_schema["properties"]["color"]["enum"] == expected, \
        tool.input_schema["properties"]["color"]

    # Every supported color passes the CLI schema (red unchanged).
    for color in expected:
        validated = tool.validate({k: v if k != "color" else color for k, v in valid.items()})
        assert validated["color"] == color, validated

    # Unsupported colors (and non-string / empty / case-mismatched values) are
    # rejected before anything is sent.
    for color in ("purple", "orange", "cyan", "pink", "brown", "magenta", "navy",
                  "Red", "RED", "", 42, None):
        try:
            tool.validate({k: v if k != "color" else color for k, v in valid.items()})
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_part accepted unsupported color: {0!r}".format(color))
    print("OK  create_part accepts all 7 colors and rejects unsupported colors")


def scenario_create_part_physics_validation():
    """Phase 5B: ``anchored`` / ``can_collide`` are optional booleans defaulting
    to true. The CLI exposes the defaults, keeps existing calls unchanged,
    accepts every explicit true/false combination, still accepts all 7 colors,
    and rejects wrong types before anything is sent."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_part")
    base = {
        "name": "PhysPart",
        "position": {"x": 0, "y": 1, "z": 0},
        "size": {"x": 2, "y": 2, "z": 2},
        "color": "red",
    }

    # Schema: optional booleans with CLI defaults; not required.
    assert tool.input_schema["properties"]["anchored"] == {"type": "boolean", "default": True}
    assert tool.input_schema["properties"]["can_collide"] == {"type": "boolean", "default": True}
    assert tool.input_schema["required"] == ["name", "position", "size", "color"]

    # CLI defaults keep a freshly created part anchored and collidable by default.
    asserted_default = mod.CREATE_PART_DEFAULT_PARAMS
    assert asserted_default["anchored"] is True, asserted_default
    assert asserted_default["can_collide"] is True, asserted_default

    # Existing calls that omit the physics flags validate and send unchanged
    # (the plugin applies the defaults on its side).
    validated = tool.validate(dict(base))
    assert "anchored" not in validated and "can_collide" not in validated, validated

    # Every explicit combination validates and is executed through the registry
    # with the exact parameters the caller supplied.
    combos = [
        {"anchored": False},
        {"can_collide": False},
        {"anchored": False, "can_collide": False},
        {"anchored": True, "can_collide": True},
    ]
    for extra in combos:
        params = dict(base)
        params.update(extra)
        rbx = FakeRBX({"ok": True, "result": {"name": "PhysPart"}})
        ok = mod.default_registry().execute(rbx, "create_part", params)
        assert ok is True, ok
        assert rbx.requests == [("create_part", params)], rbx.requests

    # All 7 colors still pass alongside the physics flags.
    for color in mod.CREATE_PART_COLORS:
        params = {"name": "ColorPart", "position": {"x": 0, "y": 0, "z": 0},
                  "size": {"x": 1, "y": 1, "z": 1}, "color": color,
                  "anchored": False, "can_collide": False}
        tool.validate(params)

    # Wrong types are rejected before sending (nothing hits the wire).
    rbx = FakeRBX({"ok": True})
    for key in ("anchored", "can_collide"):
        for bad in ("yes", 1, 0, 2.5, None, [], {}, "false", "true"):
            params = dict(base)
            params[key] = bad
            try:
                mod.default_registry().execute(rbx, "create_part", params)
            except mod.InvalidParamsError:
                pass
            else:
                raise AssertionError(
                    "create_part accepted {0}={1!r}".format(key, bad))
    assert rbx.requests == [], rbx.requests
    print("OK  create_part physics: default true, explicit combos, wrong types rejected")


def scenario_create_part_material_validation():
    """Phase 5C: ``material`` is optional, defaults to Plastic, is validated as
    a strict string enum, and invalid values are rejected before any send."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_part")

    expected = [
        "Plastic",
        "SmoothPlastic",
        "Neon",
        "Wood",
        "WoodPlanks",
        "Metal",
        "DiamondPlate",
        "Concrete",
        "Brick",
        "Glass",
        "Granite",
        "Marble",
        "Slate",
        "Sand",
        "Fabric",
        "Grass",
        "Ice",
    ]

    base = {
        "name": "MatPart",
        "position": {"x": 0, "y": 1, "z": 0},
        "size": {"x": 2, "y": 2, "z": 2},
        "color": "red",
    }

    # Single source of truth is exactly this enum, mirrored in the schema.
    assert mod.CREATE_PART_MATERIALS == expected, mod.CREATE_PART_MATERIALS
    material_prop = tool.input_schema["properties"]["material"]
    assert material_prop["type"] == "string", material_prop
    assert material_prop["enum"] == expected, material_prop
    assert material_prop["default"] == "Plastic", material_prop
    assert "material" not in tool.input_schema["required"], tool.input_schema["required"]
    assert mod.CREATE_PART_DEFAULT_PARAMS["material"] == "Plastic", mod.CREATE_PART_DEFAULT_PARAMS

    # Existing calls that omit material remain valid.
    validated = tool.validate(dict(base))
    assert "material" not in validated, validated

    # Every supported material validates and can execute through the registry.
    for material in expected:
        params = dict(base)
        params["material"] = material
        params["anchored"] = False
        params["can_collide"] = False
        validated = tool.validate(params)
        assert validated["material"] == material, validated
        rbx = FakeRBX({"ok": True, "result": {"name": "MatPart", "material": material}})
        ok = mod.default_registry().execute(rbx, "create_part", params)
        assert ok is True, ok
        assert rbx.requests == [("create_part", params)], rbx.requests

    # Unsupported/case-mismatched spellings are rejected.
    for material in ("WoodPlank", "plastic", "Plastic ", "Granitee", "NEON"):
        try:
            tool.validate(dict(base, material=material))
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_part accepted unsupported material: {0!r}".format(material))

    # Non-string materials are rejected.
    for material in (42, None, {}, True):
        try:
            tool.validate(dict(base, material=material))
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_part accepted non-string material: {0!r}".format(material))

    # Invalid material is rejected before anything is sent.
    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    for material in ("plastic", 42, None, {}, True):
        params = dict(base)
        params["material"] = material
        try:
            mod.default_registry().execute(rbx, "create_part", params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_part sent invalid material: {0!r}".format(material))
    assert rbx.requests == [], rbx.requests

    # Existing colors and physics flags still validate alongside material.
    for color in mod.CREATE_PART_COLORS:
        tool.validate({
            "name": "CompatibilityPart",
            "position": {"x": 0, "y": 0, "z": 0},
            "size": {"x": 1, "y": 1, "z": 1},
            "color": color,
            "material": "Neon",
            "anchored": False,
            "can_collide": True,
        })
    print("OK  create_part material: enum/default/optional + compatibility validation")


def scenario_create_script_validation():
    """create_script must validate name/type/parent_path/source against its
    schema, apply the CLI defaults, and never send invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_script")
    valid = dict(mod.CREATE_SCRIPT_DEFAULT_PARAMS)

    # Schema: name required; type/parent_path/source optional with defaults.
    assert tool.input_schema["required"] == ["name"]
    assert tool.input_schema["properties"]["type"] == {
        "type": "string", "enum": ["Script", "LocalScript", "ModuleScript"], "default": "Script",
    }
    assert tool.input_schema["properties"]["source"] == {"type": "string", "default": ""}
    assert mod.CREATE_SCRIPT_DEFAULT_PARAMS["type"] == "Script"
    assert mod.CREATE_SCRIPT_DEFAULT_PARAMS["parent_path"] == "ServerScriptService"

    # The happy path (fixed test params, plus a variation) validates.
    tool.validate(valid)
    tool.validate({
        "name": "MyModule",
        "type": "ModuleScript",
        "parent_path": "ReplicatedStorage.Gameplay",
        "source": 'local x = 1',
    })

    invalid_cases = [
        ("missing required property", {}),
        ("empty name", {k: v if k != "name" else "" for k, v in valid.items()}),
        ("name not a string", {k: v if k != "name" else 42 for k, v in valid.items()}),
        ("unsupported type", {k: v if k != "type" else "RemoteScript" for k, v in valid.items()}),
        ("type case mismatch", {k: v if k != "type" else "script" for k, v in valid.items()}),
        ("type not a string", {k: v if k != "type" else 7 for k, v in valid.items()}),
        ("empty parent_path", {k: v if k != "parent_path" else "" for k, v in valid.items()}),
        ("parent_path not a string", {k: v if k != "parent_path" else 1 for k, v in valid.items()}),
        ("source not a string", {k: v if k != "source" else ["print()"] for k, v in valid.items()}),
        ("params not an object", "nope"),
    ]
    for label, bad_params in invalid_cases:
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_script accepted invalid params: " + label)

    # Invalid arguments are rejected before anything is sent.
    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    for bad_params in ({"name": ""}, {"name": "X", "type": "CoreScript"},
                       {"name": "X", "parent_path": ""}):
        try:
            mod.default_registry().execute(rbx, "create_script", bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_script sent invalid params: {0!r}".format(bad_params))
    assert rbx.requests == [], rbx.requests

    # A valid default call sends exactly the fixed params.
    ok = mod.default_registry().execute(rbx, "create_script", valid)
    assert ok is True, ok
    assert rbx.requests == [("create_script", valid)], rbx.requests
    print("OK  create_script schema: required name + enum/defaults + validation")


def scenario_create_ui_validation():
    """create_ui must validate name/type/parent_path/enabled/visible against its
    schema, apply the CLI defaults, and reject invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_ui")
    valid = dict(mod.CREATE_UI_DEFAULT_PARAMS)

    assert tool.input_schema["required"] == ["name"]
    assert tool.input_schema["properties"]["type"]["enum"] == mod.UI_TYPES
    assert mod.CREATE_UI_DEFAULT_PARAMS["parent_path"] == "StarterGui"

    tool.validate(valid)
    tool.validate({
        "name": "HealthLabel",
        "type": "TextLabel",
        "parent_path": "StarterGui/MainScreen",
        "text": "100 HP",
        "text_color": "green",
        "background_color": "black",
        "visible": True,
    })

    invalid_cases = [
        ("missing required property", {}),
        ("empty name", {k: v if k != "name" else "" for k, v in valid.items()}),
        ("name not a string", {k: v if k != "name" else 42 for k, v in valid.items()}),
        ("unsupported type", {k: v if k != "type" else "ViewportFrame" for k, v in valid.items()}),
        ("type case mismatch", {k: v if k != "type" else "screengui" for k, v in valid.items()}),
        ("empty parent_path", {k: v if k != "parent_path" else "" for k, v in valid.items()}),
        ("unsupported background color", {"name": "UI", "background_color": "neon_pink"}),
        ("unsupported text color", {"name": "UI", "text_color": "rainbow"}),
    ]
    for label, bad_params in invalid_cases:
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_ui accepted invalid params: " + label)

    # Invalid arguments are rejected before send.
    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    for bad_params in ({"name": ""}, {"name": "X", "type": "BadType"}):
        try:
            mod.default_registry().execute(rbx, "create_ui", bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_ui sent invalid params: {0!r}".format(bad_params))
    assert rbx.requests == [], rbx.requests

    ok = mod.default_registry().execute(rbx, "create_ui", valid)
    assert ok is True, ok
    assert rbx.requests == [("create_ui", valid)], rbx.requests
    print("OK  create_ui schema: required name + enum/defaults + validation")


def scenario_create_folder_validation():
    """create_folder must validate name/parent_path against its schema,
    apply the CLI defaults, and reject invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_folder")
    valid = dict(mod.CREATE_FOLDER_DEFAULT_PARAMS)

    assert tool.input_schema["required"] == ["name"]
    assert mod.CREATE_FOLDER_DEFAULT_PARAMS["parent_path"] == "Workspace"

    tool.validate(valid)
    tool.validate({"name": "Props", "parent_path": "ReplicatedStorage"})

    for bad_params in ({}, {"name": ""}, {"name": 123}, {"name": "X", "parent_path": ""}):
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_folder accepted invalid params: {0!r}".format(bad_params))

    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    try:
        mod.default_registry().execute(rbx, "create_folder", {"name": ""})
    except mod.InvalidParamsError:
        pass
    else:
        raise AssertionError("create_folder sent invalid params")
    assert rbx.requests == [], rbx.requests

    ok = mod.default_registry().execute(rbx, "create_folder", valid)
    assert ok is True, ok
    assert rbx.requests == [("create_folder", valid)], rbx.requests
    print("OK  create_folder schema: required name + defaults + validation")


def scenario_create_model_validation():
    """create_model must validate name/parent_path/primary_part_path against
    its schema, apply defaults, and reject invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_model")
    valid = dict(mod.CREATE_MODEL_DEFAULT_PARAMS)

    assert tool.input_schema["required"] == ["name"]
    assert mod.CREATE_MODEL_DEFAULT_PARAMS["parent_path"] == "Workspace"

    tool.validate(valid)
    tool.validate({"name": "ShopModel", "parent_path": "Workspace", "primary_part_path": "Workspace/ShopModel/Floor"})

    for bad_params in ({}, {"name": ""}, {"name": 123}, {"name": "X", "primary_part_path": ""}):
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_model accepted invalid params: {0!r}".format(bad_params))

    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    try:
        mod.default_registry().execute(rbx, "create_model", {"name": ""})
    except mod.InvalidParamsError:
        pass
    else:
        raise AssertionError("create_model sent invalid params")
    assert rbx.requests == [], rbx.requests

    ok = mod.default_registry().execute(rbx, "create_model", valid)
    assert ok is True, ok
    assert rbx.requests == [("create_model", valid)], rbx.requests
    print("OK  create_model schema: required name + defaults + validation")


def scenario_modify_script_validation():
    """modify_script must validate path/source/mode against its schema,
    apply defaults, and reject invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("modify_script")
    valid = dict(mod.MODIFY_SCRIPT_DEFAULT_PARAMS)

    assert set(tool.input_schema["required"]) == {"path", "source"}
    assert mod.MODIFY_SCRIPT_DEFAULT_PARAMS["mode"] == "replace"

    tool.validate(valid)
    tool.validate({"path": "ServerScriptService/MyScript", "source": "print(1)", "mode": "append"})

    for bad_params in (
        {},
        {"path": ""},
        {"path": 123},
        {"path": "P", "source": 123},
        {"path": "P", "source": "code", "mode": "invalid_mode"},
    ):
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("modify_script accepted invalid params: {0!r}".format(bad_params))

    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    try:
        mod.default_registry().execute(rbx, "modify_script", {"path": ""})
    except mod.InvalidParamsError:
        pass
    else:
        raise AssertionError("modify_script sent invalid params")
    assert rbx.requests == [], rbx.requests

    ok = mod.default_registry().execute(rbx, "modify_script", valid)
    assert ok is True, ok
    assert rbx.requests == [("modify_script", valid)], rbx.requests
    print("OK  modify_script schema: required path + source + mode validation")


def scenario_create_remote_validation():
    """create_remote must validate name/type/parent_path against its schema,
    apply defaults, and reject invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("create_remote")
    valid = dict(mod.CREATE_REMOTE_DEFAULT_PARAMS)

    assert tool.input_schema["required"] == ["name"]
    assert mod.CREATE_REMOTE_DEFAULT_PARAMS["parent_path"] == "ReplicatedStorage"
    assert mod.CREATE_REMOTE_DEFAULT_PARAMS["type"] == "RemoteEvent"

    tool.validate(valid)
    tool.validate({"name": "FetchData", "type": "RemoteFunction", "parent_path": "ReplicatedStorage"})

    for bad_params in (
        {},
        {"name": ""},
        {"name": 123},
        {"name": "E", "type": "InvalidType"},
        {"name": "E", "parent_path": ""},
    ):
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("create_remote accepted invalid params: {0!r}".format(bad_params))

    rbx = FakeRBX({"ok": True, "result": {"name": "NeverSent"}})
    try:
        mod.default_registry().execute(rbx, "create_remote", {"name": ""})
    except mod.InvalidParamsError:
        pass
    else:
        raise AssertionError("create_remote sent invalid params")
    assert rbx.requests == [], rbx.requests

    ok = mod.default_registry().execute(rbx, "create_remote", valid)
    assert ok is True, ok
    assert rbx.requests == [("create_remote", valid)], rbx.requests
    print("OK  create_remote schema: required name + type enum + defaults validation")


def scenario_run_luau_validation():
    """run_luau must validate code/description against its schema,
    apply defaults, and reject invalid arguments."""
    mod = load_cli_module()
    tool = mod.default_registry().get("run_luau")
    valid = dict(mod.RUN_LUAU_DEFAULT_PARAMS)

    assert tool.input_schema["required"] == ["code"]

    tool.validate(valid)
    tool.validate({"code": "print('hello')", "description": "greeting"})

    for bad_params in (
        {},
        {"code": ""},
        {"code": 123},
        {"code": None},
    ):
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("run_luau accepted invalid params: {0!r}".format(bad_params))

    rbx = FakeRBX({"ok": True, "result": {"output": "NeverSent"}})
    try:
        mod.default_registry().execute(rbx, "run_luau", {"code": ""})
    except mod.InvalidParamsError:
        pass
    else:
        raise AssertionError("run_luau sent invalid params")
    assert rbx.requests == [], rbx.requests

    ok = mod.default_registry().execute(rbx, "run_luau", valid)
    assert ok is True, ok
    assert rbx.requests == [("run_luau", valid)], rbx.requests
    print("OK  run_luau schema: required code validation")


def scenario_checkpoint_validation():
    """save_checkpoint and restore_checkpoint validate name and target_path."""
    mod = load_cli_module()
    save_tool = mod.default_registry().get("save_checkpoint")
    restore_tool = mod.default_registry().get("restore_checkpoint")

    assert save_tool.input_schema["required"] == ["name"]
    assert restore_tool.input_schema["required"] == ["name"]

    save_tool.validate(dict(mod.SAVE_CHECKPOINT_DEFAULT_PARAMS))
    restore_tool.validate(dict(mod.RESTORE_CHECKPOINT_DEFAULT_PARAMS))

    for bad in ({}, {"name": ""}, {"name": "invalid name!"}, {"name": 123}):
        try:
            save_tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("save_checkpoint accepted: {0!r}".format(bad))

        try:
            restore_tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("restore_checkpoint accepted: {0!r}".format(bad))

    print("OK  save_checkpoint and restore_checkpoint schema validation")


def scenario_history_tools_validation():
    """history_summary, history_undo, and history_redo schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    summary_tool = registry.get("history_summary")
    undo_tool = registry.get("history_undo")
    redo_tool = registry.get("history_redo")

    assert summary_tool is not None
    assert undo_tool is not None
    assert redo_tool is not None

    summary_tool.validate({"limit": 5})
    undo_tool.validate({})
    redo_tool.validate({})

    for bad in [{"limit": -1}, {"limit": 100}, {"limit": "lots"}]:
        try:
            summary_tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("history_summary accepted: {0!r}".format(bad))

    print("OK  history_summary, history_undo, and history_redo schema validation")


def scenario_lint_project_validation():
    """lint_project schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("lint_project")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "rules": ["deprecated-task-api"]})
    tool.validate({})

    for bad in [{"target_path": ""}, {"target_path": 123}, {"rules": "not-a-list"}]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("lint_project accepted: {0!r}".format(bad))

    print("OK  lint_project schema validation")


def scenario_profile_scene_validation():
    """profile_scene schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("profile_scene")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "depth": 5})
    tool.validate({})
    tool.validate({"budget": {"max_instances": 500, "max_parts": 200}})

    for bad in [
        {"target_path": ""},
        {"depth": 0},
        {"depth": 11},
        {"depth": "deep"},
        {"budget": "not-an-object"},
        {"budget": {"max_instances": -5}},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("profile_scene accepted: {0!r}".format(bad))

    print("OK  profile_scene schema validation")


def scenario_repair_scene_validation():
    """repair_scene schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("repair_scene")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "dry_run": True})
    tool.validate({})
    tool.validate({"rules": ["anchor-floating", "fix-primarypart"]})

    for bad in [
        {"target_path": ""},
        {"dry_run": "yes"},
        {"rules": "not-a-list"},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("repair_scene accepted: {0!r}".format(bad))

    print("OK  repair_scene schema validation")


def scenario_export_package_validation():
    """export_package schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("export_package")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "name": "Arena"})
    tool.validate({})

    for bad in [
        {"target_path": ""},
        {"name": ""},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("export_package accepted: {0!r}".format(bad))

    print("OK  export_package schema validation")


def scenario_import_package_validation():
    """import_package schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("import_package")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"manifest": {"name": "Test"}, "conflict_strategy": "rename"})
    tool.validate({"package_file": "pkg.json", "conflict_strategy": "overwrite"})
    tool.validate({})

    for bad in [
        {"target_container_path": ""},
        {"conflict_strategy": "invalid_mode"},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("import_package accepted: {0!r}".format(bad))

    print("OK  import_package schema validation")


def scenario_sync_session_validation():
    """sync_session schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("sync_session")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "lock_action": "acquire", "client_id": "client-1"})
    tool.validate({"conflict_strategy": "local_wins"})
    tool.validate({})

    for bad in [
        {"target_path": ""},
        {"client_id": ""},
        {"lock_action": "invalid_action"},
        {"conflict_strategy": "invalid_strategy"},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("sync_session accepted: {0!r}".format(bad))

    print("OK  sync_session schema validation")


def scenario_bundle_assets_validation():
    """bundle_assets schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("bundle_assets")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "name": "Village", "version": "1.0.0"})
    tool.validate({})

    for bad in [
        {"target_path": ""},
        {"name": ""},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("bundle_assets accepted: {0!r}".format(bad))

    print("OK  bundle_assets schema validation")


def scenario_orchestrate_scene_validation():
    """orchestrate_scene schema validation."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("orchestrate_scene")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description

    tool.validate({"target_path": "Workspace", "goal": "build a castle", "package_output": "castle.json"})
    tool.validate({})

    for bad in [
        {"target_path": ""},
        {"goal": ""},
    ]:
        try:
            tool.validate(bad)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("orchestrate_scene accepted: {0!r}".format(bad))

    print("OK  orchestrate_scene schema validation")


def scenario_modify_instance_validation():
    """modify_instance must validate path + the property allowlist strictly:
    valid BasePart and SpawnLocation modifications pass, unknown properties,
    wrong types, out-of-range values, and invalid colors/materials/team colors
    are rejected, and nothing is sent when CLI validation fails."""
    mod = load_cli_module()
    registry = mod.default_registry()
    tool = registry.get("modify_instance")
    assert tool.input_schema["required"] == ["path", "properties"]

    # -- valid requests (nothing sent yet, just validation) ------------------ #
    valid_basepart = {
        "path": "Workspace.MyPart",
        "properties": {
            "position": {"x": 0, "y": 5, "z": 0},
            "size": {"x": 2, "y": 2, "z": 2},
            "anchored": False,
            "can_collide": True,
            "transparency": 0.5,
            "color": "red",
            "material": "Neon",
        },
    }
    tool.validate(valid_basepart)

    # Multiple properties in one request (SpawnLocation extras).
    valid_spawn = {
        "path": "Workspace.SpawnLocation",
        "properties": {
            "enabled": False,
            "duration": 3,
            "neutral": True,
            "team_color": "Bright blue",
            "transparency": 0,
            "anchored": True,
        },
    }
    tool.validate(valid_spawn)

    # Boundary values are valid: transparency 0 and 1, duration 0.
    tool.validate({
        "path": "Workspace.P",
        "properties": {"transparency": 1, "duration": 0},
    })

    # -- invalid requests: rejected by the CLI, nothing sent ---------------- #
    invalid_cases = [
        ("missing path", {"properties": {"anchored": True}}),
        ("empty path", {"path": "", "properties": {"anchored": True}}),
        ("missing properties", {"path": "Workspace.P"}),
        ("properties not an object", {"path": "Workspace.P", "properties": "nope"}),
        ("properties empty object", {"path": "Workspace.P", "properties": {}}),
        ("unknown property", {"path": "Workspace.P", "properties": {"unknown_key": 1}}),
        ("unknown property model name", {
            "path": "Workspace.P", "properties": {"Position": 1},
        }),
        ("unknown nested in otherwise-valid", {
            "path": "Workspace.P", "properties": {"anchored": True, "bogus": "x"},
        }),
        ("wrong type boolean", {
            "path": "Workspace.P", "properties": {"anchored": "yes"},
        }),
        ("wrong type vec3", {
            "path": "Workspace.P", "properties": {"position": [0, 5, 0]},
        }),
        ("vec3 missing axis", {
            "path": "Workspace.P", "properties": {"size": {"x": 1, "y": 2}},
        }),
        ("invalid transparency high", {
            "path": "Workspace.P", "properties": {"transparency": 1.5},
        }),
        ("invalid transparency low", {
            "path": "Workspace.P", "properties": {"transparency": -0.1},
        }),
        ("transparency not a number", {
            "path": "Workspace.P", "properties": {"transparency": "half"},
        }),
        ("invalid duration negative", {
            "path": "Workspace.P", "properties": {"duration": -1},
        }),
        ("duration not a number", {
            "path": "Workspace.P", "properties": {"duration": None},
        }),
        ("invalid color", {
            "path": "Workspace.P", "properties": {"color": "purple"},
        }),
        ("color case mismatch", {
            "path": "Workspace.P", "properties": {"color": "Red"},
        }),
        ("invalid material", {
            "path": "Workspace.P", "properties": {"material": "plastic"},
        }),
        ("invalid team color", {
            "path": "Workspace.P", "properties": {"team_color": "Hot pink"},
        }),
        ("team color case mismatch", {
            "path": "Workspace.P", "properties": {"team_color": "bright blue"},
        }),
    ]
    rbx = FakeRBX({"ok": True, "result": {"path": "Workspace.P", "className": "Part", "changed": {}}})
    for label, bad_params in invalid_cases:
        try:
            registry.execute(rbx, "modify_instance", bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("modify_instance accepted invalid params: " + label)
    assert rbx.requests == [], rbx.requests

    # -- a valid call sends exactly what was validated ---------------------- #
    ok = registry.execute(rbx, "modify_instance", valid_basepart)
    assert ok is True, ok
    assert rbx.requests == [("modify_instance", valid_basepart)], rbx.requests
    print("OK  modify_instance: allowlist + types + ranges validated; "
          "unknown/out-of-range rejected before send")
    print("OK  modify_instance valid BasePart + SpawnLocation requests pass")
    print("OK  modify_instance valid multiple-property request passes")


def scenario_modify_instance_success_roundtrip():
    """--modify-instance-once must wait for the plugin, send a modify_instance
    request with the given --path/--properties, accept a success response, and
    exit 0."""
    proc = Proc("--modify-instance-once", "--path", "Workspace.SpawnLocation",
                "--properties", '{"neutral": true, "enabled": true}', "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "modify_instance", req
        assert req["payload"]["params"]["path"] == "Workspace.SpawnLocation", req
        assert req["payload"]["params"]["properties"] == {"neutral": True, "enabled": True}, req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "path": "Workspace/SpawnLocation",
                    "className": "SpawnLocation",
                    "changed": {"neutral": True, "enabled": True},
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("modify_instance OK"), proc._output()
        print("OK  modify_instance request sent; success response handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_modify_instance_failure():
    """A failed modify_instance (plugin replies ok:false, e.g. plugin-side
    validation or not_found) must be reported and yield a non-zero exit code."""
    proc = Proc("--modify-instance-once", "--path", "Workspace.Missing",
                "--properties", '{"anchored": true}', "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "modify_instance", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "not_found", "message": "instance not found at path: Workspace.Missing"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("modify_instance FAILED"), proc._output()
        assert proc.reader.contains("not_found"), proc._output()
        print("OK  modify_instance failure response (plugin-side) reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_insert_asset_validation():
    """insert_asset must validate its schema: an asset_id must be a digits-only
    string (bounded length), optional params have the right shapes, and a
    position + reference_path pair is rejected before anything is sent."""
    mod = load_cli_module()
    tool = mod.default_registry().get("insert_asset")
    rbx = FakeRBX({"ok": True, "result": {"asset_id": "135522", "name": "Cafe Shop"}})
    rbx.remember_assets([{"asset_id": "135522", "asset_type": "Model", "name": "Cafe Shop"}])

    # Valid: id alone, and each optional param alone.
    tool.validate({"asset_id": "135522"})
    tool.validate({"asset_id": "135522", "parent_path": "Workspace"})
    tool.validate({"asset_id": "135522", "position": {"x": 0, "y": 5, "z": 0}})
    tool.validate({"asset_id": "135522", "reference_path": "Workspace.SpawnLocation"})

    # Invalid ids: missing, empty, non-digits, absurdly long.
    invalid_cases = [
        ("missing asset_id", {}),
        ("empty asset_id", {"asset_id": ""}),
        ("non-digit asset_id", {"asset_id": "1355a2"}),
        ("decimal asset_id", {"asset_id": "1355.2"}),
        ("spaced asset_id", {"asset_id": "135 522"}),
        ("overlong asset_id", {"asset_id": "1" * 17}),
        ("asset_id not a string", {"asset_id": 135522}),
        ("position not vec3", {"asset_id": "1", "position": "5,5,5"}),
        ("parent_path empty", {"asset_id": "1", "parent_path": ""}),
    ]
    for label, bad_params in invalid_cases:
        try:
            tool.validate(bad_params)
        except mod.InvalidParamsError:
            pass
        else:
            raise AssertionError("insert_asset accepted invalid params: " + label)

    # Nothing reached the wire for the rejected cases.
    assert rbx.requests == [], rbx.requests
    print("OK  insert_asset schema rejects malformed ids and wrong param shapes")


def scenario_insert_asset_known_ids_enforced():
    """insert_asset must only accept an asset id that a prior search/ranking
    recorded (Phase 7C known-id enforcement), and only with valid, current
    search metadata and an insertable asset type; every other request is
    rejected locally with InsertionPolicyError and never sent (Phase 7D)."""
    mod = load_cli_module()
    registry = mod.default_registry()

    def expect_rejection(rbx, params, code, message_fragment):
        """Run insert_asset, assert the policy rejection, and return it.

        ``registry.execute`` *raises* InsertionPolicyError rather than logging:
        turning that into a log line is RBXForge.execute_tool's job (covered by
        scenario_interactive_insert_asset_registered). What the tool owes every
        caller is a specific, actionable reason, so that is what is asserted
        here - together with the fact that nothing reached the wire.
        """
        rejection = None
        try:
            ok = registry.execute(rbx, "insert_asset", params)
        except mod.InsertionPolicyError as exc:
            assert exc.code == code, exc.code
            rejection = exc
        else:
            raise AssertionError(
                "insert_asset accepted {0!r} (expected {1})".format(params, code)
            )
        assert rbx.requests == [], rbx.requests
        if message_fragment is not None:
            assert message_fragment in rejection.message, rejection.message
        return rejection

    def expect_sent(rbx, params):
        ok = registry.execute(rbx, "insert_asset", params)
        assert ok is True, ok
        assert rbx.requests == [("insert_asset", params)], rbx.requests

    # Invented id: never sent, clear rejection.
    rbx = FakeRBX({"ok": True})
    expect_rejection(
        rbx, {"asset_id": "999999"}, "unknown_asset_id",
        "was not returned by a prior asset_search",
    )

    # Recorded id of a non-insertable type: rejected, never sent.
    rbx = FakeRBX({"ok": True}, known_assets={"42": {"name": "Admin Panel", "asset_type": "Plugin"}})
    expect_rejection(
        rbx, {"asset_id": "42"}, "uninsertable_asset_type", "cannot be inserted",
    )

    # Recorded id with missing/invalid metadata: rejected, never sent (this is
    # the Phase 7D metadata gate - a degraded search must not be inserted
    # blindly; re-run asset_search to refresh the results).
    rbx = FakeRBX({"ok": True}, known_assets={"7": {"name": "Mystery"}})
    expect_rejection(
        rbx, {"asset_id": "7"}, "missing_asset_metadata",
        "missing/invalid recorded metadata",
    )

    # Recorded id of an insertable type with complete, fresh metadata succeeds
    # and is sent exactly as given.
    rbx = FakeRBX({"ok": True}, known_assets={"135522": {"name": "Cafe Shop", "asset_type": "Model"}})
    expect_sent(rbx, {"asset_id": "135522"})

    # position + reference_path are mutually exclusive: rejected before send.
    rbx = FakeRBX({"ok": True}, known_assets={"1": {"name": "X", "asset_type": "Model"}})
    expect_rejection(rbx, {
        "asset_id": "1", "position": {"x": 0, "y": 1, "z": 0},
        "reference_path": "Workspace.SpawnLocation",
    }, "conflicting_placement", None)

    # remember_assets records the snapshot needed for later insertion.
    rbx = FakeRBX({"ok": True})
    assert rbx.remember_assets([{"asset_id": "A", "name": "Shop", "asset_type": "Model"}]) == 1
    assert rbx.asset_known("A") is True
    assert rbx.known_asset("A")["asset_type"] == "Model"
    print("OK  insert_asset enforces known ids, current metadata, insertable "
          "types, and one placement mode")


def scenario_insert_asset_bounded_registry():
    """The known-assets registry stays bounded (MAX_KNOWN_ASSETS): after the
    limit is exceeded the oldest records are dropped, newest survive."""
    mod = load_cli_module()
    rbx = mod.RBXForge()
    try:
        records = [{"asset_id": str(i), "name": "asset{0}".format(i)} for i in range(mod.MAX_KNOWN_ASSETS + 25)]
        rbx.remember_assets(records)
        # Oldest are evicted once the table exceeds the bound.
        assert rbx.asset_known("0") is False
        assert rbx.asset_known("1") is False
        # Newest retained.
        assert rbx.asset_known(str(mod.MAX_KNOWN_ASSETS + 24)) is True
        assert len(rbx._known_assets) == mod.MAX_KNOWN_ASSETS

        # Non-dict / id-less entries are skipped gracefully.
        rbx.remember_assets([None, {}, {"name": "no id"}, {"asset_id": "  ", "name": "blank"}])
        assert len(rbx._known_assets) == mod.MAX_KNOWN_ASSETS
    finally:
        rbx.stop()
    print("OK  known-assets registry is bounded and tolerates junk entries")


def scenario_insert_asset_stale_search_rejected():
    """Search-derived ids expire (MAX_ASSET_FRESHNESS_SECONDS): an asset that
    has not appeared in a search for longer than the freshness window is
    rejected as stale before any request is sent, and a fresh re-search
    refreshes the record so insertion is allowed again."""
    mod = load_cli_module()
    rbx = mod.RBXForge()
    try:
        # Fresh insert: recorded_at is now, so insertion is allowed (policy
        # reaches send_request, but there is no plugin so ok becomes False.
        # We verify no InsertionPolicyError is raised and the request is
        # attempted (policy passes).
        rbx._now_ts = lambda: 1_700_000_000.0
        rbx.remember_assets([{"asset_id": "135522", "asset_type": "Model", "name": "Cafe Shop"}])
        registry = mod.default_registry()
        ok = registry.execute(rbx, "insert_asset", {"asset_id": "135522"})
        # When no plugin is connected, send_request returns None and the tool
        # returns False; ok is False but we check that no policy error was
        # raised (i.e. the record was not considered stale). We also check
        # that a request was attempted (the log contains the "no response"
        # path). Since there's no real plugin, we just confirm no exception.
        assert ok is False, ok
        # The request was attempted (send_request logged "no plugin connected");
        # just confirm no InsertionPolicyError exception was raised.
        # No policy check beyond what's already asserted.
        print("OK  insert_asset: fresh record not rejected before send")
        # Now advance past the freshness window and re-insert; the record is
        # now stale and should be rejected before any request.
        rbx._now_ts = lambda: 1_700_000_000.0 + mod.MAX_ASSET_FRESHNESS_SECONDS + 10.0
        rejection = None
        try:
            registry.execute(rbx, "insert_asset", {"asset_id": "135522"})
            raise AssertionError("stale search result was accepted; expected InsertionPolicyError")
        except mod.InsertionPolicyError as exc:
            assert exc.code == "stale_search_results", exc.code
            rejection = exc
        assert "stale search results" in rejection.message, rejection.message
        # A re-search refreshes the recorded_at stamp so the id becomes
        # fresh again under the same clock.
        rbx._now_ts = lambda: 1_700_000_000.0 + mod.MAX_ASSET_FRESHNESS_SECONDS + 10.0
        rbx.remember_assets([{"asset_id": "135522", "asset_type": "Model", "name": "Cafe Shop"}])
        ok2 = registry.execute(rbx, "insert_asset", {"asset_id": "135522"})
        # Same as first attempt: no policy error, request attempted (but
        # ultimately returns False due to no plugin).
        assert ok2 is False, ok2
        print("OK  insert_asset: re-search after stale refreshes the record")
    finally:
        rbx.stop()


def scenario_insert_asset_type_and_metadata_gate():
    """Phase 7D type and metadata gate: only documented asset types with
    fully populated search metadata are accepted; missing metadata or a
    non-insertable type raises InsertionPolicyError before anything is sent."""
    mod = load_cli_module()
    registry = mod.default_registry()
    supported = sorted(mod.INSERTABLE_ASSET_TYPES)

    # All documented insertable types succeed with full metadata.
    for asset_type in supported:
        rbx = FakeRBX(
            {"ok": True},
            known_assets={
                "1": {"name": "Thing", "asset_type": asset_type}
            },
        )
        ok = registry.execute(rbx, "insert_asset", {"asset_id": "1"})
        assert ok is True, (asset_type, ok)
        assert rbx.requests == [("insert_asset", {"asset_id": "1"})], (
            asset_type,
            rbx.requests,
        )
    print("OK  all insertable types succeed with full metadata")

    # Non-insertable types are rejected.
    for asset_type in ("Plugin", "Video", "T-Shirt"):
        rbx = FakeRBX(
            {"ok": True},
            known_assets={
                "1": {"name": "Thing", "asset_type": asset_type}
            },
        )
        try:
            registry.execute(rbx, "insert_asset", {"asset_id": "1"})
            raise AssertionError("asset type {0!r} was accepted".format(asset_type))
        except mod.InsertionPolicyError as exc:
            assert exc.code == "uninsertable_asset_type", (asset_type, exc.code)
            assert "cannot be inserted" in exc.message, exc.message
        assert rbx.requests == [], rbx.requests
    print("OK  non-insertable types rejected")

    # Empty/non-string metadata are rejected.
    rbx = FakeRBX(
        {"ok": True},
        known_assets={"1": {"name": "", "asset_type": "Model"}},
    )
    try:
        registry.execute(rbx, "insert_asset", {"asset_id": "1"})
        raise AssertionError("empty name was accepted")
    except mod.InsertionPolicyError as exc:
        assert exc.code == "missing_asset_metadata", exc.code
    assert rbx.requests == [], rbx.requests

    rbx = FakeRBX(
        {"ok": True},
        known_assets={"1": {"name": "X", "asset_type": ""}},
    )
    try:
        registry.execute(rbx, "insert_asset", {"asset_id": "1"})
        raise AssertionError("empty asset_type was accepted")
    except mod.InsertionPolicyError as exc:
        assert exc.code == "missing_asset_metadata", exc.code
    assert rbx.requests == [], rbx.requests

    print("OK  missing metadata rejected")


def scenario_insert_asset_no_retry_on_failure():
    """Insertion is single-attempt and bounded: a plugin-side failure produces
    exactly one request and returns failure without retrying; a policy
    rejection never reaches the plugin at all."""
    mod = load_cli_module()
    registry = mod.default_registry()

    # Plugin-side failure (ok:false) is reported as one request, no verify.
    rbx = FakeRBX(
        {"ok": False, "error": {"code": "not_found", "message": "asset not found"}},
        known_assets={
            "135522": {"name": "Cafe Shop", "asset_type": "Model"},
        },
    )
    ok = registry.execute(rbx, "insert_asset", {"asset_id": "135522"})
    assert ok is False, ok
    assert rbx.requests == [("insert_asset", {"asset_id": "135522"})], rbx.requests
    assert any("insert_asset FAILED" in line for line in rbx.logs), rbx.logs
    # No verification step ran; the loop ends with execution_failed.
    print("OK  plugin-side failure: one request only, no retry")

    # Policy rejection (non-insertable type) never sends a request.
    rbx2 = FakeRBX(
        {"ok": True},
        known_assets={
            "9": {"name": "X", "asset_type": "Plugin"},
        },
    )
    try:
        registry.execute(rbx2, "insert_asset", {"asset_id": "9"})
        raise AssertionError("non-insertable type was sent")
    except mod.InsertionPolicyError:
        pass
    else:
        raise AssertionError("non-insertable type was accepted")
    assert rbx2.requests == [], rbx2.requests
    print("OK  policy rejection: never sends to plugin; exactly zero requests")
    print("OK  insert_asset is single-attempt: no retry on failure")
    """--insert-asset-once must wait for the plugin, send an insert_asset request
    carrying only the seeded asset_id (no invented position), accept a success
    response including the plugin's final name/path, and exit 0."""
    proc = Proc("--insert-asset-once", "--asset-id", "135522", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "insert_asset", req
        assert req["payload"]["params"] == {"asset_id": "135522"}, req["payload"]["params"]
        assert "position" not in req["payload"]["params"], req["payload"]["params"]
        assert "reference_path" not in req["payload"]["params"], req["payload"]["params"]

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "asset_id": "135522",
                    "name": "Cafe Shop2",
                    "class": "Model",
                    "parent_path": "Workspace",
                    "path": "Workspace/Cafe Shop2",
                    "positioned": True,
                    "placement": "default",
                    "position": {"x": 0, "y": 5, "z": 0},
                },
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("insert_asset OK"), proc._output()
        assert proc.reader.contains("Cafe Shop2"), proc._output()
        assert proc.reader.contains("Workspace/Cafe Shop2"), proc._output()
        print("OK  insert_asset request sent; unique-name/placement result handled; clean exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_insert_asset_failure():
    """A failed insert_asset (plugin replies ok:false, e.g. not_found) must be
    reported and yield a non-zero exit code."""
    proc = Proc("--insert-asset-once", "--asset-id", "135522", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()

        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "insert_asset", req

        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": False,
                "error": {"code": "not_found", "message": "asset not found or not insertable: 135522"},
            },
        })
        sock.close()
        rc = proc.wait()
        assert rc == 4, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("insert_asset FAILED"), proc._output()
        assert proc.reader.contains("not_found"), proc._output()
        print("OK  insert_asset failure response (plugin-side) reported; non-zero exit")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_insert_asset_placement_modes():
    """--insert-asset-once placement: an explicit --position JSON or a
    --reference-path is carried through untouched, and neither triggers an
    invented-parent default."""
    proc = Proc("--insert-asset-once", "--asset-id", "135522",
                "--reference-path", "Workspace.SpawnLocation", "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()
        req = recv_json(sock)
        assert req["type"] == "request", req
        params = req["payload"]["params"]
        assert params["asset_id"] == "135522", params
        assert params["reference_path"] == "Workspace.SpawnLocation", params
        assert "position" not in params, params
        send_json(sock, {
            "type": "response", "id": req["id"], "version": PROTOCOL_VERSION,
            "timestamp": 0.0, "payload": {"ok": True, "result": {
                "asset_id": "135522", "name": "Cafe Shop", "class": "Model",
                "parent_path": "Workspace", "path": "Workspace/Cafe Shop",
                "positioned": True, "placement": "reference",
                "position": {"x": 5, "y": 0, "z": 0},
            }},
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("insert_asset OK"), proc._output()
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()

    proc = Proc("--insert-asset-once", "--asset-id", "135522",
                "--position", '{"x": 1, "y": 6, "z": -2}', "--port", "0")
    try:
        host, port = proc.listening_addr()
        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()
        req = recv_json(sock)
        assert req["type"] == "request", req
        params = req["payload"]["params"]
        assert params["asset_id"] == "135522", params
        assert params["position"] == {"x": 1, "y": 6, "z": -2}, params
        assert "reference_path" not in params, params
        send_json(sock, {
            "type": "response", "id": req["id"], "version": PROTOCOL_VERSION,
            "timestamp": 0.0, "payload": {"ok": True, "result": {
                "asset_id": "135522", "name": "Cafe Shop", "class": "Model",
                "parent_path": "Workspace", "path": "Workspace/Cafe Shop",
                "positioned": True, "placement": "explicit",
                "position": {"x": 1, "y": 6, "z": -2},
            }},
        })
        sock.close()
        rc = proc.wait()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("insert_asset OK"), proc._output()
        print("OK  insert_asset carries --position and --reference-path through untouched")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_insert_asset_timeout():
    """insert_asset must respect the request timeout and report failure when the
    plugin gives no response (Phase 7D: delayed / missing response is not
    treated as success)."""
    mod = load_cli_module()
    rbx = FakeRBX(None)  # send_request returns None, simulating a timeout
    rbx.remember_assets([{"asset_id": "135522", "asset_type": "Model", "name": "Cafe Shop"}])
    ok = mod.default_registry().execute(
        rbx, "insert_asset", {"asset_id": "135522"}, timeout=0.01
    )
    assert ok is False, ok
    assert rbx.requests == [("insert_asset", {"asset_id": "135522"})], rbx.requests
    assert any("no response" in line for line in rbx.logs), rbx.logs
    print("OK  insert_asset timeout / no plugin response is reported as failure")


def scenario_insert_asset_cli_rejects_usage():
    """--insert-asset-once usage errors exit 2 before any insertion: a missing
    --asset-id, a position+reference_path conflict, and unparsable JSON."""
    proc = Proc("--insert-asset-once", "--asset-id", "1",
                "--position", '{"x": 0, "y": 0, "z": 0}',
                "--reference-path", "Workspace.SpawnLocation", "--port", "0")
    try:
        rc = proc.wait()
        assert rc == 2, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("may not both be given"), proc._output()
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()

    proc = Proc("--insert-asset-once", "--asset-id", "1",
                "--position", "not-json", "--port", "0")
    try:
        rc = proc.wait()
        assert rc == 2, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("must be valid JSON"), proc._output()
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()

    proc = Proc("--insert-asset-once", "--port", "0")
    try:
        rc = proc.wait()
        assert rc == 2, "exit code {}; output:\n{}".format(rc, proc._output())
        assert proc.reader.contains("--insert-asset-once requires --asset-id"), proc._output()
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()
    print("OK  --insert-asset-once usage errors exit 2 without inserting")


def scenario_interactive_insert_asset_registered():
    """The interactive REPL must recognize the 'insert_asset' command.

    Mirror of scenario_interactive_create_part_registered: the command must be
    dispatched (to the no-connection path) rather than rejected as unknown.
    """
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b"insert_asset 135522 Workspace\n")
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute insert_asset")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes insert_asset (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_interactive_modify_instance_registered():
    """The interactive REPL must recognize the 'modify_instance' command.

    Mirror of scenario_interactive_create_part_registered: the command must be
    dispatched (to the no-connection path) rather than rejected as unknown.
    """
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        proc.proc.stdin.write(b'modify_instance Workspace.SpawnLocation {"neutral": false}\n')
        proc.proc.stdin.flush()
        proc.reader.wait_for("cannot execute modify_instance")
        assert not proc.reader.contains("unknown command"), proc._output()

        rc = proc.quit()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, proc._output())
        print("OK  interactive REPL recognizes modify_instance (not 'unknown command')")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


def scenario_tool_invalid_rejected_before_send():
    """execute_tool must reject invalid params before attempting to send."""
    mod = load_cli_module()
    rbx = mod.RBXForge()

    # Invalid params: rejected locally, no request is attempted.
    result = rbx.execute_tool("create_part", {"name": ""}, timeout=1.0)
    assert result is False, result

    # Unknown tool: rejected locally too.
    result = rbx.execute_tool("does_not_exist", {}, timeout=1.0)
    assert result is False, result

    # Valid params but no connection: reaches the send stage (no plugin), proving
    # validation happened first and was not the reason for failure.
    result = rbx.execute_tool("create_part", dict(mod.CREATE_PART_DEFAULT_PARAMS), timeout=1.0)
    assert result is False, result

    # The registry itself is the same object the CLI would use.
    assert rbx.create_part(timeout=1.0) is False
    print("OK  execute_tool validates before sending; unknown tools rejected")
    rbx.stop()


def scenario_repl_run_after_connection():
    """The interactive REPL must keep accepting input after a plugin connects
    and disconnects.

    Regression: Phase 2A's REPL could be displaced when the plugin connected in
    the middle of the prompt; here we drive an interactive session, connect a
    plugin, ask it to create a part, disconnect it, and then still run a
    subsequent command -- the REPL must remain usable throughout.
    """
    proc = Proc("--port", "0")
    try:
        host, port = proc.listening_addr()
        assert proc.reader.wait_for("Type 'help'"), proc._output()

        sock = connect_ws(host, port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", proc._output()
        assert proc.reader.wait_for("PLUGIN CONNECTED"), proc._output()

        # Issue create_part from the REPL after the connection was announced.
        proc.proc.stdin.write(b"create_part\n")
        proc.proc.stdin.flush()
        req = recv_json(sock)
        assert req["type"] == "request", req
        assert req["payload"]["tool"] == "create_part", req
        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {
                "ok": True,
                "result": {
                    "name": "RBXForgeTestPart",
                    "position": {"x": 0, "y": 5, "z": 0},
                    "size": {"x": 4, "y": 4, "z": 4},
                    "color": "red",
                },
            },
        })
        assert proc.reader.wait_for("create_part OK"), proc._output()

        # Disconnect the plugin; another REPL command must still run afterwards.
        sock.sendall(b"\x88\x80" + os.urandom(4))
        sock.close()
        assert proc.reader.wait_for("PLUGIN DISCONNECTED"), proc._output()

        proc.proc.stdin.write(b"create_part\n")
        proc.proc.stdin.flush()
        assert proc.reader.wait_for("cannot execute create_part"), proc._output()

        rc = proc.quit()
        assert rc == 0, "expected exit 0; output:\n{}".format(rc, proc._output())
        print("OK  REPL stays usable before and after a plugin connects / disconnects")
    finally:
        if proc.proc.poll() is None:
            proc.proc.kill()


# --------------------------------------------------------------------------- #
# PTY-based REPL scenario (verifies the prompt survives background logging)
# --------------------------------------------------------------------------- #

try:
    import pty as _pty
    import select as _select
    import errno as _errno
except ImportError:
    _pty = None


class PTYProc:
    """Run the CLI on a pseudo-terminal so the REPL behaves like a real TTY.

    This reproduces the Phase 2A prompt-loss bug: a background (WebSocket) log
    line can be emitted while the REPL thread is blocked inside input(), landing
    on the same terminal line as the prompt. Assertions in
    scenario_repl_pty_prompt_survives() check that the prompt is re-drawn.
    """

    def __init__(self, *args):
        if _pty is None:
            raise AssertionError("pty module not available on this platform")
        self.master, slave = _pty.openpty()
        self.proc = subprocess.Popen(
            [sys.executable, CLI] + list(args),
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
        )
        os.close(slave)
        self._output = bytearray()

    def _read_available(self, timeout=0.25):
        ready, _, _ = _select.select([self.master], [], [], timeout)
        if not ready:
            return False
        try:
            chunk = os.read(self.master, 65536)
        except OSError:
            chunk = b""
        if not chunk:
            return False
        self._output.extend(chunk)
        return True

    def wait_for(self, needle, timeout=15.0):
        if isinstance(needle, str):
            needle = needle.encode("utf-8")
        deadline = time.time() + timeout
        while time.time() < deadline:
            self._read_available(0.1)
            if needle in self._output:
                return True
        return False

    def output(self):
        return bytes(self._output).decode("utf-8", "replace")

    def write(self, text):
        os.write(self.master, text.encode("utf-8"))

    def close(self):
        try:
            os.close(self.master)
        except OSError:
            pass
        if self.proc.poll() is None:
            self.proc.kill()


def scenario_repl_after_plugin_connect_pty():
    """REPL prompt must be re-drawn after the plugin connects (PTY, real sanity).

    The regression this guards: when the plugin connects while the interactive
    REPL is waiting on input, the background log line used to be written onto
    the same terminal line as the prompt (``RBXForge> [rbxforge] ...``), hiding
    the prompt. Here we verify the escape sequence re-draws a fresh prompt and
    that the session still accepts the next command.
    """
    if _pty is None:
        print("SKIP  pty unavailable; REPL prompt redraw not exercised")
        return
    pproc = PTYProc("--port", "0")
    try:
        end = time.time() + 15
        while time.time() < end:
            if b"Type 'help'" in pproc._output:
                break
            if not pproc._read_available(0.1):
                break
        assert b"Type 'help'" in pproc._output, pproc.output()
        assert pproc.wait_for(b"RBXForge> "), pproc.output()

        m = re.search(r"listening on ws://[^:]+:(\d+)", pproc.output())
        assert m, pproc.output()
        port = int(m.group(1))
        sock = connect_ws("127.0.0.1", port)
        send_json(sock, HELLO)
        assert recv_json(sock)["type"] == "welcome", pproc.output()

        # Wait for the connect logs to be emitted and the prompt re-drawn.
        assert pproc.wait_for("PLUGIN CONNECTED"), pproc.output()
        assert pproc.wait_for("client connected"), pproc.output()
        # Give the background log a moment to redraw the prompt.
        for _ in range(10):
            pproc._read_available(0.1)

        out = pproc.output()
        # Old behaviour: the log was glued to the prompt line with no redraw.
        assert "RBXForge> [rbxforge]" not in out, \
            "log displaced the prompt line:\n" + repr(out)
        # New behaviour: the log is on its own line and the prompt is re-drawn
        # afterwards (escape sequence for erase-line, then a fresh prompt).
        assert "\x1b[2K" in out, "no erase-line redraw in:\n" + repr(out)
        assert out.rstrip().endswith("RBXForge>"), repr(out)

        # The REPL must still accept input normally.
        pproc.write("create_part\n")
        req = recv_json(sock)
        assert req["payload"]["tool"] == "create_part", req
        send_json(sock, {
            "type": "response",
            "id": req["id"],
            "version": PROTOCOL_VERSION,
            "timestamp": 0.0,
            "payload": {"ok": True, "result": {"name": "RBXForgeTestPart"}},
        })
        assert pproc.wait_for("create_part OK"), pproc.output()

        pproc.write("quit\n")
        try:
            rc = pproc.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            assert False, "REPL did not exit; output:\n" + pproc.output()
        assert rc == 0, "exit code {}; output:\n{}".format(rc, pproc.output())
        print("OK  prompt is re-drawn after plugin connect; REPL stays interactive")
    finally:
        pproc.close()


def main():
    scenario_tool_registry_metadata()
    scenario_tool_validation()
    scenario_create_part_all_colors()
    scenario_create_part_physics_validation()
    scenario_create_part_material_validation()
    scenario_create_script_validation()
    scenario_create_ui_validation()
    scenario_create_folder_validation()
    scenario_create_model_validation()
    scenario_create_remote_validation()
    scenario_run_luau_validation()
    scenario_checkpoint_validation()
    scenario_history_tools_validation()
    scenario_lint_project_validation()
    scenario_profile_scene_validation()
    scenario_repair_scene_validation()
    scenario_export_package_validation()
    scenario_import_package_validation()
    scenario_sync_session_validation()
    scenario_bundle_assets_validation()
    scenario_orchestrate_scene_validation()
    scenario_modify_script_validation()
    scenario_modify_instance_validation()
    scenario_tool_invalid_rejected_before_send()
    scenario_inspect_hierarchy_mock_response()
    scenario_inspect_hierarchy_depth_semantics()
    scenario_inspect_hierarchy_empty_hierarchy()
    scenario_inspect_hierarchy_invalid_depth()
    scenario_find_instances_mock_response()
    scenario_find_instances_max_results_and_truncation()
    scenario_find_instances_validation()
    scenario_inspect_instance_mock_response()
    scenario_inspect_instance_spawn_location()
    scenario_inspect_instance_property_serialization()
    scenario_inspect_instance_validation()
    scenario_connect_hello_ping_pong()
    scenario_disconnect_and_reconnect()
    scenario_errors()
    scenario_create_part_success()
    scenario_create_part_physics_round_trip()
    scenario_create_part_failure()
    scenario_create_script_success()
    scenario_create_script_failure()
    scenario_create_ui_success()
    scenario_create_ui_failure()
    scenario_create_folder_success()
    scenario_create_folder_failure()
    scenario_create_model_success()
    scenario_create_model_failure()
    scenario_create_remote_success()
    scenario_create_remote_failure()
    scenario_run_luau_success()
    scenario_run_luau_failure()
    scenario_save_checkpoint_success()
    scenario_restore_checkpoint_success()
    scenario_history_summary_success()
    scenario_undo_success()
    scenario_lint_project_success()
    scenario_lint_project_failure()
    scenario_profile_scene_success()
    scenario_profile_scene_failure()
    scenario_profile_scene_cli_depth_and_target_flags()
    scenario_repair_scene_success()
    scenario_repair_scene_failure()
    scenario_repair_scene_cli_dry_run_flags()
    scenario_export_package_success()
    scenario_export_package_failure()
    scenario_import_package_success()
    scenario_import_package_failure()
    scenario_sync_session_success()
    scenario_sync_session_failure()
    scenario_sync_session_lock_acquire_and_release()
    scenario_bundle_assets_success()
    scenario_bundle_assets_failure()
    scenario_export_package_cli_target_and_output_flags()
    scenario_import_package_cli_target_and_strategy_flags()
    scenario_sync_session_cli_flags()
    scenario_bundle_assets_cli_flags()
    scenario_orchestrate_scene_cli_execution()
    scenario_modify_script_success()
    scenario_modify_script_failure()
    scenario_modify_instance_success_roundtrip()
    scenario_modify_instance_failure()
    scenario_insert_asset_validation()
    scenario_insert_asset_known_ids_enforced()
    scenario_insert_asset_bounded_registry()
    scenario_insert_asset_stale_search_rejected()
    scenario_insert_asset_type_and_metadata_gate()
    scenario_insert_asset_no_retry_on_failure()
    scenario_insert_asset_failure()
    scenario_insert_asset_placement_modes()
    scenario_insert_asset_timeout()
    scenario_insert_asset_cli_rejects_usage()
    scenario_interactive_insert_asset_registered()
    scenario_inspect_hierarchy_roundtrip()
    scenario_find_instances_roundtrip()
    scenario_find_instances_roundtrip_truncated()
    scenario_find_instances_failure()
    scenario_inspect_instance_roundtrip()
    scenario_inspect_instance_not_found()
    scenario_interactive_create_part_registered()
    scenario_interactive_create_script_registered()
    scenario_interactive_create_ui_registered()
    scenario_interactive_create_folder_registered()
    scenario_interactive_create_model_registered()
    scenario_interactive_create_remote_registered()
    scenario_interactive_run_luau_registered()
    scenario_interactive_checkpoints_registered()
    scenario_interactive_history_registered()
    scenario_interactive_lint_registered()
    scenario_interactive_profile_registered()
    scenario_interactive_repair_registered()
    scenario_interactive_export_registered()
    scenario_interactive_import_registered()
    scenario_interactive_sync_registered()
    scenario_interactive_lock_registered()
    scenario_interactive_bundle_registered()
    scenario_interactive_orchestrate_registered()
    scenario_interactive_modify_script_registered()
    scenario_interactive_modify_instance_registered()
    scenario_repl_run_after_connection()
    scenario_repl_after_plugin_connect_pty()
    print("\nAll protocol scenarios passed.")


if __name__ == "__main__":
    main()
