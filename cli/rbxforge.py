#!/usr/bin/env python3
"""RBXForge CLI - Phase 3C: local connection, tool layer, interactive AI REPL.

Runs a local WebSocket server on 127.0.0.1. The RBXForge Studio plugin (see
plugin/rbxforge.lua) connects to this process. This milestone implements:

- connection detection (the CLI reports when the plugin connects / disconnects)
- a hello/welcome handshake
- a test message: ping -> pong
- a tool registry (name, description, input schema) that validates arguments
  before sending a request; create_part is the first registered tool,
  create_script (Phase 6A) creates a Luau script, modify_instance (Phase 6B)
  modifies an allowlisted set of properties on an existing instance,
  inspect_hierarchy (Phase 4A) snapshots the Workspace instance tree,
  find_instances (Phase 4B) searches the live Workspace hierarchy by name,
  inspect_instance (Phase 4C) inspects one instance by its full path
  (request/response over the same socket), asset_search (Phase 7A) searches
  the Roblox Creator Store over the Open Cloud API -- a read-only local HTTP
  call that intentionally does NOT use the WebSocket/plugin path, and
  recommend_assets (Phase 7B) ranks those search results into a bounded,
  explainable recommendation list (also read-only, local, no WebSocket)
- an interactive AI REPL: ordinary text input is sent to the AI agent
  (cli/agent.py, Phase 4D), which drives a bounded multi-step loop - the model
  can call the inspection tools for project context, then an action tool such
  as create_part - all validated against the ToolRegistry and executed over the
  same protocol. A real prompt like "create a red cube" reaches Studio via
  create_part. Existing commands (ping / status / create_part / help / quit)
  still work, and 'ask' runs the agent explicitly.
- insert_asset (Phase 7C) inserts a Creator Store asset (by the exact id a
  prior asset_search / recommend_assets returned in this session) into the
  Studio project via the plugin, so the AI can search, rank, select, and
  place a real asset. The CLI refuses ids that never came from a search
  (the model can never invent one), validates the asset before anything is
  sent, and the plugin resolves the parent, places the asset (explicit
  position, near a referenced instance, or beside the SpawnLocation), and
  reports the resulting instance path. Phase 7D makes the Agent path
  reliable: after a successful insertion the agent automatically verifies
  the placed instance with inspect_instance at the reported path and fails
  closed if the instance is missing or does not match.
- build (Phase 8A) is an Agent-side orchestration tool for scene-aware
  multi-object construction. The model declares a build plan (e.g. "small
  shop near the SpawnLocation"), inspects the scene, executes multiple
  create_part / create_script / insert_asset / modify_instance steps in a
  bounded loop, and the agent verifies every created path before reporting
  success. plan_build (Phase 8B) makes the planning explicit: the model
  submits a structured plan of up to 5 validated steps before executing it.
  The Agent tracks the plan, skips redundant scene inspections, and always
  reports what was built in plain language.
- edit_build / recent_build_context / delete_instance (Phase 8D) enable
  iterative refinement of an existing build. The Agent remembers a
  lightweight context of recently-created objects, reads it on follow-up
  requests, and applies the smallest set of changes (modify, create, or
  delete) needed to satisfy the user's intent. Deletion is restricted to
  objects from the recent build context or touched in the current edit.
- analyze_scene (Phase 9A) provides bounded, deterministic scene analysis
  before builds and edits. It reads the Workspace hierarchy, identifies
  landmarks, major models, groups of related objects, class counts, and
  optionally objects matching a query, so the model can understand larger
  scenes without repeated low-level inspection calls. It is read-only and
  stays within strict depth/result/size limits.
- decompose_intent (Phase 9B) translates natural-language build/edit goals
  into a structured, bounded execution plan that uses only tools RBXForge
  already implements. It identifies the requested outcome, relevant existing
  objects, required changes, dependencies, spatial constraints, verification
  criteria, and unsupported capabilities. It is read-only and never changes
  the project.
  It never allows unbounded planning, arbitrary code execution, or
  unrestricted deletion.

Standard library only; no external dependencies.

Usage:
    rbxforge [--host HOST] [--port PORT]
    rbxforge --ping-once [--host HOST] [--port PORT] [--timeout SEC]
    rbxforge --create-part-once [--host HOST] [--port PORT] [--timeout SEC]
                                  [--request-timeout SEC]
    rbxforge --inspect-hierarchy-once [--host HOST] [--port PORT]
                  [--depth N] [--timeout SEC] [--request-timeout SEC]
    rbxforge --find-instances-once --query TEXT [--host HOST] [--port PORT]
                  [--max-results N] [--timeout SEC] [--request-timeout SEC]
    rbxforge --inspect-instance-once --path PATH [--host HOST] [--port PORT]
                  [--timeout SEC] [--request-timeout SEC]
    rbxforge --modify-instance-once --path PATH --properties JSON
                  [--host HOST] [--port PORT] [--timeout SEC] [--request-timeout SEC]
    rbxforge --asset-search-once --query TEXT [--asset-type TYPE] [--max-results N]
                  [--host HOST] [--port PORT] [--request-timeout SEC]
    rbxforge --recommend-assets-once --query TEXT [--asset-type TYPE] [--creator NAME]
                  [--max-results N] [--max-recommendations N]
                  [--host HOST] [--port PORT] [--request-timeout SEC]
    rbxforge --insert-asset-once --asset-id ID [--parent-path PATH]
                  [--position JSON] [--reference-path PATH]
                  [--host HOST] [--port PORT] [--timeout SEC] [--request-timeout SEC]

AI configuration comes from the environment (see cli/providers.py): set
RBXFORGE_PROVIDER/RBXFORGE_MODEL for the provider used by 'ask' and by plain
prompt input. The read-only asset_search tool (Phase 7A) searches the Roblox
Creator Store over the Open Cloud API and needs RBXFORGE_OPEN_CLOUD_API_KEY
(see cli/roblox_assets.py); recommend_assets (Phase 7B) ranks those results
into a bounded, explainable recommendation list (see cli/asset_ranking.py).
Both run locally and do not touch the plugin.

insert_asset (Phase 7C/7D) goes over the WebSocket to the plugin and needs a
connected Studio session. It only accepts asset ids that a prior
asset_search / recommend_assets call in the same RBXForge session returned,
so the AI can never invent an id; --insert-asset-once is the explicit
human exception (the id is typed on the command line). In the Agent path
(Phase 7D) the insertion is automatically verified with inspect_instance
before success is reported.

Protocol details: see docs/PROTOCOL.md.
"""

import argparse
import base64
import hashlib
import json
import re
import socket
import struct
import sys
import threading
import time

try:
    from cli.session_history import SessionHistory
except ImportError:
    try:
        from session_history import SessionHistory
    except ImportError:
        SessionHistory = None

__version__ = "1.0.0"
APP_VERSION = "1.0.0"
PROTOCOL_VERSION = 1
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 7676
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
RECV_TIMEOUT = 5.0

# When this file runs as the CLI script the interpreter registers it only as
# "__main__". cli/agent.py imports "rbxforge" to reach the tool layer; without
# the alias below it would load a second copy and get distinct classes (its
# except-clauses would then never match this module's UnknownToolError /
# InvalidParamsError). Registering this module under "rbxforge" makes the agent
# use the same class objects.
# The manual importlib loader used by tests does not register this module in
# sys.modules, so only alias when the module is actually registered under its
# own name (real import / __main__ paths) and "rbxforge" is not taken.
if sys.modules.get("rbxforge") is None and sys.modules.get(__name__) is not None:
    sys.modules["rbxforge"] = sys.modules[__name__]

# --------------------------------------------------------------------------- #
# Minimal RFC 6455 WebSocket framing. Only text frames plus the control frames
# (close / ping / pong) needed for a clean connection are handled.
# --------------------------------------------------------------------------- #


def _ws_encode_frame(payload: bytes, opcode: int) -> bytes:
    header = bytes([0x80 | opcode])
    n = len(payload)
    if n <= 125:
        header += bytes([n])
    elif n <= 0xFFFF:
        header += struct.pack(">BH", 126, n)
    else:
        header += struct.pack(">BQ", 127, n)
    return header + payload


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("connection closed")
        data += chunk
    return data


def server_handshake(sock: socket.socket) -> dict:
    """Perform the server side of the WebSocket opening handshake."""
    sock.settimeout(10.0)
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError("connection closed during handshake")
        data += chunk
    head = data.split(b"\r\n\r\n", 1)[0].decode("latin-1")
    lines = head.split("\r\n")
    parts = lines[0].split(" ")
    if len(parts) < 3:
        raise ConnectionError("malformed request line")
    headers = {}
    for line in lines[1:]:
        if ":" in line:
            key, _, value = line.partition(":")
            headers[key.strip().lower()] = value.strip()
    if headers.get("upgrade", "").lower() != "websocket":
        raise ConnectionError("not a WebSocket upgrade request")
    key = headers.get("sec-websocket-key")
    if not key:
        raise ConnectionError("missing Sec-WebSocket-Key header")
    accept = base64.b64encode(
        hashlib.sha1((key + WS_GUID).encode("ascii")).digest()
    ).decode("ascii")
    response = (
        "HTTP/1.1 101 Switching Protocols\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Accept: " + accept + "\r\n"
        "\r\n"
    )
    sock.sendall(response.encode("ascii"))
    return {
        "method": parts[0],
        "path": parts[1],
        "version": parts[2],
        "headers": headers,
    }


def read_frame(sock: socket.socket):
    """Read one frame; returns (opcode, unmasked_payload_bytes)."""
    header = _recv_exact(sock, 2)
    b1, b2 = header[0], header[1]
    opcode = b1 & 0x0F
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack(">H", _recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack(">Q", _recv_exact(sock, 8))[0]
    masked = (b2 & 0x80) != 0
    mask = _recv_exact(sock, 4) if masked else None
    payload = _recv_exact(sock, length) if length else b""
    if mask is not None:
        payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    return opcode, payload


class WSConnection:
    """A single established WebSocket connection on the server side."""

    def __init__(self, sock, addr):
        self.sock = sock
        self.addr = addr
        self.sock.settimeout(RECV_TIMEOUT)
        self.closed = False
        self.name = None   # set when the plugin sends hello
        self.version = None
        self.protocol = None

    def send_text(self, text):
        if self.closed:
            return False
        try:
            self.sock.sendall(_ws_encode_frame(text.encode("utf-8"), 0x1))
            return True
        except OSError:
            self.close()
            return False

    def send_json(self, obj):
        return self.send_text(json.dumps(obj))

    def send_close(self):
        try:
            self.sock.sendall(_ws_encode_frame(b"", 0x8))
        except OSError:
            pass

    def close(self):
        if self.closed:
            return
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass


class WSServer:
    """Threaded local-only WebSocket server with callback hooks."""

    def __init__(self, host, port, on_open=None, on_message=None, on_close=None):
        self.host = host
        self.port = port
        self.on_open = on_open
        self.on_message = on_message
        self.on_close = on_close
        self.sock = None
        self.connections = []
        self.lock = threading.Lock()
        self._stopped = threading.Event()

    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((self.host, self.port))
        self.sock.listen(4)
        self.sock.settimeout(1.0)
        address = self.sock.getsockname()
        self.port = address[1]
        self._thread = threading.Thread(
            target=self._accept_loop, name="ws-accept", daemon=True
        )
        self._thread.start()
        return address

    def _accept_loop(self):
        while not self._stopped.is_set():
            try:
                conn, addr = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(
                target=self._handle, args=(conn, addr), name="ws-conn", daemon=True
            ).start()

    def _handle(self, conn, addr):
        try:
            server_handshake(conn)
        except Exception:
            try:
                conn.close()
            except OSError:
                pass
            return
        client = WSConnection(conn, addr)
        with self.lock:
            self.connections.append(client)
        try:
            if self.on_open:
                self.on_open(client)
            self._read_loop(client)
        finally:
            client.close()
            with self.lock:
                if client in self.connections:
                    self.connections.remove(client)
            if self.on_close:
                self.on_close(client)

    def _read_loop(self, client):
        while not self._stopped.is_set() and not client.closed:
            try:
                opcode, payload = read_frame(client.sock)
            except socket.timeout:
                continue
            except (OSError, ConnectionError):
                break
            if opcode == 0x8:  # close
                client.send_close()
                break
            elif opcode == 0x9:  # ping
                try:
                    client.sock.sendall(_ws_encode_frame(payload, 0xA))
                except OSError:
                    break
            elif opcode == 0xA:  # pong
                continue
            elif opcode == 0x1:  # text
                try:
                    text = payload.decode("utf-8")
                except UnicodeDecodeError:
                    continue
                if self.on_message:
                    self.on_message(client, text)
            elif opcode == 0x2:  # binary - unsupported in this milestone
                if self.on_message:
                    self.on_message(client, None)
                continue
            else:
                break

    def stop(self):
        self._stopped.set()
        with self.lock:
            clients = list(self.connections)
        for client in clients:
            client.close()
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# Terminal output coordination
# --------------------------------------------------------------------------- #


class REPLConsole:
    """Serialize stdout writes so the interactive prompt survives background I/O.

    WebSocket events (connect / disconnect / messages) are logged from daemon
    threads while the REPL thread may be waiting on ``input()``. A plain
    ``print()`` from a background thread then lands in the middle of the prompt
    line (e.g. ``RBXForge> [rbxforge] PLUGIN CONNECTED``), displacing the prompt
    and making interactive input unreliable.

    This console makes prompt drawing and message writing one critical section:
    when a message must be written while a prompt is visible, it first moves the
    cursor back to the start of the line, erases the line, writes the message,
    and finally re-draws the prompt, so the prompt stays present and usable.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._prompt = None

    def set_prompt(self, prompt_text):
        """Remember the active prompt for re-drawing; None disables it."""
        self._prompt = prompt_text

    def draw_prompt(self):
        """Print the prompt. Blocking input is expected after this call."""
        with self._lock:
            if self._prompt is not None:
                sys.stdout.write(self._prompt)
                sys.stdout.flush()

    def _write(self, message):
        if self._prompt is None:
            sys.stdout.write(message)
            return
        # Move to column 0, erase the current line, write the message, then
        # re-draw the prompt so it is not lost behind the message.
        sys.stdout.write("\r\x1b[2K" + message + self._prompt)

    def log(self, message):
        with self._lock:
            self._write("[rbxforge] " + message + "\n")
            sys.stdout.flush()

    def error(self, message):
        with self._lock:
            if self._prompt is None:
                sys.stderr.write("[rbxforge] error: " + message + "\n")
            else:
                # Mirror the log behaviour: clear the prompt line on stderr too
                # (the terminal still renders it over the prompt).
                sys.stderr.write("\r\x1b[2K[rbxforge] error: " + message + "\n")
                sys.stdout.write(self._prompt)
                sys.stdout.flush()
            sys.stderr.flush()


# --------------------------------------------------------------------------- #
# Tool layer (see docs/TOOLS.md and docs/PROTOCOL.md)
# --------------------------------------------------------------------------- #


class ToolError(Exception):
    """Base class for tool-layer errors."""


class UnknownToolError(ToolError):
    """Raised when a tool name is not registered."""


class InvalidParamsError(ToolError):
    """Raised when params do not match a tool's input schema."""


class InsertionPolicyError(ToolError):
    """Raised when insert_asset is rejected before anything is sent (Phase 7D).

    Carries a machine-readable ``code`` and a complete ``message`` describing
    why the insertion was not allowed (invented id, missing/invalid metadata,
    non-insertable asset type, stale search results, conflicting placement).
    ``str(exc)`` is the human-readable message, so callers surface it directly.
    """

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def _validate_value(value, spec, path):
    """Validate one value against a schema fragment; returns an error string or None.

    The schema is a small JSON-like object with a ``type`` key. Supported types:
    ``object`` (with ``properties`` and ``required``), ``array`` (with
    ``items``, ``minItems``, ``maxItems``), ``vec3`` (an object with numeric x,
    y, z), ``string`` (optionally ``min_length`` / ``enum``), ``number``, and
    ``boolean``.
    """
    kind = spec.get("type")
    if kind == "object":
        if not isinstance(value, dict):
            return path + " must be an object"
        if "min_properties" in spec and len(value) < spec["min_properties"]:
            return path + " must have at least {0} propert(y/ies)".format(
                spec["min_properties"])
        for required in spec.get("required", []):
            if required not in value:
                return path + " is missing required property '" + required + "'"
        declared = spec.get("properties", {})
        # ``additionalProperties: False`` rejects keys that are not in the
        # explicit allowlist (used by modify_instance's properties object so no
        # arbitrary property name supplied by the model reaches the plugin).
        if spec.get("additionalProperties") is False:
            for key in value:
                if key not in declared:
                    return path + " has an unsupported property '" + key + "'"
        for key, child in declared.items():
            if key in value:
                error = _validate_value(value[key], child, path + "." + key)
                if error is not None:
                    return error
    elif kind == "array":
        if not isinstance(value, list):
            return path + " must be an array"
        if "minItems" in spec and len(value) < spec["minItems"]:
            return path + " must have at least {0} item(s)".format(spec["minItems"])
        if "maxItems" in spec and len(value) > spec["maxItems"]:
            return path + " must have at most {0} item(s)".format(spec["maxItems"])
        item_spec = spec.get("items")
        if item_spec is not None:
            for index, item in enumerate(value):
                error = _validate_value(item, item_spec, path + "[" + str(index) + "]")
                if error is not None:
                    return error
    elif kind == "vec3":
        if not isinstance(value, dict):
            return path + " must be an object with numeric x, y, z"
        for axis in ("x", "y", "z"):
            component = value.get(axis)
            if isinstance(component, bool) or not isinstance(component, (int, float)):
                return path + "." + axis + " must be a number"
    elif kind == "string":
        if not isinstance(value, str):
            return path + " must be a string"
        if "min_length" in spec and len(value) < spec["min_length"]:
            return path + " must be at least {0} character(s)".format(spec["min_length"])
        if "max_length" in spec and len(value) > spec["max_length"]:
            return path + " must be at most {0} character(s)".format(spec["max_length"])
        if "pattern" in spec and re.fullmatch(spec["pattern"], value) is None:
            return path + " must match the pattern " + spec["pattern"]
        if "enum" in spec and value not in spec["enum"]:
            choices = ", ".join(repr(choice) for choice in spec["enum"])
            return path + " must be one of " + choices
    elif kind in ("number", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return path + (" must be an integer" if kind == "integer" else " must be a number")
        if (kind == "integer" or spec.get("integer")) and (value != int(value) or isinstance(value, float)):
            return path + " must be an integer"
        if "minimum" in spec and value < spec["minimum"]:
            return path + " must be at least {0}".format(spec["minimum"])
        if "maximum" in spec and value > spec["maximum"]:
            return path + " must be at most {0}".format(spec["maximum"])
    elif kind == "boolean":
        if not isinstance(value, bool):
            return path + " must be a boolean"
    else:
        return path + " uses an unsupported schema type: {0!r}".format(kind)
    return None


class Tool:
    """A single RBXForge operation: metadata plus parameter handling.

    ``input_schema`` is a small JSON-like object the CLI validates arguments
    against before any request is sent. ``run`` is the caller-side executor: a
    callable ``run(rbx, validated_params, timeout)`` that turns a validated call
    into the protocol's request/response exchange.
    """

    def __init__(self, name, description, input_schema, run):
        self.name = name
        self.description = description
        self.input_schema = input_schema
        self._run = run

    def validate(self, params):
        """Validate ``params`` against the input schema; raise on failure."""
        error = _validate_value(params, self.input_schema, "params")
        if error is not None:
            raise InvalidParamsError(error)
        return params

    def run(self, rbx, params, timeout=10.0):
        return self._run(rbx, params, timeout)


class ToolRegistry:
    """Ordered collection of tools keyed by name."""

    def __init__(self):
        self._tools = {}

    def register(self, tool):
        if tool.name in self._tools:
            raise ValueError("a tool named {0!r} is already registered".format(tool.name))
        self._tools[tool.name] = tool

    def get(self, name):
        return self._tools.get(name)

    def list(self):
        return [self._tools[name] for name in sorted(self._tools)]

    def execute(self, rbx, name, params, timeout=10.0):
        """Validate ``params`` for the named tool, then run it over the protocol."""
        tool = self.get(name)
        if tool is None:
            raise UnknownToolError("unknown tool: {0}".format(name))
        validated = tool.validate(params)
        return tool.run(rbx, validated, timeout)


CREATE_PART_COLORS = ["red", "blue", "green", "yellow", "white", "black", "gray"]

# Single source of truth for the create_part material enum (Phase 5C). The CLI
# validates this list first and the plugin validates it again; the model-facing
# schema inherits it automatically through the schema conversion.
CREATE_PART_MATERIALS = [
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

CREATE_PART_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "min_length": 1},
        "position": {"type": "vec3"},
        "size": {"type": "vec3"},
        "color": {"type": "string", "enum": CREATE_PART_COLORS},
        # Phase 5B: optional physics flags. Omitted by the model/CLI, they fall
        # back to the defaults below (also applied by the plugin) so existing
        # create_part calls behave exactly as before.
        "anchored": {"type": "boolean", "default": True},
        "can_collide": {"type": "boolean", "default": True},
        # Phase 5C: optional material. Omitted it defaults to Plastic (also
        # applied independently by the plugin); case- and value-mismatches are
        # rejected by the CLI enum before send.
        "material": {"type": "string", "enum": CREATE_PART_MATERIALS, "default": "Plastic"},
    },
    "required": ["name", "position", "size", "color"],
}

CREATE_PART_DEFAULT_PARAMS = {
    "name": "RBXForgeTestPart",
    "position": {"x": 0, "y": 5, "z": 0},
    "size": {"x": 4, "y": 4, "z": 4},
    "color": "red",
    "anchored": True,
    "can_collide": True,
    "material": "Plastic",
}


def create_part_tool():
    """Build the create_part tool (the fixed-phase test parameters are the CLI
    defaults; the tool itself accepts any schema-valid parameters)."""

    def run(rbx, params, timeout):
        response = rbx.send_request("create_part", params, timeout)
        if response is None:
            rbx.log("create_part failed: no response from the plugin")
            return False
        if response.get("ok"):
            part = response.get("result") or {}
            rbx.log("create_part OK: created {0}".format(part.get("name")))
            return True
        error = response.get("error") or {}
        rbx.log("create_part FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "create_part",
        "Create a Part in workspace with the given name, position, size, and color.",
        CREATE_PART_SCHEMA,
        run,
    )


# Single source of truth for the create_script type enum (Phase 6). The CLI
# validates this list first and the plugin validates it again; the model-facing
# schema inherits it automatically through the schema conversion.
CREATE_SCRIPT_TYPES = ["Script", "LocalScript", "ModuleScript"]

CREATE_SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "min_length": 1},
        "type": {"type": "string", "enum": CREATE_SCRIPT_TYPES, "default": "Script"},
        # Optional game-rooted parent path (e.g. "ServerScriptService.Scripts").
        # When omitted the plugin uses the per-type default container. The CLI
        # only checks it is a non-empty string; the plugin resolves it.
        "parent_path": {"type": "string", "min_length": 1},
        # Optional Luau source. Omitted (or empty) creates an empty script.
        "source": {"type": "string", "default": ""},
    },
    "required": ["name"],
}

CREATE_SCRIPT_DEFAULT_PARAMS = {
    "name": "RBXForgeTestScript",
    "type": "Script",
    "parent_path": "ServerScriptService",
    "source": 'print("Hello from RBXForge")\n',
}

# UI types supported by the create_ui tool (Phase 5D).
UI_TYPES = [
    "ScreenGui",
    "Frame",
    "TextLabel",
    "TextButton",
    "ImageLabel",
    "TextBox",
]

# Single source of truth for the create_ui schema (Phase 5D). The CLI validates
# this list first and the plugin validates it again; the model-facing schema
# inherits it automatically through the schema conversion.
CREATE_UI_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "min_length": 1},
        "type": {"type": "string", "enum": UI_TYPES, "default": "ScreenGui"},
        # Optional game-rooted parent path (e.g. "StarterGui" or
        # "StarterGui/MainScreen"). When omitted, ScreenGui defaults to
        # game.StarterGui.
        "parent_path": {"type": "string", "min_length": 1},
        # Visible state of the ScreenGui.
        "enabled": {"type": "boolean", "default": True},
        # Whether the GUI resets when the player respawns (ScreenGui only).
        "resetOnSpawn": {"type": "boolean", "default": False},
        # Visibility state for GuiObjects (Frame, TextLabel, etc.).
        "visible": {"type": "boolean", "default": True},
        # Text string for TextLabel, TextButton, TextBox.
        "text": {"type": "string"},
        # Background color for GuiObjects using the standard color palette.
        "background_color": {"type": "string", "enum": CREATE_PART_COLORS},
        # Text color for text-bearing GuiObjects using the standard color palette.
        "text_color": {"type": "string", "enum": CREATE_PART_COLORS},
    },
    "required": ["name"],
}

CREATE_UI_DEFAULT_PARAMS = {
    "name": "RBXForgeUIScreen",
    "type": "ScreenGui",
    "parent_path": "StarterGui",
    "enabled": True,
    "resetOnSpawn": False,
}


def create_script_tool():
    """Build the create_script tool (Phase 6).

    Creates a Luau script (Script/LocalScript/ModuleScript) in the project via
    the plugin, placed at the given parent path (game-rooted) or the plugin's
    per-type default container when omitted. The CLI validates name/type/source
    first; the plugin re-validates and resolves the parent.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("create_script", params, timeout)
        if response is None:
            rbx.log("create_script failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("create_script OK: created {0} ({1}) at {2} ({3} chars)".format(
                result.get("name"), result.get("type"),
                result.get("path", "?"), result.get("source_length", "?")
            ))
            return True
        error = response.get("error") or {}
        rbx.log("create_script FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "create_script",
        "Create a Luau script (Script, LocalScript, or ModuleScript) in the "
        "project. parent_path is optional and game-rooted (e.g. "
        "'ServerScriptService.Scripts'); when omitted the plugin uses the "
        "per-type default container (ServerScriptService for Script, "
        "StarterPlayer.StarterPlayerScripts for LocalScript, ReplicatedStorage "
        "for ModuleScript). source is optional Luau source code.",
        CREATE_SCRIPT_SCHEMA,
        run,
    )


def create_ui_tool():
    """Build the create_ui tool (Phase 5D).

    Creates a ScreenGui (or other UI type) in the project via the plugin,
    placed at the given parent path (game-rooted) or the plugin's default
    container. The CLI validates name/type/enabled/resetOnSpawn first;
    the plugin re-validates and resolves the parent.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("create_ui", params, timeout)
        if response is None:
            rbx.log("create_ui failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("create_ui OK: created {0} ({1}) at {2}".format(
                result.get("name"), result.get("type"),
                result.get("path", "?"),
            ))
            return True
        error = response.get("error") or {}
        rbx.log("create_ui FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "create_ui",
        "Create a ScreenGui in the project. parent_path is optional and "
        "game-rooted (e.g. 'CoreGui'); when omitted the plugin uses the "
        "default container (game.CoreGui). enabled controls visibility "
        "(default true); resetOnSpawn controls whether the GUI resets on "
        "player respawn (default false).",
        CREATE_UI_SCHEMA,
        run,
    )


# Folder creation schema (Phase 5E).
CREATE_FOLDER_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "min_length": 1},
        "parent_path": {"type": "string", "min_length": 1, "default": "Workspace"},
    },
    "required": ["name"],
}

CREATE_FOLDER_DEFAULT_PARAMS = {
    "name": "RBXForgeFolder",
    "parent_path": "Workspace",
}


def create_folder_tool():
    """Build the create_folder tool (Phase 5E).

    Creates a Folder instance in the project via the plugin, placed at
    parent_path (game-rooted, defaults to Workspace).
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("create_folder", params, timeout)
        if response is None:
            rbx.log("create_folder failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("create_folder OK: created {0} at {1}".format(
                result.get("name"), result.get("path", "?"),
            ))
            return True
        error = response.get("error") or {}
        rbx.log("create_folder FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "create_folder",
        "Create a Folder in the project for organizing instances. parent_path is "
        "optional and game-rooted (e.g. 'Workspace' or 'ReplicatedStorage'); "
        "when omitted it defaults to Workspace.",
        CREATE_FOLDER_SCHEMA,
        run,
    )


# Model creation schema (Phase 5E).
CREATE_MODEL_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "min_length": 1},
        "parent_path": {"type": "string", "min_length": 1, "default": "Workspace"},
        "primary_part_path": {"type": "string", "min_length": 1},
    },
    "required": ["name"],
}

CREATE_MODEL_DEFAULT_PARAMS = {
    "name": "RBXForgeModel",
    "parent_path": "Workspace",
}


def create_model_tool():
    """Build the create_model tool (Phase 5E).

    Creates a Model instance in the project via the plugin, placed at
    parent_path (game-rooted, defaults to Workspace).
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("create_model", params, timeout)
        if response is None:
            rbx.log("create_model failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("create_model OK: created {0} at {1}".format(
                result.get("name"), result.get("path", "?"),
            ))
            return True
        error = response.get("error") or {}
        rbx.log("create_model FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "create_model",
        "Create a Model in the project to group parts and assemblies. parent_path is "
        "optional and game-rooted (default Workspace). primary_part_path is optional "
        "and names a child BasePart to assign as model.PrimaryPart.",
        CREATE_MODEL_SCHEMA,
        run,
    )


# Script modification schema (Phase 6C).
MODIFY_SCRIPT_MODES = ["replace", "append"]

MODIFY_SCRIPT_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "min_length": 1},
        "source": {"type": "string"},
        "mode": {"type": "string", "enum": MODIFY_SCRIPT_MODES, "default": "replace"},
    },
    "required": ["path", "source"],
}

MODIFY_SCRIPT_DEFAULT_PARAMS = {
    "path": "ServerScriptService/RBXForgeTestScript",
    "source": 'print("Updated by RBXForge")\n',
    "mode": "replace",
}


def modify_script_tool():
    """Build the modify_script tool (Phase 6C).

    Updates the Luau source code of an existing Script, LocalScript, or
    ModuleScript in the project via the plugin at the given game-rooted path.
    Supports 'replace' (default) or 'append' mode.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("modify_script", params, timeout)
        if response is None:
            rbx.log("modify_script failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("modify_script OK: updated {0} at {1} ({2} chars, mode={3})".format(
                result.get("name"), result.get("path", "?"),
                result.get("source_length", "?"), result.get("mode", "replace")
            ))
            return True
        error = response.get("error") or {}
        rbx.log("modify_script FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "modify_script",
        "Modify the Luau source code of an existing Script, LocalScript, or "
        "ModuleScript at the specified path. mode can be 'replace' (default) "
        "or 'append'.",
        MODIFY_SCRIPT_SCHEMA,
        run,
    )


# Remote instance creation schema (Phase 6D).
REMOTE_TYPES = ["RemoteEvent", "RemoteFunction"]

CREATE_REMOTE_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "min_length": 1},
        "type": {"type": "string", "enum": REMOTE_TYPES, "default": "RemoteEvent"},
        "parent_path": {"type": "string", "min_length": 1, "default": "ReplicatedStorage"},
    },
    "required": ["name"],
}

CREATE_REMOTE_DEFAULT_PARAMS = {
    "name": "RBXForgeRemoteEvent",
    "type": "RemoteEvent",
    "parent_path": "ReplicatedStorage",
}


def create_remote_tool():
    """Build the create_remote tool (Phase 6D).

    Creates a RemoteEvent or RemoteFunction in the project via the plugin,
    placed at parent_path (game-rooted, defaults to ReplicatedStorage).
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("create_remote", params, timeout)
        if response is None:
            rbx.log("create_remote failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("create_remote OK: created {0} ({1}) at {2}".format(
                result.get("name"), result.get("type"), result.get("path", "?"),
            ))
            return True
        error = response.get("error") or {}
        rbx.log("create_remote FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "create_remote",
        "Create a RemoteEvent or RemoteFunction in ReplicatedStorage (or another "
        "parent container) for client-server communication.",
        CREATE_REMOTE_SCHEMA,
        run,
    )


# Luau execution schema (Phase 6E).
RUN_LUAU_SCHEMA = {
    "type": "object",
    "properties": {
        "code": {"type": "string", "min_length": 1},
        "description": {"type": "string"},
    },
    "required": ["code"],
}

RUN_LUAU_DEFAULT_PARAMS = {
    "code": "return #workspace:GetChildren()",
    "description": "Count workspace children",
}


def run_luau_tool():
    """Build the run_luau tool (Phase 6E).

    Executes a Luau snippet in Studio via the plugin within a sandboxed pcall,
    returning the evaluated output and execution time.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("run_luau", params, timeout)
        if response is None:
            rbx.log("run_luau failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("run_luau OK: output={0!r} ({1}ms)".format(
                result.get("output", ""), result.get("execution_time_ms", 0)
            ))
            return True
        error = response.get("error") or {}
        rbx.log("run_luau FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "run_luau",
        "Run an arbitrary Luau code snippet or expression inside Roblox Studio "
        "and get back the printed or returned output. Use this for queries, "
        "custom inspection, and computations.",
        RUN_LUAU_SCHEMA,
        run,
    )


# Scene checkpoint schemas (Phase 8E).
SAVE_CHECKPOINT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "min_length": 1,
            "max_length": 64,
            "pattern": r"^[A-Za-z0-9_]+$",
        },
        "target_path": {
            "type": "string",
            "min_length": 1,
        },
    },
    "required": ["name"],
}

SAVE_CHECKPOINT_DEFAULT_PARAMS = {
    "name": "initial_scene",
    "target_path": "Workspace",
}


def save_checkpoint_tool():
    """Build the save_checkpoint tool (Phase 8E).

    Saves a snapshot of scene hierarchy metadata under a specified path,
    recording instance count and timestamp for rollback or state tracking.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("save_checkpoint", params, timeout)
        if response is None:
            rbx.log("save_checkpoint failed: no response from the plugin")
            return False
        if response.get("ok"):
            res = response.get("result") or {}
            rbx.log("save_checkpoint OK: name={0!r} path={1!r} ({2} instances)".format(
                res.get("name"), res.get("target_path"), res.get("instance_count", 0)
            ))
            return True
        error = response.get("error") or {}
        rbx.log("save_checkpoint FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "save_checkpoint",
        "Save a named scene checkpoint of instances under a target path. "
        "Captures hierarchy state for verification and recovery.",
        SAVE_CHECKPOINT_SCHEMA,
        run,
    )


RESTORE_CHECKPOINT_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {
            "type": "string",
            "min_length": 1,
            "max_length": 64,
            "pattern": r"^[A-Za-z0-9_]+$",
        },
    },
    "required": ["name"],
}

RESTORE_CHECKPOINT_DEFAULT_PARAMS = {
    "name": "initial_scene",
}


def restore_checkpoint_tool():
    """Build the restore_checkpoint tool (Phase 8E).

    Restores instances or validates recovery from a named checkpoint.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("restore_checkpoint", params, timeout)
        if response is None:
            rbx.log("restore_checkpoint failed: no response from the plugin")
            return False
        if response.get("ok"):
            res = response.get("result") or {}
            rbx.log("restore_checkpoint OK: name={0!r} target_path={1!r} ({2} instances)".format(
                res.get("name"), res.get("target_path"), res.get("instance_count", 0)
            ))
            return True
        error = response.get("error") or {}
        rbx.log("restore_checkpoint FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "restore_checkpoint",
        "Restore scene state from a named checkpoint saved with save_checkpoint.",
        RESTORE_CHECKPOINT_SCHEMA,
        run,
    )


HISTORY_SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "limit": {
            "type": "integer",
            "minimum": 1,
            "maximum": 50,
        },
    },
}

HISTORY_SUMMARY_DEFAULT_PARAMS = {
    "limit": 10,
}


def history_summary_tool():
    """Build the history_summary tool (Phase 9C).

    Returns recent scene mutations recorded during the session.
    """

    def run(rbx, params, timeout):
        limit = (params or {}).get("limit", 10)
        history = getattr(rbx, "history", None)
        if history is None:
            rbx.log("history_summary: no session history active")
            return {
                "records": [],
                "count": 0,
                "can_undo": False,
                "can_redo": False,
            }
        records = history.get_history(limit=limit)
        rbx.log("history_summary OK: {0} records (can_undo={1}, can_redo={2})".format(
            len(records), history.can_undo(), history.can_redo()
        ))
        return {
            "records": records,
            "count": len(records),
            "can_undo": history.can_undo(),
            "can_redo": history.can_redo(),
        }

    return Tool(
        "history_summary",
        "Summarize recent scene modifications recorded in the session transaction log.",
        HISTORY_SUMMARY_SCHEMA,
        run,
    )


HISTORY_UNDO_SCHEMA = {
    "type": "object",
    "properties": {},
}

HISTORY_UNDO_DEFAULT_PARAMS = {}


def history_undo_tool():
    """Build the history_undo tool (Phase 9C).

    Reverses the last recorded scene mutation, coordinating with the Studio
    plugin or differential history log.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("history_undo", params or {}, timeout)
        if response is None:
            history = getattr(rbx, "history", None)
            if history and history.can_undo():
                entry = history.undo()
                rbx.log("history_undo OK (client): reversed {0!r} on {1!r}".format(
                    entry.action, entry.target_path
                ))
                return True
            rbx.log("history_undo failed: no response from the plugin and no client history to undo")
            return False
        if response.get("ok"):
            history = getattr(rbx, "history", None)
            if history and history.can_undo():
                history.undo()
            res = response.get("result") or {}
            rbx.log("history_undo OK: {0}".format(res.get("method", "plugin")))
            return True
        error = response.get("error") or {}
        rbx.log("history_undo FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "history_undo",
        "Undo the most recent scene mutation using Studio ChangeHistoryService or transaction log.",
        HISTORY_UNDO_SCHEMA,
        run,
    )


HISTORY_REDO_SCHEMA = {
    "type": "object",
    "properties": {},
}

HISTORY_REDO_DEFAULT_PARAMS = {}


def history_redo_tool():
    """Build the history_redo tool (Phase 9C).

    Re-applies the most recent undone scene mutation.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("history_redo", params or {}, timeout)
        if response is None:
            history = getattr(rbx, "history", None)
            if history and history.can_redo():
                entry = history.redo()
                rbx.log("history_redo OK (client): re-applied {0!r} on {1!r}".format(
                    entry.action, entry.target_path
                ))
                return True
            rbx.log("history_redo failed: no response from the plugin and no client history to redo")
            return False
        if response.get("ok"):
            history = getattr(rbx, "history", None)
            if history and history.can_redo():
                history.redo()
            res = response.get("result") or {}
            rbx.log("history_redo OK: {0}".format(res.get("method", "plugin")))
            return True
        error = response.get("error") or {}
        rbx.log("history_redo FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "history_redo",
        "Redo the most recent undone scene mutation using Studio ChangeHistoryService or transaction log.",
        HISTORY_REDO_SCHEMA,
        run,
    )


LINT_PROJECT_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {
            "type": "string",
            "min_length": 1,
            "max_length": 256,
        },
        "rules": {
            "type": "array",
            "items": {"type": "string"},
            "max_items": 20,
        },
    },
}

LINT_PROJECT_DEFAULT_PARAMS = {
    "target_path": "Workspace",
}


def lint_project_tool():
    """Build the lint_project tool (Phase 10A).

    Runs static analysis and rule checks on scene hierarchy and scripts.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("lint_project", params or {}, timeout)
        if response is None:
            try:
                from cli.project_linter import lint_project
            except ImportError:
                from project_linter import lint_project
            res = lint_project()
            rbx.log("lint_project OK (client): valid={0} ({1} issues)".format(
                res.get("valid"), res.get("issue_count")
            ))
            return res
        if response.get("ok"):
            res = response.get("result") or {}
            rbx.log("lint_project OK: valid={0} ({1} issues, {2} errors)".format(
                res.get("valid"), res.get("issue_count", 0), res.get("error_count", 0)
            ))
            return res
        error = response.get("error") or {}
        rbx.log("lint_project FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "lint_project",
        "Perform static analysis and linting on project hierarchy and scripts.",
        LINT_PROJECT_SCHEMA,
        run,
    )


PROFILE_SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {
            "type": "string",
            "min_length": 1,
            "max_length": 256,
        },
        "depth": {
            "type": "integer",
            "minimum": 1,
            "maximum": 10,
        },
        "budget": {
            "type": "object",
            "properties": {
                "max_instances": {"type": "integer", "minimum": 1},
                "max_parts": {"type": "integer", "minimum": 1},
                "max_triangles": {"type": "integer", "minimum": 1},
                "max_draw_calls": {"type": "integer", "minimum": 1},
                "max_unanchored_parts": {"type": "integer", "minimum": 0},
                "max_lights": {"type": "integer", "minimum": 0},
                "max_particle_emitters": {"type": "integer", "minimum": 0},
                "max_scripts": {"type": "integer", "minimum": 0},
            },
        },
    },
}

PROFILE_SCENE_DEFAULT_PARAMS = {
    "target_path": "Workspace",
    "depth": 5,
}


def profile_scene_tool():
    """Build the profile_scene tool (Phase 10B).

    Inspects scene hierarchy under target_path and evaluates performance metrics,
    draw call estimates, polygon budgets, physics simulation load, and optimization recommendations.
    """

    def run(rbx, params, timeout):
        try:
            import cli.scene_profiler as profiler
        except ImportError:
            import scene_profiler as profiler

        target_path = (params or {}).get("target_path", "Workspace")
        depth = (params or {}).get("depth", 5)
        budget = (params or {}).get("budget")

        response = rbx.send_request(
            "profile_scene",
            {"target_path": target_path, "depth": depth},
            timeout=timeout,
        )
        if response and response.get("ok"):
            result = response.get("result") or {}
            nodes = result.get("nodes") or result.get("hierarchy") or []
            report = profiler.profile_scene(nodes, budget=budget)
            report["target_path"] = target_path
            rbx.log(
                "profile_scene OK: {0} instances, {1} tris, {2} draw calls (healthy={3})".format(
                    report.get("total_instances", 0),
                    report.get("estimated_triangles", 0),
                    report.get("estimated_draw_calls", 0),
                    report.get("healthy", True),
                )
            )
            return report

        error = (response or {}).get("error") or {}
        rbx.log("profile_scene FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "profile_scene",
        "Perform comprehensive performance diagnostics, draw call estimation, and budget verification.",
        PROFILE_SCENE_SCHEMA,
        run,
    )


REPAIR_SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {
            "type": "string",
            "min_length": 1,
            "max_length": 256,
        },
        "rules": {
            "type": "array",
            "items": {"type": "string"},
            "max_items": 20,
        },
        "dry_run": {
            "type": "boolean",
        },
    },
}

REPAIR_SCENE_DEFAULT_PARAMS = {
    "target_path": "Workspace",
    "dry_run": False,
}


def repair_scene_tool():
    """Build the repair_scene tool (Phase 10C).

    Executes automated, reversible repairs on scene hierarchy defects:
    anchoring floating parts, resolving dangling PrimaryParts, sanitizing naming defects,
    pruning orphans, and optimizing secondary lighting shadows.
    """

    def run(rbx, params, timeout):
        try:
            import cli.scene_repair as repair
        except ImportError:
            import scene_repair as repair

        target_path = (params or {}).get("target_path", "Workspace")
        rules = (params or {}).get("rules")
        dry_run = bool((params or {}).get("dry_run", False))

        response = rbx.send_request(
            "repair_scene",
            {"target_path": target_path, "rules": rules, "dry_run": dry_run},
            timeout=timeout,
        )
        if response and response.get("ok"):
            result = response.get("result") or {}
            actions = result.get("actions") or []
            repaired_count = result.get("repaired_count", len(actions))
            if not dry_run and getattr(rbx, "history", None) is not None:
                for act in actions:
                    rbx.history.record(
                        action="repair_scene",
                        target_path=act.get("target_path", target_path),
                        previous_state={act.get("property", "state"): act.get("old_value")},
                        new_state={act.get("property", "state"): act.get("new_value")},
                    )
            rbx.log(
                "repair_scene OK: {0} repairs applied (dry_run={1})".format(
                    repaired_count, dry_run
                )
            )
            return {
                "ok": True,
                "target_path": target_path,
                "repaired_count": repaired_count,
                "actions": actions,
                "dry_run": dry_run,
            }

        error = (response or {}).get("error") or {}
        rbx.log("repair_scene FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "repair_scene",
        "Perform automated, reversible repairs on scene hierarchy, geometry, and naming defects.",
        REPAIR_SCENE_SCHEMA,
        run,
    )


EXPORT_PACKAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {"type": "string", "min_length": 1, "default": "Workspace"},
        "name": {"type": "string", "min_length": 1, "default": "Package"},
        "description": {"type": "string", "default": ""},
        "author": {"type": "string", "default": "RBXForge"},
        "output_file": {"type": "string"},
    },
}


def export_package_tool():
    """Build the export_package tool (Phase 11A).

    Serializes an instance subtree into a portable canonical JSON PackageManifest
    with SHA-256 integrity verification.
    """
    try:
        import cli.package_manifest as pkg
    except ImportError:
        import package_manifest as pkg

    def run(rbx, params, timeout):
        target_path = (params or {}).get("target_path", "Workspace")
        pkg_name = (params or {}).get("name", "Package")
        description = (params or {}).get("description", "")
        author = (params or {}).get("author", "RBXForge")
        output_file = (params or {}).get("output_file")

        response = rbx.send_request("export_package", {"target_path": target_path}, timeout=timeout)
        if response and response.get("ok"):
            result = response.get("result") or {}
            tree_nodes = result.get("tree") or result.get("instances") or []
            manifest = pkg.serialize_tree(
                tree_nodes,
                name=pkg_name,
                description=description,
                author=author,
            )
            manifest_dict = manifest.to_dict()
            if output_file:
                try:
                    with open(output_file, "w", encoding="utf-8") as f:
                        json.dump(manifest_dict, f, indent=2)
                except Exception as exc:
                    rbx.log("export_package warning: failed to write output_file: {0}".format(exc))

            rbx.log(
                "export_package OK: {0} roots, hash {1}".format(
                    len(manifest.root_instances), str(manifest.integrity_hash)[:8]
                )
            )
            return {
                "ok": True,
                "target_path": target_path,
                "name": pkg_name,
                "integrity_hash": manifest.integrity_hash,
                "roots_count": len(manifest.root_instances),
                "manifest": manifest_dict,
            }

        error = (response or {}).get("error") or {}
        rbx.log("export_package FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "export_package",
        "Export an instance subtree into a portable JSON PackageManifest with SHA-256 verification.",
        EXPORT_PACKAGE_SCHEMA,
        run,
    )


IMPORT_PACKAGE_SCHEMA = {
    "type": "object",
    "properties": {
        "manifest": {"type": "object"},
        "package_file": {"type": "string"},
        "target_container_path": {"type": "string", "min_length": 1, "default": "Workspace"},
        "conflict_strategy": {
            "type": "string",
            "enum": ["rename", "overwrite", "skip"],
            "default": "rename",
        },
    },
}


def import_package_tool():
    """Build the import_package tool (Phase 11A).

    Deserializes and validates a PackageManifest, calculates collision resolutions,
    and deploys instance hierarchies into Studio.
    """
    try:
        import cli.package_manifest as pkg
    except ImportError:
        import package_manifest as pkg

    def run(rbx, params, timeout):
        manifest_data = (params or {}).get("manifest")
        package_file = (params or {}).get("package_file")
        target_container_path = (params or {}).get("target_container_path", "Workspace")
        conflict_strategy = (params or {}).get("conflict_strategy", "rename")

        if not manifest_data and package_file:
            try:
                with open(package_file, "r", encoding="utf-8") as f:
                    manifest_data = json.load(f)
            except Exception as exc:
                rbx.log("import_package failed to read package_file: {0}".format(exc))
                return False

        if not manifest_data:
            rbx.log("import_package failed: neither manifest nor valid package_file provided")
            return False

        # Validate
        val = pkg.validate_manifest(manifest_data)
        if not val.get("valid"):
            rbx.log("import_package validation failed: {0}".format("; ".join(val.get("errors", []))))
            return False

        manifest = pkg.PackageManifest.from_dict(manifest_data)
        plan = pkg.resolve_import_plan(
            manifest,
            target_container_path=target_container_path,
            conflict_strategy=conflict_strategy,
        )

        response = rbx.send_request("import_package", {
            "target_container_path": target_container_path,
            "conflict_strategy": conflict_strategy,
            "plan": plan,
        }, timeout=timeout)

        if response and response.get("ok"):
            result = response.get("result") or {}
            deployed_count = result.get("deployed_count", plan.get("created_count", 0))
            if getattr(rbx, "history", None) is not None:
                for act in plan.get("actions", []):
                    if act.get("action") != "skip":
                        rbx.history.record(
                            action="import_package",
                            target_path=act.get("target_path", target_container_path),
                            new_state=act.get("instance"),
                            description="Imported package instance {0}".format(act.get("target_name")),
                        )
            rbx.log(
                "import_package OK: {0} instances deployed into {1} (strategy={2})".format(
                    deployed_count, target_container_path, conflict_strategy
                )
            )
            return {
                "ok": True,
                "target_container_path": target_container_path,
                "deployed_count": deployed_count,
                "plan": plan,
            }

        error = (response or {}).get("error") or {}
        rbx.log("import_package FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "import_package",
        "Import and instantiate a PackageManifest into Studio with schema and conflict resolution.",
        IMPORT_PACKAGE_SCHEMA,
        run,
    )


SYNC_SESSION_SCHEMA = {
    "type": "object",
    "properties": {
        "client_id": {"type": "string", "min_length": 1, "default": "agent-1"},
        "target_path": {"type": "string", "min_length": 1, "default": "Workspace"},
        "lock_action": {"type": "string", "enum": ["acquire", "release", "none"], "default": "none"},
        "conflict_strategy": {
            "type": "string",
            "enum": ["last_write_wins", "local_wins", "remote_wins"],
            "default": "last_write_wins",
        },
        "remote_deltas": {"type": "array"},
    },
}


def sync_session_tool():
    """Build the sync_session tool (Phase 11B).

    Synchronizes scene state, enforces operational locks, and resolves
    concurrent mutations across clients and autonomous agents.
    """
    try:
        import cli.sync_session as sync_mod
    except ImportError:
        import sync_session as sync_mod

    def run(rbx, params, timeout):
        client_id = (params or {}).get("client_id", "agent-1")
        target_path = (params or {}).get("target_path", "Workspace")
        lock_action = (params or {}).get("lock_action", "none")
        conflict_strategy = (params or {}).get("conflict_strategy", "last_write_wins")
        remote_deltas = (params or {}).get("remote_deltas") or []

        sess = getattr(rbx, "_sync_session", None)
        if sess is None:
            sess = sync_mod.SyncSession(client_id=client_id)
            setattr(rbx, "_sync_session", sess)

        if lock_action == "acquire":
            if not sess.lock_manager.acquire(target_path, owner_id=client_id):
                rbx.log("sync_session lock rejection: target {0!r} is held by another peer".format(target_path))
                return {
                    "ok": False,
                    "error": {"code": "lock_failed", "message": "Target path is locked by another peer."},
                }
        elif lock_action == "release":
            sess.lock_manager.release(target_path, owner_id=client_id)

        response = rbx.send_request("sync_session", {
            "target_path": target_path,
            "client_id": client_id,
            "lock_action": lock_action,
            "remote_deltas": remote_deltas,
        }, timeout=timeout)

        if response and response.get("ok"):
            result = response.get("result") or {}
            snapshot = result.get("snapshot") or result.get("tree") or []
            sync_result = sess.sync(
                snapshot,
                remote_deltas_raw=remote_deltas,
                conflict_strategy=conflict_strategy,
            )
            rbx.log(
                "sync_session OK: {0} local deltas, {1} collisions (seq={2})".format(
                    sync_result["local_deltas_count"],
                    sync_result["collisions_count"],
                    sync_result["seq"],
                )
            )
            return {
                "ok": True,
                "target_path": target_path,
                "client_id": client_id,
                "seq": sync_result["seq"],
                "local_deltas_count": sync_result["local_deltas_count"],
                "collisions_count": sync_result["collisions_count"],
                "clock": sync_result["clock"],
                "locks": sess.lock_manager.list_locks(),
            }

        error = (response or {}).get("error") or {}
        rbx.log("sync_session FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "sync_session",
        "Synchronize scene state, enforce operational locks, and detect concurrent mutations.",
        SYNC_SESSION_SCHEMA,
        run,
    )


BUNDLE_ASSETS_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {"type": "string", "min_length": 1, "default": "Workspace"},
        "name": {"type": "string", "min_length": 1, "default": "AssetBundle"},
        "version": {"type": "string", "default": "1.0.0"},
        "output_file": {"type": "string"},
        "deduplicate": {"type": "boolean", "default": True},
    },
}


def bundle_assets_tool():
    """Build the bundle_assets tool (Phase 12A).

    Packages multi-model scene hierarchies into deduplicated, dependency-ordered
    asset bundles with content hashing and integrity validation.
    """
    try:
        import cli.bundle_pipeline as bp
    except ImportError:
        try:
            import bundle_pipeline as bp
        except ImportError:
            import sys, os
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import bundle_pipeline as bp

    def run(rbx, params, timeout):
        target_path = (params or {}).get("target_path", "Workspace")
        name = (params or {}).get("name", "AssetBundle")
        version = (params or {}).get("version", "1.0.0")
        output_file = (params or {}).get("output_file")
        deduplicate = (params or {}).get("deduplicate", True)

        response = rbx.send_request("export_package", {"target_path": target_path}, timeout=timeout)
        if response and response.get("ok"):
            result = response.get("result") or {}
            tree = result.get("tree") or []
            bundle = bp.AssetBundle(bp.BundleMetadata(name=name, version=version))
            for idx, root in enumerate(tree):
                bundle.add_item(
                    name=root.get("name", f"Item_{idx}"),
                    class_name=root.get("className", "Model"),
                    properties=root.get("properties", {}),
                    item_id=f"item_{idx + 1}",
                )
            dedup_count = bundle.deduplicate_items() if deduplicate else 0
            order, severed = bundle.resolve_safe_deployment_order()
            integrity_hash = bundle.compute_bundle_hash()
            if output_file:
                try:
                    bundle.export_file(output_file)
                except Exception as ex:
                    rbx.log(f"bundle_assets export error: {ex}")
            rbx.log(
                f"bundle_assets OK: {len(bundle.items)} items ({dedup_count} deduplicated), hash={integrity_hash[:8]}"
            )
            return {
                "ok": True,
                "name": name,
                "version": version,
                "target_path": target_path,
                "item_count": len(bundle.items),
                "deduplicated_count": dedup_count,
                "deployment_order": order,
                "integrity_hash": integrity_hash,
                "output_file": output_file,
            }

        error = (response or {}).get("error") or {}
        rbx.log("bundle_assets FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "bundle_assets",
        "Package scene hierarchies into deduplicated, dependency-ordered asset bundles.",
        BUNDLE_ASSETS_SCHEMA,
        run,
    )


ORCHESTRATE_SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "target_path": {"type": "string", "min_length": 1, "default": "Workspace"},
        "goal": {"type": "string", "min_length": 1, "default": "build landmark scene"},
        "package_output": {"type": "string"},
    },
}


def orchestrate_scene_tool():
    """Build the orchestrate_scene tool (Phase 12B).

    Executes full autonomous scene orchestration pipeline: inspect -> plan ->
    lint -> repair -> profile -> package with automatic rollback coordination.
    """
    try:
        import cli.orchestration as orch
    except ImportError:
        try:
            import orchestration as orch
        except ImportError:
            import sys, os
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import orchestration as orch

    def run(rbx, params, timeout):
        target_path = (params or {}).get("target_path", "Workspace")
        goal = (params or {}).get("goal", "build landmark scene")
        package_output = (params or {}).get("package_output")

        pipeline = orch.create_standard_scene_lifecycle_pipeline(
            target_path=target_path,
            build_goal=goal,
            package_output=package_output,
        )
        runner = orch.OrchestrationRunner(rbx)
        summary = runner.run_pipeline(pipeline)

        if summary.get("ok"):
            rbx.log(
                f"orchestrate_scene OK: {summary['completed_count']}/{summary['total_steps']} steps completed ({summary['duration']:.2f}s)"
            )
            return summary
        else:
            rbx.log(
                f"orchestrate_scene FAILED: {summary['failed_count']} failed, {summary['skipped_count']} skipped"
            )
            return summary

    return Tool(
        "orchestrate_scene",
        "Autonomous multi-stage scene orchestration across inspect, plan, lint, repair, profile, and packaging.",
        ORCHESTRATE_SCENE_SCHEMA,
        run,
    )





# Single source of truth for the modify_instance team_color enum (Phase 6B).
# These are valid Roblox BrickColor names, kept aligned with the 7 create_part
# colors so a model can reason about the palette in one place. The CLI validates
# this list first and the plugin validates it again.
MODIFY_TEAM_COLORS = [
    "Really red",
    "Bright blue",
    "Bright green",
    "Bright yellow",
    "White",
    "Black",
    "Medium stone grey",
]

# The modify_instance property allowlist (Phase 6B). BasePart properties apply
# to any BasePart (including SpawnLocation, which is a BasePart); SpawnLocation
# properties apply only to SpawnLocation instances. ``color`` reuses the
# create_part palette and ``material`` reuses the create_part material list. The
# nested ``properties`` object sets ``additionalProperties: False`` so any
# property name outside this allowlist is rejected by the CLI before send (the
# plugin independently re-validates the same allowlist).
MODIFY_INSTANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "min_length": 1},
        "properties": {
            "type": "object",
            "additionalProperties": False,
            "min_properties": 1,
            "properties": {
                "position": {"type": "vec3"},
                "size": {"type": "vec3"},
                "anchored": {"type": "boolean"},
                "can_collide": {"type": "boolean"},
                "transparency": {"type": "number", "minimum": 0, "maximum": 1},
                "color": {"type": "string", "enum": CREATE_PART_COLORS},
                "material": {"type": "string", "enum": CREATE_PART_MATERIALS},
                "enabled": {"type": "boolean"},
                "duration": {"type": "number", "minimum": 0},
                "neutral": {"type": "boolean"},
                "team_color": {"type": "string", "enum": MODIFY_TEAM_COLORS},
            },
        },
    },
    "required": ["path", "properties"],
}

# Fixed test parameters for --modify-instance-once and the REPL command. The
# default targets a SpawnLocation (every new place has one) and turns it into a
# neutral team-free spawn point.
MODIFY_INSTANCE_DEFAULT_PARAMS = {
    "path": "Workspace.SpawnLocation",
    "properties": {
        "neutral": True,
        "enabled": True,
    },
}


def modify_instance_tool():
    """Build the modify_instance tool (Phase 6B).

    Modifies an allowlisted set of properties on one existing instance in the
    project via the plugin, addressed by its full Workspace-rooted path. The CLI
    validates the path, the property names (unknown ones are rejected), and each
    value's type/range/enum before anything is sent; the plugin re-validates
    independently and applies the requested properties atomically.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("modify_instance", params, timeout)
        if response is None:
            rbx.log("modify_instance failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            rbx.log("modify_instance OK: {0} ({1}) changed: {2}".format(
                result.get("path", "?"),
                result.get("className", "?"),
                json.dumps(result.get("changed") or {}, sort_keys=True),
            ))
            return True
        error = response.get("error") or {}
        rbx.log("modify_instance FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "modify_instance",
        "Modify an allowlisted set of properties on one existing instance in "
        "the project, addressed by its full Workspace-rooted path (e.g. "
        "'Workspace.SpawnLocation'). Supported properties depend on the target "
        "class: BasePart accepts position/size (vec3 objects with numeric "
        "x/y/z), anchored/can_collide (booleans), transparency (number 0..1), "
        "color (string from the create_part palette), and material (string from "
        "the create_part material list); SpawnLocation additionally accepts "
        "enabled/neutral (booleans), duration (number >= 0), and team_color "
        "(string BrickColor name). Unknown property names and values outside "
        "the allowlists are rejected.",
        MODIFY_INSTANCE_SCHEMA,
        run,
    )


# Hierarchy snapshot schema. `depth` is optional (the CLI applies the default
# below when omitted); when given it must be a whole number in [1, 50] so the
# plugin response stays bounded.
DEFAULT_HIERARCHY_DEPTH = 3
MAX_HIERARCHY_DEPTH = 50

INSPECT_HIERARCHY_SCHEMA = {
    "type": "object",
    "properties": {
        "depth": {"type": "number", "integer": True, "minimum": 1, "maximum": MAX_HIERARCHY_DEPTH},
    },
    "required": [],
}


def inspect_hierarchy_tool():
    """Build the inspect_hierarchy tool (Phase 4A).

    Requests a snapshot of the Workspace instance tree from the plugin and logs
    a one-line summary (instance count, depth, truncation). The plugin returns a
    bounded tree of ``{name, className, children}`` nodes; the CLI keeps the
    default depth small so responses cannot balloon.
    """

    def run(rbx, params, timeout):
        request_params = dict(params)
        request_params.setdefault("depth", DEFAULT_HIERARCHY_DEPTH)
        response = rbx.send_request("inspect_hierarchy", request_params, timeout)
        if response is None:
            rbx.log("inspect_hierarchy failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            summary = "inspect_hierarchy OK: {0} instance(s) at depth {1}".format(
                result.get("count", "?"), result.get("depth", "?")
            )
            if result.get("truncated"):
                summary += " (truncated - children omitted beyond the depth limit)"
            rbx.log(summary)
            return True
        error = response.get("error") or {}
        rbx.log("inspect_hierarchy FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "inspect_hierarchy",
        "Return a snapshot of the Workspace instance tree (each instance's Name and "
        "ClassName) up to a maximum depth.",
        INSPECT_HIERARCHY_SCHEMA,
        run,
    )


# Instance search (Phase 4B). `query` is required and must be a non-empty
# string; `max_results` is optional (the CLI applies the default below when
# omitted) and must be a whole number in [1, 100] so the plugin response stays
# bounded even when the live hierarchy has many matches.
DEFAULT_FIND_MAX_RESULTS = 20
MAX_FIND_RESULTS = 100

FIND_INSTANCES_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "min_length": 1},
        "max_results": {
            "type": "number", "integer": True, "minimum": 1, "maximum": MAX_FIND_RESULTS,
        },
    },
    "required": ["query"],
}


def find_instances_tool():
    """Build the find_instances tool (Phase 4B).

    Requests a case-insensitive name search over the live Workspace hierarchy
    from the plugin and logs a one-line summary (match count, truncation). The
    plugin returns a bounded list of ``{name, className, path}`` matches plus a
    total count; the CLI keeps the default max_results small so responses
    cannot balloon.
    """

    def run(rbx, params, timeout):
        request_params = dict(params)
        request_params.setdefault("max_results", DEFAULT_FIND_MAX_RESULTS)
        response = rbx.send_request("find_instances", request_params, timeout)
        if response is None:
            rbx.log("find_instances failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            summary = "find_instances OK: {0} match(es) for query {1!r}".format(
                result.get("total", "?"), result.get("query", "?")
            )
            if result.get("truncated"):
                summary += " (truncated - more matches exist beyond max_results)"
            rbx.log(summary)
            return True
        error = response.get("error") or {}
        rbx.log("find_instances FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "find_instances",
        "Search the live Workspace hierarchy for instances whose Name contains "
        "the query (case-insensitive) and return each match's Name, ClassName, "
        "and full Instance path.",
        FIND_INSTANCES_SCHEMA,
        run,
    )


# Instance inspection (Phase 4C). `path` is required and must be a non-empty
# string naming one instance inside Workspace, e.g. "Workspace.SpawnLocation"
# (dot or slash separators are accepted; the plugin enforces the full format
# and returns `not_found` when the path does not resolve).
INSPECT_INSTANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {"type": "string", "min_length": 1},
    },
    "required": ["path"],
}


def inspect_instance_tool():
    """Build the inspect_instance tool (Phase 4C).

    Requests one live instance, addressed by its full path, and logs its name,
    className, full path, parent path, and the small allowlisted set of safe
    properties the plugin serialized. The plugin decides which properties (if
    any) an instance exposes; the CLI just renders what came back.
    """

    def run(rbx, params, timeout):
        response = rbx.send_request("inspect_instance", params, timeout)
        if response is None:
            rbx.log("inspect_instance failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            summary = "inspect_instance OK: {0} ({1}): {2}".format(
                result.get("path", "?"),
                result.get("className", "?"),
                json.dumps(result.get("properties") or {}),
            )
            rbx.log(summary)
            return True
        error = response.get("error") or {}
        rbx.log("inspect_instance FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "inspect_instance",
        "Inspect one instance in the live Workspace by its full path "
        "(e.g. 'Workspace.SpawnLocation'); returns its Name, ClassName, "
        "parent path, and a small allowlisted set of safe properties.",
        INSPECT_INSTANCE_SCHEMA,
        run,
    )


# Phase 9A: bounded scene analysis. analyze_scene reads the Workspace hierarchy,
# identifies landmarks, models, groups of related objects, and (optionally)
# instances matching a query, then returns a compact, deterministic summary so
# the model can understand larger scenes without repeatedly calling low-level
# inspection tools.
DEFAULT_ANALYZE_SCENE_DEPTH = 3
MAX_ANALYZE_SCENE_DEPTH = 6
DEFAULT_ANALYZE_SCENE_MAX_NODES = 200
MAX_ANALYZE_SCENE_MAX_NODES = 500

# Classes/names that are useful landmarks for planning builds and edits.
LANDMARK_CLASSES = {"SpawnLocation"}
LANDMARK_NAMES = {"SpawnLocation", "Baseplate", "Camera"}


ANALYZE_SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "min_length": 1,
            "max_length": 200,
        },
        "depth": {
            "type": "number",
            "integer": True,
            "minimum": 1,
            "maximum": MAX_ANALYZE_SCENE_DEPTH,
        },
        "max_nodes": {
            "type": "number",
            "integer": True,
            "minimum": 1,
            "maximum": MAX_ANALYZE_SCENE_MAX_NODES,
        },
    },
    "required": [],
}


def _scene_name_prefix(name):
    """Return a shared prefix for grouping related instance names.

    Splits on underscore, space, or dash and returns the first segment when
    there are at least two segments. Returns None when no useful prefix exists.
    """
    if not name or not isinstance(name, str):
        return None
    parts = re.split(r"[_\s\-]+", name)
    if len(parts) >= 2 and parts[0]:
        return parts[0]
    return None


def _collect_scene_nodes(node, parent_path, out, max_nodes):
    """Recursively collect lightweight scene nodes up to ``max_nodes``."""
    if len(out) >= max_nodes:
        return
    name = node.get("name") or "?"
    path = parent_path + "/" + name if parent_path else name
    out.append({
        "name": name,
        "class": node.get("className") or "Unknown",
        "path": path,
        "parent_path": parent_path,
        "child_count": len(node.get("children") or []),
    })
    for child in node.get("children") or []:
        _collect_scene_nodes(child, path, out, max_nodes)


def _build_scene_summary(nodes, max_nodes):
    """Build a deterministic, bounded summary from collected scene nodes."""
    total = len(nodes)
    truncated = total >= max_nodes
    landmarks = []
    models = []
    class_counts = {}
    prefix_groups = {}

    for node in nodes:
        cls = node["class"]
        class_counts[cls] = class_counts.get(cls, 0) + 1
        if cls in LANDMARK_CLASSES or node["name"] in LANDMARK_NAMES:
            landmarks.append({
                "name": node["name"],
                "class": cls,
                "path": node["path"],
            })
        if cls in ("Model", "Folder") and node["child_count"] > 0:
            models.append({
                "name": node["name"],
                "class": cls,
                "path": node["path"],
                "child_count": node["child_count"],
            })
        prefix = _scene_name_prefix(node["name"])
        if prefix:
            prefix_groups.setdefault(prefix, []).append(node)

    groups = []
    for prefix, members in sorted(
        prefix_groups.items(), key=lambda item: (-len(item[1]), item[0])
    ):
        if len(members) >= 2:
            groups.append({
                "name": prefix,
                "count": len(members),
                "example_path": members[0]["path"],
                "classes": sorted({m["class"] for m in members}),
            })

    return {
        "total_nodes": total,
        "truncated": truncated,
        "landmarks": landmarks[:10],
        "models": models[:20],
        "groups": groups[:20],
        "class_counts": class_counts,
        "relevant": [],
    }


def analyze_scene_summary(rbx, params, timeout):
    """Phase 9A: produce a bounded, deterministic scene summary.

    Reads ``inspect_hierarchy`` and optionally ``find_instances`` through the
    given connection ``rbx``. Returns ``{"ok": True, "result": summary}`` on
    success, or ``None`` when the hierarchy cannot be read.
    """
    depth = params.get("depth")
    if depth is None:
        depth = DEFAULT_ANALYZE_SCENE_DEPTH
    max_nodes = params.get("max_nodes")
    if max_nodes is None:
        max_nodes = DEFAULT_ANALYZE_SCENE_MAX_NODES
    query = params.get("query")

    response = rbx.send_request(
        "inspect_hierarchy", {"depth": depth}, timeout
    )
    if not response or not response.get("ok"):
        return None
    result = response.get("result") or {}
    tree = result.get("tree") or []
    nodes = []
    for root in tree:
        _collect_scene_nodes(root, "", nodes, max_nodes)

    summary = _build_scene_summary(nodes, max_nodes)

    if query:
        matches_response = rbx.send_request(
            "find_instances", {"query": query, "max_results": 10}, timeout
        )
        if matches_response and matches_response.get("ok"):
            matches = matches_response.get("result", {}).get("matches") or []
            summary["relevant"] = [
                {
                    "name": m.get("name"),
                    "class": m.get("className"),
                    "path": m.get("path"),
                }
                for m in matches[:10]
            ]

    return {"ok": True, "result": summary}


def analyze_scene_tool():
    """Build the analyze_scene tool (Phase 9A).

    ``analyze_scene`` returns a compact, deterministic summary of the current
    Workspace: landmarks (SpawnLocation, Baseplate, ...), major models/folders,
    groups of related instances by name prefix, class counts, and (optionally)
    instances matching a query. It is read-only and never changes the project.
    """

    def run(rbx, params, timeout):
        output = analyze_scene_summary(rbx, params, timeout)
        if output is None:
            rbx.log("analyze_scene failed: could not read hierarchy")
            return False
        summary = output["result"]
        rbx.log(
            "analyze_scene OK: {0} node(s), {1} landmark(s), {2} model(s), "
            "{3} group(s)".format(
                summary["total_nodes"],
                len(summary["landmarks"]),
                len(summary["models"]),
                len(summary["groups"]),
            )
        )
        return output

    return Tool(
        "analyze_scene",
        "Analyze the current Workspace and return a compact, bounded summary. "
        "Use this at the start of a complex build or edit request so you can "
        "understand the existing scene before acting. It identifies landmarks "
        "(SpawnLocation, Baseplate, etc.), major Models/Folders, groups of "
        "related objects by name prefix, class counts, and (optionally) objects "
        "matching a 'query'. The output is bounded and deterministic: it respects "
        "'depth' (1..6, default 3) and 'max_nodes' (1..500, default 200). This "
        "tool is read-only and never changes the project.",
        ANALYZE_SCENE_SCHEMA,
        run,
    )


# Phase 9B: natural-language build intent decomposition. ``decompose_intent``
# takes a user request and an optional scene summary and returns a structured,
# bounded plan containing only actions the current toolset can perform.
DECOMPOSE_INTENT_SCHEMA = {
    "type": "object",
    "properties": {
        "request": {
            "type": "string",
            "min_length": 1,
            "max_length": 500,
        },
        "scene_summary": {
            "type": "object",
        },
    },
    "required": ["request"],
}


def decompose_intent_tool():
    """Build the decompose_intent tool (Phase 9B).

    ``decompose_intent`` translates a natural-language build/edit request into
    a structured, bounded execution plan. It identifies the goal, relevant
    existing objects, required changes, dependencies between actions, spatial
    constraints, verification criteria, and unsupported capabilities. The plan
    contains only actions that the current toolset can actually perform
    (create_part, modify_instance, insert_asset, etc.). It is read-only and
    never changes the project.
    """

    def run(rbx, params, timeout):
        request = params.get("request", "")
        scene_summary = params.get("scene_summary") or {}
        intent_mod = _import_intent()
        if intent_mod is None:
            rbx.log("decompose_intent failed: intent module unavailable")
            return False
        output = intent_mod.decompose_intent(request, scene_summary)
        result = output.get("result") or {}
        rbx.log(
            "decompose_intent OK: action={0}, steps={1}, unsupported={2}".format(
                result.get("action"),
                len(result.get("required_actions") or []),
                len(result.get("unsupported_capabilities") or []),
            )
        )
        return output

    return Tool(
        "decompose_intent",
        "Translate a natural-language build or edit request into a structured, "
        "bounded execution plan using only tools RBXForge already implements. "
        "Provide the request text and (optionally) a scene_summary from "
        "analyze_scene. The result contains: goal, action type, reference "
        "objects, required_actions (each with tool/arguments/reason/depends_on), "
        "dependencies, spatial_constraints, verification_criteria, and any "
        "unsupported_capabilities. Use this after analyze_scene and before "
        "build/plan_build or edit_build to turn a vague request into concrete "
        "steps. This tool is read-only and never changes the project.",
        DECOMPOSE_INTENT_SCHEMA,
        run,
    )


# Creator Store asset search (Phase 7A). `query` is required and must be a
# non-empty string; `asset_type` is an optional strict allowlist (the official
# searchCategoryType values); `max_results` is optional (the CLI applies the
# default below when omitted) and must be a whole number in [1, 20] so the API
# page stays bounded.
DEFAULT_ASSET_MAX_RESULTS = 5
MAX_ASSET_RESULTS = 20

# Phase 7B asset recommendation (cli/asset_ranking.py): the number of ranked
# recommendations returned per call stays bounded. ``limit`` on the tool is
# clamped to [1, MAX_ASSET_RECOMMENDATIONS]; when omitted it defaults to
# DEFAULT_ASSET_RECOMMENDATIONS. These agree with the constants in
# cli/asset_ranking.py (which owns the ranking logic).
DEFAULT_ASSET_RECOMMENDATIONS = 3
MAX_ASSET_RECOMMENDATIONS = 5


def recommend_assets_tool():
    """Build the recommend_assets tool (Phase 7B).

    Runs the Phase 7A read-only Creator Store search (cli/roblox_assets.py)
    for ``query`` and then ranks the returned metadata into a bounded,
    deterministic, explainable recommendation list (cli/asset_ranking.py).
    This is strictly READ-ONLY: ranking uses only the metadata already
    returned by the search, no additional API calls are made, and nothing is
    downloaded, inserted, or purchased. It runs locally like asset_search and
    deliberately does NOT go over the WebSocket/plugin protocol.

    Parameters mirror ``asset_search`` plus an optional ``creator`` bias and
    a ``limit`` on the number of recommendations returned. The result dict
    (truthy) is what the agent shows to the model as a bounded tool result;
    on failure the tool logs and returns False.
    """

    def run(rbx, params, timeout):
        ranking_mod = _import_ranking()
        if ranking_mod is None:
            rbx.log("recommend_assets FAILED: cli/asset_ranking.py could not be imported")
            return False
        assets_mod = _import_assets()
        if assets_mod is None:
            rbx.log("recommend_assets FAILED: cli/roblox_assets.py could not be imported")
            return False
        client = None
        resolver = getattr(rbx, "assets", None)
        if resolver is not None:
            try:
                client = resolver()
            except assets_mod.AssetConfigError as exc:
                rbx.log("recommend_assets FAILED: {0}".format(exc))
                return False
        if client is None:
            try:
                client = assets_mod.asset_client_from_env()
            except assets_mod.AssetConfigError as exc:
                rbx.log("recommend_assets FAILED: {0}".format(exc))
                return False
        query = params["query"]
        max_results = params.get("max_results") or DEFAULT_ASSET_MAX_RESULTS
        search_kwargs = {
            "query": query,
            "asset_type": params.get("asset_type"),
            "max_results": max_results,
            "verified_only": params.get("verified_only", False),
            "min_rating": params.get("min_rating"),
            # Bound each HTTP request with the tool's own request timeout so
            # --request-timeout / execute_tool(timeout=...) really bounds the
            # call instead of silently falling back to the env-configured
            # client timeout (which defaults to 30s).
            "timeout": timeout,
        }
        try:
            result = client.search(**search_kwargs)
        except assets_mod.AssetConfigError as exc:
            rbx.log("recommend_assets FAILED: asset_search: {0}".format(exc))
            return False
        except assets_mod.AssetError as exc:
            rbx.log("recommend_assets FAILED: asset_search: {0}".format(exc))
            return False
        # Phase 7C: remember the search-result ids so insert_asset can accept
        # exactly an asset the model discovered (never an invented id).
        _remember_results(rbx, result.get("results") or [])
        try:
            ranked = ranking_mod.rank_assets(
                result.get("results") or [],
                query,
                asset_type=params.get("asset_type"),
                creator=params.get("creator"),
                limit=params.get("limit", DEFAULT_ASSET_RECOMMENDATIONS),
                verified_only=params.get("verified_only", False),
                min_rating=params.get("min_rating"),
            )
        except ranking_mod.RankingError as exc:
            rbx.log("recommend_assets FAILED: {0}".format(exc))
            return False
        top = ", ".join(
            "#{0} {1} (score {2})".format(
                rec["rank"],
                rec["asset"].get("name") or rec["asset"].get("asset_id") or "?",
                rec["score"],
            )
            for rec in ranked["recommendations"]
        )
        summary = "recommend_assets OK: ranked {0} of {1} result(s) for query {2!r} - {3}".format(
            ranked["count"], ranked["evaluated"], ranked["query"], top or "no matches"
        )
        rbx.log(summary)
        return ranked

    module = _import_assets()
    if module is None:
        # The tool must still construct even when cli/roblox_assets.py cannot
        # be imported so the registry (and CLI startup) is not taken down.
        # ``run`` reports the failure gracefully; the ranking layer is even
        # more optional, so its import failure is deferred to ``run`` too.
        asset_types = [
            "Audio", "Model", "Decal", "Plugin", "MeshPart", "Video", "FontFamily",
        ]
    else:
        asset_types = list(module.ASSET_TYPES)
    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "min_length": 1},
            "asset_type": {"type": "string", "enum": asset_types},
            "creator": {"type": "string", "min_length": 1},
            "verified_only": {"type": "boolean"},
            "min_rating": {"type": "number", "minimum": 0.0, "maximum": 5.0},
            "max_results": {
                "type": "number", "integer": True,
                "minimum": 1, "maximum": MAX_ASSET_RESULTS,
            },
            "limit": {
                "type": "number", "integer": True,
                "minimum": 1, "maximum": MAX_ASSET_RECOMMENDATIONS,
            },
        },
        "required": ["query"],
    }
    return Tool(
        "recommend_assets",
        "Search the public Roblox Creator Store for assets matching a query "
        "(e.g. a player wants a 'shop model' or 'spooky audio') and return a "
        "bounded list of the best-ranked recommendations, each with a score "
        "and a human-readable reason (title/description term matches, asset "
        "type, creator, rating/usage metadata) so the caller can state why "
        "each asset was chosen. Always pairs with asset_search; ranking is "
        "deterministic and read-only - nothing is downloaded, inserted, or "
        "purchased. Accepts an optional 'creator' to bias toward a specific "
        "creator and an optional 'limit' (1..{0}) for the number of "
        "recommendations. Requires an Open Cloud API key set in "
        "RBXFORGE_OPEN_CLOUD_API_KEY.".format(MAX_ASSET_RECOMMENDATIONS),
        schema,
        run,
    )


# Phase 7C asset insertion into the Studio project. `insert_asset` only accepts
# an asset id that a prior asset_search / recommend_assets call returned in this
# session (RBXForge.remember_assets records them), so the AI can never invent an
# id. ``INSERTABLE_ASSET_TYPES`` is the CLI-side allowlist of Creator Store
# categories the plugin knows how to load and place into the project (Plugin and
# Video assets cannot be inserted into the Workspace this way).
INSERTABLE_ASSET_TYPES = frozenset({"Model", "MeshPart", "Decal", "Audio"})

#: Hard bound on how many asset ids are retained from search results so the
#: known-assets registry can never grow without bound.
MAX_KNOWN_ASSETS = 200

#: Phase 7D: how old a search-derived known-asset record may be before it is
#: treated as stale. ``insert_asset`` rejects ids that have not appeared in a
#: search for longer than this window (each asset_search / recommend_assets
#: call refreshes the record), so the model can never reuse a discovery from an
#: old session. Manual records (--insert-asset-once) are exempt because a human
#: typed the id explicitly.
MAX_ASSET_FRESHNESS_SECONDS = 600.0

#: Phase 8D: maximum number of objects kept in the recent build context.
#: Keeps follow-up edit prompts small and deterministic.
MAX_RECENT_BUILD_CONTEXT = 50

#: Phase 8C: how many placement slots one plan may store. A plan emits at most
#: ``scene_planner.MAX_PLAN_ITEMS`` (10) entries, so this is a hard ceiling, not
#: a tuning knob - it exists so a malformed plan can never grow the table.
MAX_SCENE_PLAN_SLOTS = 20

#: Phase 8C: tolerance when comparing a model-supplied position against the
#: planned one. A position that is merely *close* to the plan is rejected: if
#: the model meant something different, the plan is what should win, silently.
PLAN_POSITION_EPSILON = 1e-3

INSERT_ASSET_SCHEMA = {
    "type": "object",
    "properties": {
        # Digits-only string id, bounded in length so absurd ids are rejected
        # before anything is sent. The plugin re-validates and converts it.
        "asset_id": {
            "type": "string", "min_length": 1, "max_length": 16,
            "pattern": "^[0-9]+$",
        },
        # Optional game-rooted container path (e.g. "Workspace"). When omitted
        # the plugin places the asset directly under Workspace.
        "parent_path": {"type": "string", "min_length": 1},
        # Optional absolute placement. Mutually exclusive with reference_path:
        # give one or neither, never both.
        "position": {"type": "vec3"},
        # Optional full path of an existing instance to place the asset near
        # (e.g. "Workspace.SpawnLocation"); the plugin offsets from it.
        "reference_path": {"type": "string", "min_length": 1},
        # Phase 8C: optional slot name from a plan_scene call (e.g. "item_1").
        # The planned position is authoritative: it is resolved from the plan
        # the connection stored, never from the model's own numbers.
        "plan_slot": {
            "type": "string", "min_length": 1, "max_length": 16,
            "pattern": "^item_[0-9]{1,3}$",
        },
    },
    "required": ["asset_id"],
}

# Phase 8C: scene planning schema. The model supplies a goal; the tool reads
# the hierarchy and returns a bounded deterministic placement plan.  The plan
# entries carry a ``slot`` name that can later be used with ``insert_asset``
# to inject a Studio-data-derived position via the ``plan_slot`` argument.
PLAN_SCENE_SCHEMA = {
    "type": "object",
    "properties": {
        "goal": {
            "type": "string", "min_length": 1, "max_length": 500,
        },
    },
    "required": ["goal"],
}


def insert_asset_tool():
    """Build the insert_asset tool (Phase 7C).

    Inserts a Creator Store asset into the currently connected Studio project
    via the plugin (request/response over the WebSocket, like create_part).
    The step before insertion is a completed asset_search / recommend_assets
    call; this tool refuses any asset id that was not among those results, so
    the model can never fabricate an id. The CLI validates the id format,
    the known-ids requirement, the insertable asset type, the recorded
    metadata, and the position / reference_path exclusivity before anything
    is sent; a rejection raises InsertionPolicyError with a clear code and is
    never sent (insertion is single-attempt - failures are reported, not
    retried). The plugin independently re-validates, loads the asset
    (InsertService:LoadAsset), resolves the parent, ensures a
    sibling-unique name, and positions the asset (explicit position, near the
    referenced instance, or beside the project's SpawnLocation). Returns
    clear success/error information.
    """

    def run(rbx, params, timeout):
        asset_id = params["asset_id"]
        # Phase 7D bounded insertion policy: before anything is sent, the
        # requested id must be a *known* search/ranking result from the current
        # session (never invented), carry valid recorded metadata, be of an
        # insertable asset type, and not be stale. Rejections raise
        # InsertionPolicyError (a clear error code + message); callers decide
        # how to surface it. Connections that do not track known assets (older
        # test doubles) skip the policy, keeping every other tool unchanged.
        known = getattr(rbx, "known_asset", None)
        if known is not None:
            record = known(asset_id)
            if record is None:
                raise InsertionPolicyError(
                    "unknown_asset_id",
                    "asset_id {0!r} was not returned by a prior asset_search / "
                    "recommend_assets call - search first and use an id exactly "
                    "as it appears in the results".format(asset_id),
                )
            # Manual records (--insert-asset-once) are the human exception: the
            # id was typed explicitly, so the strict search-derived checks below
            # are skipped, but being a known id is still required.
            if record.get("source") != "manual":
                name = record.get("name")
                if not isinstance(name, str) or not name.strip():
                    raise InsertionPolicyError(
                        "missing_asset_metadata",
                        "asset_id {0!r} has missing/invalid recorded metadata "
                        "(name and asset_type are required) - re-run asset_search "
                        "to refresh the results".format(asset_id),
                    )
                asset_type = record.get("asset_type")
                if not isinstance(asset_type, str) or not asset_type.strip():
                    raise InsertionPolicyError(
                        "missing_asset_metadata",
                        "asset_id {0!r} has missing/invalid recorded metadata "
                        "(name and asset_type are required) - re-run asset_search "
                        "to refresh the results".format(asset_id),
                    )
                if asset_type not in INSERTABLE_ASSET_TYPES:
                    raise InsertionPolicyError(
                        "uninsertable_asset_type",
                        "asset_id {0!r} is type {1!r}, which cannot be inserted "
                        "into the project (supported: {2})".format(
                            asset_id, asset_type,
                            ", ".join(sorted(INSERTABLE_ASSET_TYPES)),
                        ),
                    )
                recorded_at = record.get("recorded_at")
                if isinstance(recorded_at, (int, float)):
                    clock = getattr(rbx, "_now_ts", None)
                    now = clock() if callable(clock) else time.time()
                    if now - recorded_at > MAX_ASSET_FRESHNESS_SECONDS:
                        raise InsertionPolicyError(
                            "stale_search_results",
                            "asset_id {0!r} came from stale search results "
                            "(recorded {1:.0f}s ago, older than the {2:g}s "
                            "freshness window) - run asset_search again before "
                            "inserting".format(
                                asset_id, now - recorded_at,
                                MAX_ASSET_FRESHNESS_SECONDS,
                            ),
                        )
        # Placement: give either an absolute position or a reference_path to place
        # near, never both. ``reference_path`` is resolved by the plugin, which
        # already owns that logic (and its PLACEMENT_OFFSET) - the CLI must not
        # pre-resolve it, or it would duplicate the placement rule and silently
        # discard the plugin's own convention.
        if params.get("position") is not None and params.get("reference_path") is not None:
            raise InsertionPolicyError(
                "conflicting_placement",
                "provide either 'position' or 'reference_path', not both",
            )

        # Phase 8C: a plan_slot makes the planned position authoritative. The
        # position comes from the plan this connection stored, never from the
        # caller's numbers, and plan_slot itself is stripped so the plugin only
        # ever sees a plain absolute position.
        plan_slot = params.pop("plan_slot", None)
        if plan_slot is not None:
            lookup = getattr(rbx, "scene_plan_slot", None)
            entry = lookup(plan_slot) if callable(lookup) else None
            if entry is None:
                known = getattr(rbx, "scene_plan_slots", None)
                available = known() if callable(known) else []
                raise InsertionPolicyError(
                    "unknown_plan_slot",
                    "plan_slot {0!r} is not in the current scene plan - call "
                    "plan_scene first and use one of its slots{1}".format(
                        plan_slot,
                        " ({0})".format(", ".join(available)) if available else "",
                    ),
                )
            planned = entry.get("position")
            if not isinstance(planned, dict):
                raise InsertionPolicyError(
                    "plan_unplaceable",
                    "scene plan slot {0!r} has no usable position".format(plan_slot),
                )
            supplied = params.get("position")
            if supplied is not None and not _position_matches(supplied, planned):
                raise InsertionPolicyError(
                    "plan_position_mismatch",
                    "plan_slot {0!r} planned position {1}; drop 'position' or pass "
                    "exactly that value".format(
                        plan_slot, json.dumps(planned, sort_keys=True),
                    ),
                )
            if params.get("reference_path") is not None:
                raise InsertionPolicyError(
                    "conflicting_placement",
                    "plan_slot {0!r} already fixes the position; it cannot be "
                    "combined with 'reference_path'".format(plan_slot),
                )
            params["position"] = dict(planned)

        response = rbx.send_request("insert_asset", params, timeout)
        if response is None:
            rbx.log("insert_asset failed: no response from the plugin")
            return False
        if response.get("ok"):
            result = response.get("result") or {}
            summary = "insert_asset OK: asset {0} inserted as {1} ({2}) at {3}".format(
                result.get("asset_id", "?"),
                result.get("name", "?"),
                result.get("class", "?"),
                result.get("path", "?"),
            )
            if result.get("positioned"):
                summary += " at {0}".format(json.dumps(result.get("position"), sort_keys=True))
            rbx.log(summary)
            return True
        error = response.get("error") or {}
        rbx.log("insert_asset FAILED: [{0}] {1}".format(
            error.get("code"), error.get("message")
        ))
        return False

    return Tool(
        "insert_asset",
        "Insert a Creator Store asset into the Studio project at a chosen or "
        "sensible location. The 'asset_id' MUST be the exact id of an asset "
        "already returned by asset_search or recommend_assets (ids are never "
        "invented); it is validated before anything is sent and the plugin "
        "loads it, gives it a unique name, parents it, and reports the "
        "resulting instance path. 'parent_path' (game-rooted, default "
        "Workspace) is the target container; supply exactly one of 'position' "
        "(absolute vec3) or 'reference_path' (a path like "
        "'Workspace.SpawnLocation' to place near) or neither (the plugin "
        "places the asset beside the project's SpawnLocation). Insertable "
        "asset types: Model, MeshPart, Decal, Audio. To realize a position a "
        "plan_scene call already worked out, pass its slot as 'plan_slot' "
        "(e.g. \"plan_slot\": \"item_1\") instead of a position: the planned "
        "position is then applied exactly, and a position that disagrees with "
        "the plan is rejected rather than silently overriding it. In the "
        "Agent path the insertion is automatically verified with "
        "inspect_instance at the reported path before success is reported "
        "(Phase 7D). Read-only search never inserts; this tool does.",
        INSERT_ASSET_SCHEMA,
        run,
    )


def _position_matches(supplied, planned):
    """True when two vec3 dicts agree within :data:`PLAN_POSITION_EPSILON`."""
    if not isinstance(supplied, dict) or not isinstance(planned, dict):
        return False
    return all(
        isinstance(supplied.get(axis), (int, float))
        and abs(supplied[axis] - planned.get(axis, 0)) <= PLAN_POSITION_EPSILON
        for axis in ("x", "y", "z")
    )


def plan_scene_summary(rbx, params, timeout):
    """Phase 8C: produce a bounded, deterministic placement plan.

    Reads ``inspect_hierarchy`` through the given connection ``rbx``, builds a
    scene object list, resolves references the ``goal`` mentions, and emits a
    plan of placements (each with a ``slot`` name usable later via
    ``insert_asset(plan_slot=...)``). Returns ``{"ok": True, "result": plan}``
    on success, or ``None`` when the hierarchy cannot be read.
    """

    response = rbx.send_request(
        "inspect_hierarchy", {"depth": 3}, timeout
    )
    if not response or not response.get("ok"):
        return None
    result = response.get("result") or {}
    tree = result.get("tree") or []

    planner_mod = _import_scene_planner()
    if planner_mod is None:
        return {"ok": False, "error": {"code": "planner_unavailable"}}

    def inspector(inspect_params):
        return rbx.send_request(
            "inspect_instance", inspect_params, timeout
        )

    plan = planner_mod.build_scene_plan(
        goal=params.get("goal", ""),
        tree=tree,
        inspector=inspector,
    )
    entries = plan["result"].get("entries") or []
    # Store the plan's slots on the connection so insert_asset(plan_slot=...)
    # can resolve them. Done here rather than in the tool wrapper because the
    # Agent calls this function directly (to keep the planner's internal
    # inspect_* round-trips out of the model-visible tool result).
    remember = getattr(rbx, "set_scene_plan", None)
    if callable(remember):
        remember(entries)
    return {"ok": True, "result": plan["result"]}


def plan_scene_tool():
    """Build the plan_scene tool (Phase 8C).

    ``plan_scene`` reads the current Workspace hierarchy, resolves the objects
    the ``goal`` names, and returns a bounded, deterministic placement plan.
    Every planned placement carries a ``slot`` (e.g. ``item_1``) that can be
    passed back to ``insert_asset`` via ``plan_slot`` so the item is placed at
    the exact planned position. The tool is read-only and never changes the
    project. It must be used before any ``insert_asset`` call that wants a
    planned position.
    """

    def run(rbx, params, timeout):
        output = plan_scene_summary(rbx, params, timeout)
        if output is None:
            rbx.log("plan_scene failed: could not read hierarchy")
            return False
        plan = output.get("result") or {}
        rbx.log(
            "plan_scene OK: {0} item(s), {1} issue(s), {2} inspected "
            "object(s)".format(
                len(plan.get("entries") or []),
                len(plan.get("issues") or []),
                (plan.get("bounded") or {}).get("inspections_used", 0),
            )
        )
        return output

    return Tool(
        "plan_scene",
        "Plan placements for a building goal. Call this BEFORE inserting so "
        "each new object gets a deterministic, scene-aware position. Read the "
        "current Workspace, resolve the objects mentioned in 'goal' (e.g. "
        "'spread 3 trees along the road'), and return a bounded plan of "
        "placements, each with a 'slot' name (item_1, item_2, ...) and an "
        "absolute 'position'. To place an item, use insert_asset and pass the "
        "exact 'slot' value as 'plan_slot' so the planned position is applied. "
        "This tool is read-only and never changes the project.",
        PLAN_SCENE_SCHEMA,
        run,
    )


# Phase 8A: scene-aware multi-object builds. The ``build`` tool is an
# orchestration/planning tool: the model calls it to declare that the current
# request is a multi-object build, describes what it intends to build, and
# optionally names a reference instance to place near. The tool itself does not
# change the project; it activates build mode in the Agent loop so multiple
# create_part / create_script / insert_asset / modify_instance calls can be
# executed and verified as one coherent build.
BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {
            "type": "string",
            "min_length": 1,
            "max_length": 500,
        },
        "reference_path": {
            "type": "string",
            "min_length": 1,
        },
    },
    "required": ["description"],
}


def build_tool():
    """Build the scene-aware build orchestration tool (Phase 8A).

    ``build`` does not touch the project. It lets the model declare a plan for
    a multi-object build (e.g. "a small shop near the SpawnLocation") so the
    Agent can enter build mode: action tools no longer end the loop after the
    first success, created instance paths are tracked, and a final verification
    pass confirms every declared object exists before the build is reported as
    complete.
    """

    def run(rbx, params, timeout):
        description = params["description"]
        reference = params.get("reference_path")
        if reference:
            rbx.log(
                "build PLAN: {0} (reference: {1})".format(description, reference)
            )
        else:
            rbx.log("build PLAN: {0}".format(description))
        return True

    return Tool(
        "build",
        "Declare a scene-aware multi-object build plan. Use this when the user "
        "asks for something that requires combining several primitives, scripts, "
        "and/or Creator Store assets into a coherent structure (e.g. 'build a "
        "small shop near the SpawnLocation' or 'make a garage next to the "
        "house'). Provide a clear 'description' of what you intend to build and "
        "an optional 'reference_path' to an existing instance to place near. "
        "After calling build, inspect the scene if needed, then execute the "
        "individual create_part / create_script / insert_asset / modify_instance "
        "steps. The loop will stay in build mode until you send a final report; "
        "the system then verifies every created path and reports failure if any "
        "step failed or any path is missing. Do not use this for single-object "
        "requests that fit one tool call.",
        BUILD_SCHEMA,
        run,
    )


# Phase 8B: intelligent build planning. ``plan_build`` lets the model submit a
# structured, bounded construction plan before executing it. The tool validates
# the plan (allowed tools, max steps, no duplicate consecutive steps) and the
# Agent loop tracks the plan so it can avoid redundant calls and produce a clear
# natural-language summary of what was built.
PLAN_MAX_STEPS = 5
PLAN_BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {
            "type": "string",
            "min_length": 1,
            "max_length": 500,
        },
        "reference_path": {
            "type": "string",
            "min_length": 1,
        },
        "steps": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {
                        "type": "string",
                        "min_length": 1,
                    },
                    "arguments": {"type": "object"},
                },
                "required": ["tool", "arguments"],
            },
            "minItems": 1,
            "maxItems": PLAN_MAX_STEPS,
        },
    },
    "required": ["description", "steps"],
}

# Tools that may appear inside a plan. Plans are not allowed to call
# asset_search/recommend_assets directly (those should run before build mode) or
# the orchestration tools themselves.
PLAN_ALLOWED_TOOLS = frozenset({
    "bundle_assets",
    "orchestrate_scene",
    "create_part",
    "create_script",
    "create_ui",
    "create_folder",
    "create_model",
    "create_remote",
    "insert_asset",
    "modify_instance",
    "modify_script",
    "run_luau",
    "save_checkpoint",
    "restore_checkpoint",
    "history_summary",
    "history_undo",
    "history_redo",
    "lint_project",
    "profile_scene",
    "repair_scene",
    "export_package",
    "import_package",
    "sync_session",
    "inspect_instance",
    "find_instances",
    "inspect_hierarchy",
    "plan_scene",
})


def plan_build_tool():
    """Build the intelligent build-planning tool (Phase 8B).

    ``plan_build`` validates a structured construction plan: it checks that the
    plan is bounded (at most ``PLAN_BUILD_SCHEMA['properties']['steps']['maxItems']``
    steps), only uses tools that actually change or read the project, and does
    not contain obviously redundant consecutive steps. The tool does not execute
    the plan; execution still goes through the normal tool loop, one step at a
    time, so every failure is surfaced exactly where it happens.
    """

    def run(rbx, params, timeout):
        steps = params.get("steps") or []
        if not steps:
            rbx.log("plan_build REJECTED: plan has no steps")
            return False
        if len(steps) > PLAN_BUILD_SCHEMA["properties"]["steps"]["maxItems"]:
            rbx.log(
                "plan_build REJECTED: plan has {0} steps, max is {1}".format(
                    len(steps),
                    PLAN_BUILD_SCHEMA["properties"]["steps"]["maxItems"],
                )
            )
            return False
        for index, step in enumerate(steps):
            tool_name = step.get("tool")
            if tool_name not in PLAN_ALLOWED_TOOLS:
                rbx.log(
                    "plan_build REJECTED: step {0} uses disallowed tool {1!r}".format(
                        index + 1, tool_name
                    )
                )
                return False
        # Reject obviously redundant consecutive steps (e.g. inspecting the same
        # path twice in a row).
        for index in range(1, len(steps)):
            prev = steps[index - 1]
            curr = steps[index]
            if (
                prev["tool"] == curr["tool"]
                and prev.get("arguments") == curr.get("arguments")
            ):
                rbx.log(
                    "plan_build REJECTED: steps {0} and {1} are identical".format(
                        index, index + 1
                    )
                )
                return False
        rbx.log(
            "plan_build OK: {0} step(s) for {1!r}".format(
                len(steps), params["description"]
            )
        )
        return True

    return Tool(
        "plan_build",
        "Submit a structured, bounded construction plan before executing it. "
        "Use this inside build mode (after `build`) to lay out the exact steps "
        "you intend to run: each step is a tool call with arguments. The plan "
        "is validated (max 5 steps, only project read/write tools, no duplicate "
        "consecutive steps) but not executed automatically; you must still call "
        "each tool yourself. After the plan is accepted, execute the steps in "
        "order, then send a final report describing what was built in plain "
        "language.",
        PLAN_BUILD_SCHEMA,
        run,
    )


# Phase 8D: edit_build signals that the user wants to modify an existing build
# rather than create a new one. Like build, it is pure orchestration: it raises
# the per-request budget and tells the Agent to track edits for final
# verification.
EDIT_BUILD_SCHEMA = {
    "type": "object",
    "properties": {
        "description": {
            "type": "string",
            "min_length": 1,
            "max_length": 500,
        },
        "reference_path": {
            "type": "string",
            "min_length": 1,
        },
    },
    "required": ["description"],
}


def edit_build_tool():
    """Build the iterative build-editing orchestration tool (Phase 8D).

    ``edit_build`` does not change the project. It activates edit mode so the
    Agent can inspect the recent build context, identify the relevant objects,
    and apply the smallest set of changes needed to satisfy a follow-up request.
    """

    def run(rbx, params, timeout):
        description = params["description"]
        reference = params.get("reference_path")
        if reference:
            rbx.log(
                "edit_build: {0} (reference: {1})".format(description, reference)
            )
        else:
            rbx.log("edit_build: {0}".format(description))
        return True

    return Tool(
        "edit_build",
        "Declare an iterative edit to an existing build. Use this when the user "
        "refers to a structure you already built (e.g. 'make the shop bigger', "
        "'move the counter to the left', 'change the roof to red', 'add two "
        "windows', or 'remove the sign you just created'). Provide a clear "
        "'description' of the change and an optional 'reference_path'. After "
        "calling edit_build, read the recent build context with "
        "recent_build_context, inspect the scene if needed, then use "
        "modify_instance to adjust existing objects, create_part/create_script/"
        "insert_asset to add new ones, or delete_instance to remove an object "
        "the user explicitly wants gone. Prefer modifying existing objects over "
        "creating duplicates. Action tools do not end the loop in edit mode. "
        "When you are done send a final report in plain language; the system "
        "verifies every changed path and reports failure if any step failed.",
        EDIT_BUILD_SCHEMA,
        run,
    )


# Phase 8D: recent_build_context returns the lightweight context of objects
# created in the most recent successful build. This lets the model refer to
# "the counter you just created" without relying only on fragile name searches.
RECENT_BUILD_CONTEXT_SCHEMA = {
    "type": "object",
    "properties": {},
}


def recent_build_context_tool():
    """Build the recent-build-context read-only tool (Phase 8D)."""

    def run(rbx, params, timeout):
        context = []
        getter = getattr(rbx, "recent_build_context", None)
        if getter is not None:
            try:
                context = getter()
            except Exception:
                context = []
        rbx.log(
            "recent_build_context: {0} object(s)".format(len(context))
        )
        return {"context": context}

    return Tool(
        "recent_build_context",
        "Read the lightweight context of objects created by the most recent "
        "successful build. Use this at the start of an edit_build request to "
        "identify the objects the user is referring to (e.g. 'the shop', "
        "'the counter', 'the sign you just created'). Each entry contains at "
        "least 'path', 'name', and 'class'; many also contain 'position', "
        "'size', 'color', and 'material'. If the context is empty, fall back "
        "to find_instances / inspect_instance to locate the object. This tool "
        "is read-only and never changes the project.",
        RECENT_BUILD_CONTEXT_SCHEMA,
        run,
    )


# Phase 8D: delete_instance removes an instance by path. It is intended for
# explicit removal requests during edit mode. The Agent layer restricts it to
# paths that are part of the recent build context or touched in the current
# edit, so it cannot be used to delete arbitrary project objects.
DELETE_INSTANCE_SCHEMA = {
    "type": "object",
    "properties": {
        "path": {
            "type": "string",
            "min_length": 1,
        },
    },
    "required": ["path"],
}


def delete_instance_tool():
    """Build the delete_instance tool (Phase 8D).

    ``delete_instance`` sends a ``delete_instance`` request to the plugin. The
    Agent layer enforces that the path is part of the recent build context or
    was touched in the current edit, preventing arbitrary project deletion.
    """

    def run(rbx, params, timeout):
        path = params["path"]
        response = rbx.send_request("delete_instance", params, timeout)
        if response is None:
            rbx.log("delete_instance failed: no response from the plugin")
            return False
        result = response.get("result") or {}
        if response.get("ok"):
            rbx.log(
                "delete_instance OK: removed {0} ({1}) at {2}".format(
                    result.get("name", "?"),
                    result.get("className", "?"),
                    result.get("path", path),
                )
            )
            return True
        error = response.get("error") or {}
        rbx.log(
            "delete_instance FAILED: [{0}] {1}".format(
                error.get("code"), error.get("message")
            )
        )
        return False

    return Tool(
        "delete_instance",
        "Delete an existing instance by full path. Use this ONLY when the user "
        "explicitly asks to remove an object (e.g. 'remove the sign you just "
        "created'). The path should come from recent_build_context or from an "
        "inspection of the current build. Do not use this to 'clean up' or "
        "delete objects the user did not ask to remove.",
        DELETE_INSTANCE_SCHEMA,
        run,
    )


def default_registry():
    """Build the registry with all built-in tools registered."""
    registry = ToolRegistry()
    registry.register(create_part_tool())
    registry.register(create_script_tool())
    registry.register(create_ui_tool())
    registry.register(create_folder_tool())
    registry.register(create_model_tool())
    registry.register(create_remote_tool())
    registry.register(run_luau_tool())
    registry.register(save_checkpoint_tool())
    registry.register(restore_checkpoint_tool())
    registry.register(history_summary_tool())
    registry.register(history_undo_tool())
    registry.register(history_redo_tool())
    registry.register(lint_project_tool())
    registry.register(profile_scene_tool())
    registry.register(repair_scene_tool())
    registry.register(export_package_tool())
    registry.register(import_package_tool())
    registry.register(sync_session_tool())
    registry.register(bundle_assets_tool())
    registry.register(orchestrate_scene_tool())
    registry.register(modify_instance_tool())
    registry.register(modify_script_tool())
    registry.register(inspect_hierarchy_tool())
    registry.register(find_instances_tool())
    registry.register(inspect_instance_tool())
    registry.register(asset_search_tool())
    registry.register(recommend_assets_tool())
    registry.register(insert_asset_tool())
    registry.register(build_tool())
    registry.register(plan_build_tool())
    registry.register(plan_scene_tool())
    registry.register(edit_build_tool())
    registry.register(recent_build_context_tool())
    registry.register(delete_instance_tool())
    registry.register(analyze_scene_tool())
    registry.register(decompose_intent_tool())
    return registry


def _remember_results(rbx, results):
    """Record search-result asset metadata on the connection (Phase 7C).

    ``insert_asset`` only accepts ids that a prior asset_search /
    recommend_assets call returned in the same session. The connection
    (RBXForge) stores a bounded ``{asset_id: record}`` table; test
    doubles without tracking simply skip this, which keeps every read-only
    tool's behavior unchanged.
    """
    remember = getattr(rbx, "remember_assets", None)
    if remember is not None:
        remember(results)


def asset_search_tool():
    """Build the asset_search tool (Phase 7A).

    Searches the public Roblox Creator Store via the official Open Cloud
    Creator Store API (cli/roblox_assets.py). This is a READ-ONLY local HTTP
    call from this process -- it deliberately does NOT go over the
    WebSocket/plugin protocol, and nothing is inserted, cloned, downloaded,
    or purchased. Configuration comes from the environment
    (RBXFORGE_OPEN_CLOUD_API_KEY; optional base URL / timeout), or from the
    connection's injected ``asset_client`` when one was provided. The returned
    structured result dict (truthy) is what the agent shows to the model as a
    bounded tool result; on failure the tool logs and returns False.
    """

    def run(rbx, params, timeout):
        assets_mod = _import_assets()
        if assets_mod is None:
            rbx.log("asset_search FAILED: cli/roblox_assets.py could not be imported")
            return False
        client = None
        resolver = getattr(rbx, "assets", None)
        if resolver is not None:
            try:
                client = resolver()
            except assets_mod.AssetConfigError as exc:
                rbx.log("asset_search FAILED: {0}".format(exc))
                return False
        if client is None:
            try:
                client = assets_mod.asset_client_from_env()
            except assets_mod.AssetConfigError as exc:
                rbx.log("asset_search FAILED: {0}".format(exc))
                return False
        max_results = params.get("max_results") or DEFAULT_ASSET_MAX_RESULTS
        search_kwargs = {
            "query": params["query"],
            "asset_type": params.get("asset_type"),
            "max_results": max_results,
            "verified_only": params.get("verified_only", False),
            "min_rating": params.get("min_rating"),
            # Bound each HTTP request with the tool's own request timeout so
            # --request-timeout / execute_tool(timeout=...) really bounds the
            # call instead of silently falling back to the env-configured
            # client timeout (which defaults to 30s).
            "timeout": timeout,
        }
        try:
            result = client.search(**search_kwargs)
        except assets_mod.AssetConfigError as exc:
            rbx.log("asset_search FAILED: {0}".format(exc))
            return False
        except assets_mod.AssetError as exc:
            rbx.log("asset_search FAILED: {0}".format(exc))
            return False
        # Phase 7C: remember the returned ids so insert_asset can later accept
        # exactly these (never an invented id) and validate before sending.
        _remember_results(rbx, result.get("results") or [])
        summary = "asset_search OK: {0} result(s) for query {1!r}".format(
            len(result.get("results") or []), result.get("query")
        )
        if result.get("asset_type"):
            summary += " (asset_type={0})".format(result["asset_type"])
        if result.get("truncated"):
            summary += " (truncated - more results exist beyond max_results)"
        rbx.log(summary)
        return result

    module = _import_assets()
    if module is None:
        # The tool must still construct even when cli/roblox_assets.py cannot
        # be imported so the registry (and CLI startup) is not taken down.
        # ``run`` reports the failure gracefully; only the schema enum needs a
        # static copy of the official searchCategoryType allowlist.
        asset_types = [
            "Audio", "Model", "Decal", "Plugin", "MeshPart", "Video", "FontFamily",
        ]
    else:
        asset_types = list(module.ASSET_TYPES)
    schema = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "min_length": 1},
            "asset_type": {"type": "string", "enum": asset_types},
            "verified_only": {"type": "boolean"},
            "min_rating": {"type": "number", "minimum": 0.0, "maximum": 5.0},
            "max_results": {
                "type": "number", "integer": True,
                "minimum": 1, "maximum": MAX_ASSET_RESULTS,
            },
        },
        "required": ["query"],
    }
    return Tool(
        "asset_search",
        "Search the public Roblox Creator Store for assets (models, decals, "
        "audio, plugins, meshes, videos, font families) matching a query and "
        "return a bounded list of matches with id, name, type, creator, "
        "description, and thumbnail URL. Read-only: nothing is inserted, "
        "cloned, downloaded, or purchased. Requires an Open Cloud API key set "
        "in RBXFORGE_OPEN_CLOUD_API_KEY.",
        schema,
        run,
    )


def _import_agent():
    """Lazily import cli/agent.py and return the module (or None).

    cli/ is not a package, so this mirrors agent.py's own sibling bootstrap:
    it works both when this file is run as a script (cli/ already on sys.path)
    and when it is loaded in-process by tests (cli/ not on sys.path). The import
    is lazy so plain CLI use never needs the agent/provider layers.
    """
    import importlib.util
    import os
    import sys

    try:
        import agent
        return agent
    except ImportError:
        here = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))
        if here not in sys.path:
            sys.path.insert(0, here)
        try:
            import agent  # reload after cli/ was added to sys.path
            return agent
        except ImportError:
            return None


def _import_scene_planner():
    """Lazily import cli/scene_planner.py and return the module (or None).

    Mirrors ``_import_intent``: works both when this file runs as a script and
    when it is loaded in-process by tests. The import is lazy so plain CLI use
    never loads the scene-planning layer unless a plan_scene call happens.
    """
    import os
    import sys

    try:
        import scene_planner
        return scene_planner
    except ImportError:
        here = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))
        if here not in sys.path:
            sys.path.insert(0, here)
        try:
            import scene_planner  # reload after cli/ was added to sys.path
            return scene_planner
        except ImportError:
            return None


def _import_intent():
    """Lazily import cli/intent.py and return the module (or None).

    Mirrors ``_import_agent``: works both when this file runs as a script and
    when it is loaded in-process by tests. The import is lazy so plain CLI use
    never loads the intent-decomposition layer unless a decompose_intent call
    happens.
    """
    import os
    import sys

    try:
        import intent
        return intent
    except ImportError:
        here = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))
        if here not in sys.path:
            sys.path.insert(0, here)
        try:
            import intent  # reload after cli/ was added to sys.path
            return intent
        except ImportError:
            return None


def _import_assets():
    """Lazily import cli/roblox_assets.py and return the module (or None).

    Mirrors ``_import_agent``: works both when this file runs as a script and
    when it is loaded in-process by tests. The import is lazy so plain CLI use
    never loads the asset-discovery layer unless an asset_search call happens.
    """
    import importlib.util
    import os
    import sys

    try:
        import roblox_assets
        return roblox_assets
    except ImportError:
        here = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))
        if here not in sys.path:
            sys.path.insert(0, here)
        try:
            import roblox_assets  # reload after cli/ was added to sys.path
            return roblox_assets
        except ImportError:
            return None


def _import_ranking():
    """Lazily import cli/asset_ranking.py and return the module (or None).

    Phase 7B: mirrors ``_import_assets``. ``cli/asset_ranking.py`` imports
    ``cli/roblox_assets.py`` itself, so a successful ranking import also makes
    the asset layer importable; if either is missing, ``run`` reports the
    failure gracefully and the registry (and CLI startup) stays intact.
    """
    import importlib.util
    import os
    import sys

    try:
        import asset_ranking
        return asset_ranking
    except ImportError:
        here = os.path.dirname(os.path.abspath(os.path.realpath(__file__)))
        if here not in sys.path:
            sys.path.insert(0, here)
        try:
            import asset_ranking  # reload after cli/ was added to sys.path
            return asset_ranking
        except ImportError:
            return None


def _asset_client_from_env():
    """Build a RobloxAssetClient from the environment, or None on import failure."""
    module = _import_assets()
    if module is None:
        return None
    return module.asset_client_from_env()


# --------------------------------------------------------------------------- #
# RBXForge protocol layer (see docs/PROTOCOL.md)
# --------------------------------------------------------------------------- #


class RBXForge:
    """Connection tracking, message dispatch, and the ping command."""

    def __init__(self, host=DEFAULT_HOST, port=DEFAULT_PORT, console=None, registry=None,
                 asset_client=None):
        self.host = host
        self.port = port
        self.console = console if console is not None else REPLConsole()
        self.registry = registry if registry is not None else default_registry()
        self._asset_client = asset_client
        self.history = SessionHistory() if SessionHistory is not None else None
        self.server = None
        self.connection = None
        self.connection_lock = threading.Lock()
        self.pong_events = {}
        self.pong_lock = threading.Lock()
        self.request_events = {}
        self.request_lock = threading.Lock()
        self._next_id = 0
        self._agent = None
        # Phase 7C: bounded table of asset ids returned by prior
        # asset_search / recommend_assets calls; insert_asset only accepts ids
        # recorded here, so the model can never invent one.
        self._known_assets = {}
        # Phase 7D: injectable clock used to stamp known-asset records with
        # their search time so insert_asset can reject stale results. Defaults
        # to wall time; tests override it for deterministic staleness checks.
        self._now_ts = time.time
        # Phase 8C: bounded table of placement slots produced by the most recent
        # plan_scene call; insert_asset(plan_slot=...) resolves a position only
        # from here, so the model can never invent a planned position.
        self._scene_plan = {}
        # Phase 8D: lightweight context of objects created by the most recent
        # successful build, so follow-up edits can reference them naturally.
        self._recent_build_context = []

    # -- logging ----------------------------------------------------------- #

    def log(self, message):
        self.console.log(message)

    def error(self, message):
        self.console.error(message)

    def assets(self):
        """Return the configured Roblox asset-search client (Phase 7A).

        Builds and caches one lazily from the environment
        (RBXFORGE_OPEN_CLOUD_API_KEY, see cli/roblox_assets.py) on first use,
        unless an ``asset_client`` was injected at construction. Raises the
        client's AssetConfigError when no API key is configured.
        """
        if self._asset_client is None:
            self._asset_client = _asset_client_from_env()
        return self._asset_client

    # -- Phase 7C: known-asset registry ------------------------------------ #

    def remember_assets(self, results):
        """Record asset ids from search results as known (bounded).

        Each non-dict / id-less entry is skipped; the first metadata snapshot
        for an id is kept unless the id was previously recorded as a manual
        (--insert-asset-once) exception, in which case the search metadata
        replaces it so a searched id is always treated as search-derived.
        Every time an id appears in search results its ``recorded_at`` stamp
        is refreshed, so the freshness policy measures time since the last
        search that returned the id. Kept hard-bounded: when the table would
        exceed :data:`MAX_KNOWN_ASSETS` entries the oldest records are
        dropped, so a long REPL/agent session can never grow the registry
        without bound (each record is small: name/asset_type/creator).
        """
        for entry in results or []:
            if not isinstance(entry, dict):
                continue
            asset_id = entry.get("asset_id")
            if asset_id is None:
                continue
            asset_id = str(asset_id).strip()
            if not asset_id:
                continue
            record = self._known_assets.get(asset_id)
            if record is None or record.get("source") == "manual":
                record = {
                    "name": entry.get("name"),
                    "asset_type": entry.get("asset_type"),
                    "creator": entry.get("creator"),
                    "source": "search",
                }
                self._known_assets[asset_id] = record
            record["recorded_at"] = self._now_ts()
            while len(self._known_assets) > MAX_KNOWN_ASSETS:
                self._known_assets.pop(next(iter(self._known_assets)))

    def remember_manual_asset(self, asset_id):
        """Record an asset id typed explicitly by a human (--insert-asset-once).

        The record carries ``source: "manual"`` and no search metadata, so the
        insert_asset policy accepts it without the search-derived checks
        (metadata / insertable type / staleness) - the human explicitly took
        responsibility for the id. It still must be a known id, and a later
        search that returns the same id upgrades it back to search-derived.
        """
        asset_id = str(asset_id).strip()
        if asset_id:
            self._known_assets[asset_id] = {
                "name": None,
                "asset_type": None,
                "creator": None,
                "source": "manual",
                "recorded_at": self._now_ts(),
            }

    def asset_known(self, asset_id):
        """True when ``asset_id`` was returned by a prior search/ranking call."""
        return str(asset_id) in self._known_assets

    def known_asset(self, asset_id):
        """The recorded metadata snapshot for ``asset_id``, or None."""
        return self._known_assets.get(str(asset_id))

    # -- Phase 8C: scene plan slots ----------------------------------------- #

    def set_scene_plan(self, entries):
        """Store the placement slots a plan produced (bounded, last plan wins).

        ``entries`` are the plan's placement entries, each carrying a ``slot``
        name and an absolute ``position``. ``insert_asset(plan_slot=...)``
        resolves a slot against this table, so a position can only ever come
        from a plan that actually ran against the live scene - never from the
        model. A new plan replaces the previous one: slots are meaningless once
        the scene they were computed from has changed.
        """
        self._scene_plan = {}
        for entry in entries or []:
            if not isinstance(entry, dict):
                continue
            slot = entry.get("slot")
            if not isinstance(slot, str) or not slot.strip():
                continue
            if len(self._scene_plan) >= MAX_SCENE_PLAN_SLOTS:
                break
            self._scene_plan[slot] = {
                "slot": slot,
                "position": entry.get("position"),
                "reference_name": entry.get("reference_name"),
                "note": entry.get("note"),
            }

    def scene_plan_slot(self, slot):
        """The stored plan entry for ``slot``, or None."""
        return self._scene_plan.get(str(slot))

    def scene_plan_slots(self):
        """Every currently-stored plan slot name, in plan order."""
        return list(self._scene_plan)

    # -- Phase 8D: recent build context ------------------------------------ #

    def set_recent_build_context(self, context):
        """Replace the lightweight context of recently-built objects.

        ``context`` is a list of dicts describing objects the Agent created in
        the most recent successful build (path, name, class, and any properties
        captured from the creation response). It is bounded to keep the prompt
        small and deterministic.
        """
        if not isinstance(context, list):
            context = []
        self._recent_build_context = context[:MAX_RECENT_BUILD_CONTEXT]

    def recent_build_context(self):
        """Return the current recent build context list."""
        return list(self._recent_build_context)

    # -- server callbacks -------------------------------------------------- #

    def on_open(self, client):
        self.log(
            "client connected from {0}:{1} (waiting for hello)".format(
                client.addr[0], client.addr[1]
            )
        )

    def on_message(self, client, text):
        if text is None:
            self.log("received a binary message (unsupported in this milestone); ignoring")
            return
        try:
            message = json.loads(text)
        except json.JSONDecodeError:
            self.log("received a non-JSON message; sending error")
            self._send_error(client, None, "malformed_message", "message is not valid JSON")
            return
        if not isinstance(message, dict):
            self._send_error(client, None, "malformed_message", "message must be a JSON object")
            return
        mtype = message.get("type")
        mid = message.get("id")
        if mtype == "hello":
            self._on_hello(client, message)
        elif mtype == "pong":
            self._on_pong(client, message)
        elif mtype == "response":
            self._on_response(client, message)
        elif mtype == "bye":
            self.log("plugin sent bye")
        elif mtype == "error":
            payload = message.get("payload") or {}
            self.log(
                "plugin reported error: [{0}] {1}".format(
                    payload.get("code"), payload.get("message")
                )
            )
        else:
            self._send_error(client, mid, "unknown_message_type",
                             "unknown message type: {0!r}".format(mtype))

    def _on_hello(self, client, message):
        payload = message.get("payload") or {}
        with self.connection_lock:
            if self.connection is not None and self.connection is not client:
                self.log("a plugin is already connected; dropping the previous connection")
                self.connection.close()
            self.connection = client
        client.name = payload.get("name") or "rbxforge-plugin"
        client.version = payload.get("version")
        client.protocol = payload.get("protocol")
        self.log(
            "PLUGIN CONNECTED: {0} (version={1} protocol={2}) from {3}:{4}".format(
                client.name,
                client.version if client.version is not None else "?",
                client.protocol if client.protocol is not None else "?",
                client.addr[0],
                client.addr[1],
            )
        )
        self._send(client, "welcome", payload={
            "name": "rbxforge",
            "version": APP_VERSION,
            "protocol": PROTOCOL_VERSION,
        })

    def _on_pong(self, client, message):
        mid = message.get("id")
        with self.pong_lock:
            event = self.pong_events.get(mid) if mid is not None else None
        if event is not None:
            event["received_at"] = time.monotonic()
            event["event"].set()
            self.log("received pong (id={0})".format(mid))
        else:
            self.log("received unexpected pong (id={0}); ignoring".format(mid))

    def _on_response(self, client, message):
        mid = message.get("id")
        with self.request_lock:
            event = self.request_events.get(mid) if mid is not None else None
        if event is not None:
            event["received_at"] = time.monotonic()
            event["response"] = message.get("payload") or {}
            event["event"].set()
            self.log("received response (id={0})".format(mid))
        else:
            self.log("received unexpected response (id={0}); ignoring".format(mid))

    def on_close(self, client):
        was_plugin = client.name is not None
        with self.connection_lock:
            if self.connection is client:
                self.connection = None
        if was_plugin:
            self.log("PLUGIN DISCONNECTED: {0}".format(client.name))
        else:
            self.log("client disconnected")

    # -- outbound messages ------------------------------------------------- #

    def _send(self, client, mtype, mid=None, payload=None):
        message = {
            "type": mtype,
            "id": mid,
            "version": PROTOCOL_VERSION,
            "timestamp": time.time(),
            "payload": payload or {},
        }
        return client.send_json(message)

    def _send_error(self, client, mid, code, message):
        self._send(client, "error", mid=mid, payload={"code": code, "message": message})

    def send_ping(self, timeout=10.0):
        with self.connection_lock:
            client = self.connection
        if client is None:
            self.log(
                "cannot ping: no plugin is connected "
                "(start RBXForge, then click Connect in the Studio plugin)"
            )
            return False
        with self.pong_lock:
            self._next_id += 1
            mid = "ping-{0}".format(self._next_id)
            event = {"event": threading.Event(), "received_at": None}
            self.pong_events[mid] = event
        sent = self._send(client, "ping", mid=mid, payload={
            "message": "ping",
            "timestamp": time.time(),
        })
        if not sent:
            with self.pong_lock:
                self.pong_events.pop(mid, None)
            self.log("cannot ping: failed to send (plugin disconnected?)")
            return False
        started = time.monotonic()
        event["event"].wait(timeout)
        with self.pong_lock:
            self.pong_events.pop(mid, None)
        if event["received_at"] is not None:
            self.log("✓ PONG received")
            return True
        self.log("timed out waiting for pong ({0}) after {1:g}s".format(mid, timeout))
        return False

    def send_request(self, tool, params, timeout=10.0):
        """Send a tool request and wait for its response.

        Returns the response payload on success, or None on timeout / send
        failure / no plugin connection.
        """
        with self.connection_lock:
            client = self.connection
        if client is None:
            self.log(
                "cannot execute {0}: no plugin is connected "
                "(start RBXForge, then click Connect in the Studio plugin)".format(tool)
            )
            return None
        with self.request_lock:
            self._next_id += 1
            mid = "req-{0}".format(self._next_id)
            event = {"event": threading.Event(), "received_at": None, "response": None}
            self.request_events[mid] = event
        sent = self._send(client, "request", mid=mid, payload={
            "tool": tool,
            "params": params,
        })
        if not sent:
            with self.request_lock:
                self.request_events.pop(mid, None)
            self.log("cannot execute {0}: failed to send (plugin disconnected?)".format(tool))
            return None
        started = time.monotonic()
        event["event"].wait(timeout)
        with self.request_lock:
            self.request_events.pop(mid, None)
        if event["received_at"] is not None:
            elapsed = (event["received_at"] - started) * 1000.0
            self.log("response received for {0} in {1:.1f} ms".format(mid, elapsed))
            return event["response"]
        self.log("timed out waiting for response ({0}) after {1:g}s".format(mid, timeout))
        return None

    def execute_tool(self, name, params, timeout=10.0):
        """Validate and run a registered tool; returns True/False and logs results."""
        try:
            result = self.registry.execute(self, name, params, timeout)
            if result and getattr(self, "history", None) is not None:
                mutating_tools = {
                    "create_part", "create_script", "create_ui", "create_folder",
                    "create_model", "create_remote", "modify_instance", "modify_script",
                    "insert_asset", "delete_instance"
                }
                if name in mutating_tools:
                    target_path = (params or {}).get("path") or (params or {}).get("target_path") or (params or {}).get("parent_path", "Workspace")
                    if name in ("create_part", "create_script", "create_ui", "create_folder", "create_model", "create_remote"):
                        target_name = (params or {}).get("name") or "Part"
                        parent = (params or {}).get("parent_path") or (params or {}).get("parent") or "Workspace"
                        target_path = "{0}/{1}".format(str(parent).rstrip("/"), target_name)
                    self.history.record(name, target_path, new_state=params, description="Executed {0}".format(name))
            return result
        except UnknownToolError as exc:
            self.log("cannot execute: {0}".format(exc))
            return False
        except InvalidParamsError as exc:
            self.log("cannot execute {0}: invalid parameters: {1}".format(name, exc))
            return False
        except InsertionPolicyError as exc:
            # Phase 7D: a bounded-insertion rejection before anything was sent.
            # Log the specific reason (code + message) and fail like any other
            # tool failure; nothing reaches the plugin.
            self.log("cannot execute {0}: [{1}] {2}".format(name, exc.code, exc.message))
            return False

    def create_part(self, timeout=10.0):
        """Create the test part in Studio via the registered create_part tool."""
        return self.execute_tool("create_part", CREATE_PART_DEFAULT_PARAMS, timeout)

    def create_script(self, params=None, timeout=10.0):
        """Create a script in Studio via the registered create_script tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = CREATE_SCRIPT_DEFAULT_PARAMS
        return self.execute_tool("create_script", params, timeout)

    def create_ui(self, params=None, timeout=10.0):
        """Create a ScreenGui in Studio via the registered create_ui tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = CREATE_UI_DEFAULT_PARAMS
        return self.execute_tool("create_ui", params, timeout)

    def create_folder(self, params=None, timeout=10.0):
        """Create a Folder in Studio via the registered create_folder tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = CREATE_FOLDER_DEFAULT_PARAMS
        return self.execute_tool("create_folder", params, timeout)

    def create_model(self, params=None, timeout=10.0):
        """Create a Model in Studio via the registered create_model tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = CREATE_MODEL_DEFAULT_PARAMS
        return self.execute_tool("create_model", params, timeout)

    def create_remote(self, params=None, timeout=10.0):
        """Create a RemoteEvent or RemoteFunction in Studio via the registered create_remote tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = CREATE_REMOTE_DEFAULT_PARAMS
        return self.execute_tool("create_remote", params, timeout)

    def run_luau(self, params=None, timeout=10.0):
        """Execute a Luau snippet in Studio via the registered run_luau tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = RUN_LUAU_DEFAULT_PARAMS
        return self.execute_tool("run_luau", params, timeout)

    def save_checkpoint(self, params=None, timeout=10.0):
        """Save a scene checkpoint via the registered save_checkpoint tool."""
        if params is None:
            params = SAVE_CHECKPOINT_DEFAULT_PARAMS
        return self.execute_tool("save_checkpoint", params, timeout)

    def restore_checkpoint(self, params=None, timeout=10.0):
        """Restore a scene checkpoint via the registered restore_checkpoint tool."""
        if params is None:
            params = RESTORE_CHECKPOINT_DEFAULT_PARAMS
        return self.execute_tool("restore_checkpoint", params, timeout)

    def history_summary(self, params=None, timeout=10.0):
        """Query recent session history via the registered history_summary tool."""
        if params is None:
            params = HISTORY_SUMMARY_DEFAULT_PARAMS
        return self.execute_tool("history_summary", params, timeout)

    def history_undo(self, params=None, timeout=10.0):
        """Undo the last recorded action via the registered history_undo tool."""
        if params is None:
            params = HISTORY_UNDO_DEFAULT_PARAMS
        return self.execute_tool("history_undo", params, timeout)

    def history_redo(self, params=None, timeout=10.0):
        """Redo the last undone action via the registered history_redo tool."""
        if params is None:
            params = HISTORY_REDO_DEFAULT_PARAMS
        return self.execute_tool("history_redo", params, timeout)

    def lint_project(self, params=None, timeout=10.0):
        """Perform static project analysis via the registered lint_project tool."""
        if params is None:
            params = LINT_PROJECT_DEFAULT_PARAMS
        return self.execute_tool("lint_project", params, timeout)

    def profile_scene(self, params=None, timeout=10.0):
        """Perform scene profiling and budget diagnostics via the registered profile_scene tool."""
        if params is None:
            params = PROFILE_SCENE_DEFAULT_PARAMS
        return self.execute_tool("profile_scene", params, timeout)

    def repair_scene(self, params=None, timeout=10.0):
        """Perform automated place repairs via the registered repair_scene tool."""
        if params is None:
            params = REPAIR_SCENE_DEFAULT_PARAMS
        return self.execute_tool("repair_scene", params, timeout)

    def export_package(self, params=None, timeout=10.0):
        """Export place package manifest via the registered export_package tool."""
        if params is None:
            params = {"target_path": "Workspace", "name": "Package"}
        return self.execute_tool("export_package", params, timeout)

    def import_package(self, params=None, timeout=10.0):
        """Import place package manifest via the registered import_package tool."""
        return self.execute_tool("import_package", params or {}, timeout)

    def sync_session(self, params=None, timeout=10.0):
        """Synchronize collaborative session state via the registered sync_session tool."""
        return self.execute_tool("sync_session", params or {}, timeout)

    def bundle_assets(self, params=None, timeout=10.0):
        """Package scene assets into bundles via the registered bundle_assets tool."""
        return self.execute_tool("bundle_assets", params or {}, timeout)

    def orchestrate_scene(self, params=None, timeout=30.0):
        """Execute autonomous scene lifecycle pipeline via the registered orchestrate_scene tool."""
        return self.execute_tool("orchestrate_scene", params or {}, timeout)

    def modify_script(self, params=None, timeout=10.0):
        """Modify a Script in Studio via the registered modify_script tool.

        ``params`` defaults to the fixed test parameters when omitted.
        """
        if params is None:
            params = MODIFY_SCRIPT_DEFAULT_PARAMS
        return self.execute_tool("modify_script", params, timeout)

    def modify_instance(self, path, properties, timeout=10.0):
        """Modify an instance's allowlisted properties in Studio via the
        registered modify_instance tool.

        ``path`` is the full Workspace-rooted path (e.g. "Workspace.SpawnLocation");
        ``properties`` is a dict of allowlisted property names to values.
        """
        return self.execute_tool(
            "modify_instance", {"path": path, "properties": properties}, timeout
        )

    def inspect_hierarchy(self, depth=None, timeout=10.0):
        """Snapshot the Studio Workspace hierarchy via the inspect_hierarchy tool.

        ``depth`` defaults to the plugin/CLI default (3) when omitted.
        """
        params = {}
        if depth is not None:
            params["depth"] = depth
        return self.execute_tool("inspect_hierarchy", params, timeout)

    def find_instances(self, query, max_results=None, timeout=10.0):
        """Search the Studio Workspace hierarchy via the find_instances tool.

        ``max_results`` defaults to the plugin/CLI default (20) when omitted.
        """
        params = {"query": query}
        if max_results is not None:
            params["max_results"] = max_results
        return self.execute_tool("find_instances", params, timeout)

    def inspect_instance(self, path, timeout=10.0):
        """Inspect one Studio Workspace instance via the inspect_instance tool.

        ``path`` names the instance, e.g. "Workspace.SpawnLocation".
        """
        return self.execute_tool("inspect_instance", {"path": path}, timeout)

    def plan_scene(self, goal, timeout=10.0):
        """Plan placements for a goal and store the plan's slots (Phase 8C).

        Read-only: reads the Workspace hierarchy, resolves the objects the goal
        names, and stores one ``slot`` -> absolute position entry per planned
        placement, ready for :meth:`insert_asset`'s ``plan_slot``. A new plan
        replaces the previous one.
        """
        return self.execute_tool("plan_scene", {"goal": goal}, timeout)

    def asset_search(self, query, asset_type=None, max_results=None,
                     timeout=10.0, verified_only=False, min_rating=None):
        """Search the Creator Store (Phase 7A) via the asset_search tool.

        Read-only: the search runs locally over the Open Cloud Creator Store
        API (see cli/roblox_assets.py) and never touches the plugin or the
        WebSocket protocol. Requires RBXFORGE_OPEN_CLOUD_API_KEY in the
        environment (or an injected ``asset_client``). Returns the bounded
        result dict on success (truthy), or False on failure.
        """
        params = {"query": query}
        if asset_type is not None:
            params["asset_type"] = asset_type
        if max_results is not None:
            params["max_results"] = max_results
        if verified_only:
            params["verified_only"] = True
        if min_rating is not None:
            params["min_rating"] = min_rating
        return self.execute_tool("asset_search", params, timeout)

    def recommend_assets(self, query, asset_type=None, creator=None,
                         max_results=None, limit=None, timeout=10.0,
                         verified_only=False, min_rating=None):
        """Search the Creator Store and rank the results (Phase 7B).

        Runs the read-only Phase 7A search via ``asset_search`` and ranks the
        returned metadata into a bounded, deterministic, explainable list via
        the ``recommend_assets`` tool (see cli/asset_ranking.py). ``creator``
        optionally biases toward a specific creator; ``limit`` bounds the
        number of recommendations (clamped to 1..5, default 3). Read-only:
        no API calls beyond the search, and nothing is downloaded, inserted,
        or purchased. Returns the bounded result dict on success (truthy),
        or False on failure.
        """
        params = {"query": query}
        if asset_type is not None:
            params["asset_type"] = asset_type
        if creator is not None:
            params["creator"] = creator
        if max_results is not None:
            params["max_results"] = max_results
        if limit is not None:
            params["limit"] = limit
        if verified_only:
            params["verified_only"] = True
        if min_rating is not None:
            params["min_rating"] = min_rating
        return self.execute_tool("recommend_assets", params, timeout)

    def insert_asset(self, asset_id, parent_path=None, position=None,
                     reference_path=None, timeout=10.0, plan_slot=None):
        """Insert a Creator Store asset into the Studio project (Phase 7C).

        ``asset_id`` must be the exact id of an asset returned by a prior
        ``asset_search`` / ``recommend_assets`` call in this session (the tool
        rejects ids it has not seen, so ids are never invented). ``parent_path``
        is the optional game-rooted container (default Workspace); give at most
        one of ``position`` (absolute vec3) and ``reference_path`` (a path to
        place near, e.g. "Workspace.SpawnLocation"), or neither. ``plan_slot``
        (Phase 8C) is a slot from the last ``plan_scene`` call; the planned
        position is then used and may not be combined with either of the other
        two. Returns True when the plugin reports the insertion, else False.

        ``plan_slot`` is last so ``timeout`` keeps its original position for
        callers that pass it positionally.
        """
        params = {"asset_id": asset_id}
        if parent_path is not None:
            params["parent_path"] = parent_path
        if position is not None:
            params["position"] = position
        if reference_path is not None:
            params["reference_path"] = reference_path
        if plan_slot is not None:
            params["plan_slot"] = plan_slot
        return self.execute_tool("insert_asset", params, timeout)

    def ask(self, prompt):
        """Run one natural-language prompt through the AI agent (Phase 3B-4D).

        The agent (cli/agent.py) uses the environment-configured provider, sends
        the registered tool definitions along with the prompt, and drives a
        bounded multi-step loop: it may call the inspection tools to gather
        project context, then an action tool such as create_part, all through
        this instance's ToolRegistry (this RBXForge acts as the connection
        handed to the tools). Single-step requests behave exactly as before.

        Provider errors, malformed output, unknown tools, invalid arguments,
        and execution failures are condensed into a short
        "[rbxforge] AI failed: ..." log line; nothing here raises, so the
        interactive REPL always survives an AI/agent failure.
        Returns True when the request completed (an action tool ran, or the
        model finished with a report), else False.
        """
        agent_mod = _import_agent()
        if agent_mod is None:
            self.log("AI agent unavailable: cli/agent.py could not be imported")
            return False
        if self._agent is None:
            try:
                self._agent = agent_mod.agent_from_env(registry=self.registry, rbx=self)
            except agent_mod.providers.ProviderError as exc:
                self.log("AI agent unavailable: {0}".format(exc))
                return False
        result = self._agent.run(prompt)
        if result.ok:
            if result.tool is not None:
                self.log("AI OK: called {0!r} -> {1!r}".format(result.tool.name, result.output))
            else:
                report = (result.message or "").strip()
                self.log("AI OK: {0}".format(report[:200] if report else "done"))
            return True
        code = (result.error or {}).get("code", "error")
        detail = (result.error or {}).get("message", "unknown error")
        self.log("AI failed: {0}: {1}".format(code, detail))
        return False

    # -- lifecycle --------------------------------------------------------- #

    def start(self):
        self.server = WSServer(
            self.host,
            self.port,
            on_open=self.on_open,
            on_message=self.on_message,
            on_close=self.on_close,
        )
        return self.server.start()

    def stop(self):
        if self.server:
            self.server.stop()


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #


def wait_for_plugin(rbx, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with rbx.connection_lock:
            if rbx.connection is not None:
                return True
        time.sleep(0.1)
    rbx.log("timed out waiting for the plugin to connect")
    return False


def repl(rbx, console, prompt="RBXForge> "):
    print("Type 'help' for commands.")
    while True:
        console.set_prompt(prompt)
        console.draw_prompt()
        try:
            line = input()
        except EOFError:
            print()
            return
        except KeyboardInterrupt:
            print()
            return
        finally:
            console.set_prompt(None)
        line = line.strip()
        if not line:
            continue
        command = line.split()[0].lower()
        if command in ("quit", "exit", "q"):
            return
        elif command == "ping":
            rbx.send_ping()
        elif command == "create_part":
            rbx.create_part()
        elif command == "create_script":
            after = line.strip()[len(command):].strip()
            params = dict(CREATE_SCRIPT_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["name"] = after
            rbx.create_script(params)
        elif command == "create_ui":
            after = line.strip()[len(command):].strip()
            params = dict(CREATE_UI_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["name"] = after
            rbx.create_ui(params)
        elif command == "create_folder":
            after = line.strip()[len(command):].strip()
            params = dict(CREATE_FOLDER_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["name"] = after
            rbx.create_folder(params)
        elif command == "create_model":
            after = line.strip()[len(command):].strip()
            params = dict(CREATE_MODEL_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["name"] = after
            rbx.create_model(params)
        elif command == "create_remote":
            after = line.strip()[len(command):].strip()
            params = dict(CREATE_REMOTE_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["name"] = after
            rbx.create_remote(params)
        elif command == "run_luau":
            after = line.strip()[len(command):].strip()
            params = dict(RUN_LUAU_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["code"] = after
            rbx.run_luau(params)
        elif command == "save_checkpoint":
            after = line.strip()[len(command):].strip()
            params = dict(SAVE_CHECKPOINT_DEFAULT_PARAMS) if after else None
            if params is not None:
                parts = after.split(None, 1)
                if len(parts) >= 1:
                    params["name"] = parts[0]
                if len(parts) >= 2:
                    params["target_path"] = parts[1]
            rbx.save_checkpoint(params)
        elif command == "restore_checkpoint":
            after = line.strip()[len(command):].strip()
            params = dict(RESTORE_CHECKPOINT_DEFAULT_PARAMS) if after else None
            if params is not None:
                params["name"] = after
            rbx.restore_checkpoint(params)
        elif command == "history":
            after = line.strip()[len(command):].strip()
            limit = int(after) if after.isdigit() else 10
            rbx.history_summary({"limit": limit})
        elif command == "undo":
            rbx.history_undo({})
        elif command == "redo":
            rbx.history_redo({})
        elif command == "lint":
            after = line.strip()[len(command):].strip()
            params = dict(LINT_PROJECT_DEFAULT_PARAMS)
            if after:
                params["target_path"] = after
            rbx.lint_project(params)
        elif command == "profile":
            after = line.strip()[len(command):].strip()
            params = dict(PROFILE_SCENE_DEFAULT_PARAMS)
            if after:
                params["target_path"] = after
            rbx.profile_scene(params)
        elif command == "repair":
            after = line.strip()[len(command):].strip()
            params = dict(REPAIR_SCENE_DEFAULT_PARAMS)
            if after:
                if "--dry-run" in after or "--preview" in after:
                    params["dry_run"] = True
                    after = after.replace("--dry-run", "").replace("--preview", "").strip()
                if after:
                    params["target_path"] = after
            rbx.repair_scene(params)
        elif command == "export":
            after = line.strip()[len(command):].strip()
            params = {"target_path": "Workspace", "name": "Package"}
            if after:
                parts = after.split(None, 1)
                if len(parts) >= 1:
                    params["target_path"] = parts[0]
                if len(parts) >= 2:
                    params["output_file"] = parts[1]
            rbx.export_package(params)
        elif command == "import":
            after = line.strip()[len(command):].strip()
            params = {"target_container_path": "Workspace", "conflict_strategy": "rename"}
            if after:
                parts = after.split(None, 2)
                if len(parts) >= 1:
                    params["package_file"] = parts[0]
                if len(parts) >= 2:
                    params["target_container_path"] = parts[1]
                if len(parts) >= 3:
                    params["conflict_strategy"] = parts[2]
            rbx.import_package(params)
        elif command == "sync":
            after = line.strip()[len(command):].strip()
            params = {"target_path": after if after else "Workspace"}
            rbx.sync_session(params)
        elif command == "lock":
            after = line.strip()[len(command):].strip()
            parts = after.split()
            if not parts or parts[0] not in ("acquire", "release"):
                rbx.log("lock: usage 'lock <acquire|release> [path] [client_id]'")
            else:
                action = parts[0]
                target_path = parts[1] if len(parts) > 1 else "Workspace"
                client_id = parts[2] if len(parts) > 2 else "agent-1"
                rbx.sync_session({
                    "target_path": target_path,
                    "lock_action": action,
                    "client_id": client_id,
                })
        elif command == "bundle":
            after = line.strip()[len(command):].strip()
            params = {"target_path": "Workspace", "name": "AssetBundle"}
            if after:
                parts = after.split(None, 1)
                if len(parts) >= 1:
                    params["target_path"] = parts[0]
                if len(parts) >= 2:
                    params["output_file"] = parts[1]
            rbx.bundle_assets(params)
        elif command == "orchestrate":
            after = line.strip()[len(command):].strip()
            params = {"target_path": "Workspace", "goal": "build landmark scene"}
            if after:
                parts = after.split(None, 1)
                if len(parts) >= 1:
                    params["target_path"] = parts[0]
                if len(parts) >= 2:
                    params["goal"] = parts[1]
            rbx.orchestrate_scene(params)
        elif command == "modify_script":
            after = line.strip()[len(command):].strip()
            params = dict(MODIFY_SCRIPT_DEFAULT_PARAMS) if after else None
            if params is not None:
                parts = after.split(None, 1)
                if len(parts) >= 1:
                    params["path"] = parts[0]
                if len(parts) >= 2:
                    params["source"] = parts[1]
            rbx.modify_script(params)
        elif command == "modify_instance":
            after = line.strip()[len(command):].strip()
            brace = after.find("{")
            if brace < 0:
                rbx.log("modify_instance: no JSON properties given (e.g. "
                        "'modify_instance Workspace.SpawnLocation {\"neutral\": false}')")
            else:
                path = after[:brace].strip()
                json_text = after[brace:]
                try:
                    properties = json.loads(json_text)
                except ValueError:
                    rbx.log("modify_instance: invalid JSON properties: {0!r}".format(json_text))
                else:
                    if not path:
                        rbx.log("modify_instance: no path given (e.g. "
                                "'modify_instance Workspace.SpawnLocation {\"neutral\": false}')")
                    elif not isinstance(properties, dict):
                        rbx.log("modify_instance: properties must be a JSON object")
                    else:
                        rbx.modify_instance(path, properties)
        elif command == "inspect_hierarchy":
            parts = line.split(None, 1)
            depth = None
            if len(parts) > 1:
                try:
                    depth = int(parts[1])
                except ValueError:
                    rbx.log("inspect_hierarchy: ignoring invalid depth {0!r}".format(parts[1]))
            rbx.inspect_hierarchy(depth)
        elif command == "find_instances":
            after = line.strip()[len(command):].strip()
            if not after:
                rbx.log("find_instances: no query given (e.g. 'find_instances Baseplate')")
            else:
                max_results = None
                words = after.split()
                if len(words) >= 2:
                    try:
                        parsed = int(words[-1])
                    except ValueError:
                        pass
                    else:
                        max_results = parsed
                        after = " ".join(words[:-1])
                rbx.find_instances(after, max_results)
        elif command == "inspect_instance":
            after = line.strip()[len(command):].strip()
            if not after:
                rbx.log("inspect_instance: no path given (e.g. "
                        "'inspect_instance Workspace.SpawnLocation')")
            else:
                rbx.inspect_instance(after)
        elif command == "asset_search":
            after = line.strip()[len(command):].strip()
            if not after:
                rbx.log("asset_search: no query given (e.g. 'asset_search sword')")
            else:
                max_results = None
                words = after.split()
                if len(words) >= 2:
                    try:
                        parsed = int(words[-1])
                    except ValueError:
                        pass
                    else:
                        max_results = parsed
                        after = " ".join(words[:-1])
                rbx.asset_search(after, max_results=max_results)
        elif command == "recommend_assets":
            after = line.strip()[len(command):].strip()
            if not after:
                rbx.log("recommend_assets: no query given (e.g. "
                        "'recommend_assets shop model')")
            else:
                limit = None
                words = after.split()
                if len(words) >= 2:
                    try:
                        parsed = int(words[-1])
                    except ValueError:
                        pass
                    else:
                        limit = parsed
                        after = " ".join(words[:-1])
                rbx.recommend_assets(after, limit=limit)
        elif command == "plan_scene":
            after = line.strip()[len(command):].strip()
            if not after:
                rbx.log("plan_scene: no goal given (e.g. "
                        "'plan_scene spread three trees along the road')")
            else:
                rbx.plan_scene(after)
        elif command == "insert_asset":
            after = line.strip()[len(command):].strip()
            if not after:
                rbx.log("insert_asset: no asset_id given (e.g. "
                        "'insert_asset 135522 Workspace' - the id must come from an "
                        "earlier asset_search / recommend_assets, it is never invented)")
            else:
                words = after.split()
                asset_id = words[0]
                parent_path = words[1] if len(words) > 1 else None
                rbx.insert_asset(asset_id, parent_path=parent_path)
        elif command == "status":
            with rbx.connection_lock:
                client = rbx.connection
            if client is not None:
                rbx.log(
                    "connected: {0} (version={1}) at {2}:{3}".format(
                        client.name,
                        client.version if client.version is not None else "?",
                        client.addr[0],
                        client.addr[1],
                    )
                )
            else:
                rbx.log("no plugin connected")
        elif command == "help":
            print("commands:")
            print("  ping        - send a ping to the connected plugin and wait for pong")
            print("  create_part - run the create_part tool (creates a test Part in Studio)")
            print("  create_script [name]")
            print("              - run the create_script tool (creates a test Script in")
            print("                ServerScriptService; optional name overrides the default)")
            print("  create_ui [name]")
            print("              - run the create_ui tool (creates a ScreenGui in")
            print("                StarterGui; optional name overrides the default)")
            print("  create_folder [name]")
            print("              - run the create_folder tool (creates a Folder in")
            print("                Workspace; optional name overrides the default)")
            print("  create_model [name]")
            print("              - run the create_model tool (creates a Model in")
            print("                Workspace; optional name overrides the default)")
            print("  create_remote [name]")
            print("              - run the create_remote tool (creates a RemoteEvent in")
            print("                ReplicatedStorage; optional name overrides the default)")
            print("  run_luau <code>")
            print("              - run arbitrary Luau code in Studio and display output")
            print("  save_checkpoint [name] [path]")
            print("              - snapshot scene state at path (defaults to Workspace)")
            print("  restore_checkpoint [name]")
            print("              - restore scene state from a named checkpoint")
            print("  history [limit]")
            print("              - show recent scene mutations (default limit: 10)")
            print("  undo        - undo the last scene mutation via ChangeHistoryService")
            print("  redo        - redo the last undone mutation via ChangeHistoryService")
            print("  lint [path]")
            print("              - perform static analysis and hygiene checks on scripts,")
            print("                hierarchy, and naming conventions under path (default: Workspace)")
            print("  profile [path]")
            print("              - run performance diagnostics and budget analysis on")
            print("                instances under path (default: Workspace)")
            print("  repair [path] [--dry-run]")
            print("              - run automated place repairs on hierarchy defects")
            print("                (default: Workspace, supports --dry-run preview)")
            print("  export [path] [file]")
            print("              - export instance subtree to PackageManifest JSON")
            print("  import <file> [path] [strategy]")
            print("              - import PackageManifest into Studio hierarchy")
            print("  sync [path] - synchronise scene hierarchy and resolve state")
            print("  lock <acquire|release> [path] [client_id]")
            print("              - acquire or release an operational lock on path")
            print("  bundle [path] [file]")
            print("              - package scene assets under path into an asset bundle")
            print("  orchestrate [path] [goal]")
            print("              - run full autonomous scene lifecycle pipeline (inspect, plan, lint, repair, profile, package)")
            print("  modify_script [path] [source]")
            print("              - run the modify_script tool (updates source of a")
            print("                Script, LocalScript, or ModuleScript)")
            print("  modify_instance <path> <json>")
            print("              - run the modify_instance tool (changes allowlisted")
            print("                properties on one instance, e.g.")
            print("                'modify_instance Workspace.SpawnLocation {\"neutral\": false}')")
            print("  inspect_hierarchy [depth]")
            print("              - snapshot the Workspace tree (default depth: 3)")
            print("  find_instances <query> [max_results]")
            print("              - search the Workspace for instances whose name matches")
            print("                <query>, case-insensitively (default max_results: 20)")
            print("  inspect_instance <path>")
            print("              - inspect one Workspace instance by its full path")
            print("                (e.g. Workspace.SpawnLocation)")
            print("  plan_scene <goal>")
            print("              - plan placements for a natural-language goal (e.g.")
            print("                'plan_scene spread three trees along the road');")
            print("                read-only, and each planned slot (item_1, item_2, ...)")
            print("                can then be used as insert_asset's plan_slot")
            print("  asset_search <query> [max_results] [--verified] [--min-rating=N]")
            print("              - search the Creator Store over the Open Cloud API")
            print("                (read-only; default max_results: 5; supports creator")
            print("                verification filtering and minimum rating thresholds)")
            print("  recommend_assets <query> [limit] [--verified] [--min-rating=N]")
            print("              - search the Creator Store and rank the results into")
            print("                a bounded, explainable recommendation list")
            print("                (read-only; default limit: 3, max: 5; includes verified")
            print("                creator bonus/filtering and minimum rating threshold)")
            print("  insert_asset <asset_id> [parent_path]")
            print("              - insert a Creator Store asset into the project; the")
            print("                id must come from an earlier asset_search /")
            print("                recommend_assets (ids are never invented)")
            print("  status      - show connection status")
            print("  ask <text>  - send <text> to the AI agent (same as any other input)")
            print("  quit        - stop RBXForge")
            print("any other input is sent to the AI agent as a prompt")
        elif command == "ask":
            parts = line.split(None, 1)
            prompt = parts[1] if len(parts) > 1 else ""
            if not prompt:
                rbx.log("ask: no prompt given (e.g. 'ask create a red cube')")
            else:
                rbx.ask(prompt)
        else:
            rbx.ask(line)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="rbxforge",
        description="RBXForge local process. Phase 3C: local WebSocket connection "
                    "with the RBXForge Studio plugin, a formal tool layer, and an "
                    "interactive AI REPL (plain text input goes to the AI agent).",
    )
    parser.add_argument(
        "--host", default=DEFAULT_HOST,
        help="host to bind (default: {0})".format(DEFAULT_HOST),
    )
    parser.add_argument(
        "--port", type=int, default=DEFAULT_PORT,
        help="port to bind (default: {0}; 0 picks a free port)".format(DEFAULT_PORT),
    )
    parser.add_argument(
        "--version", action="version", version="%(prog)s " + __version__,
        help="show program's version number and exit",
    )
    parser.add_argument(
        "--no-tui", action="store_true",
        help="disable interactive TUI dashboard and use standard line REPL",
    )
    parser.add_argument(
        "--ping-once", action="store_true",
        help="wait for the plugin to connect, send one ping, report, then exit",
    )
    parser.add_argument(
        "--create-part-once", action="store_true",
        help="wait for the plugin to connect, create one test part, report, then exit",
    )
    parser.add_argument(
        "--create-script-once", action="store_true",
        help="wait for the plugin to connect, create one test script, report, then exit",
    )
    parser.add_argument(
        "--modify-instance-once", action="store_true",
        help="wait for the plugin to connect, modify the instance at --path with "
             "the --properties (JSON) allowlisted properties, report, then exit",
    )
    parser.add_argument(
        "--inspect-hierarchy-once", action="store_true",
        help="wait for the plugin to connect, snapshot the Workspace hierarchy, "
             "report, then exit",
    )
    parser.add_argument(
        "--find-instances-once", action="store_true",
        help="wait for the plugin to connect, search the Workspace hierarchy for "
             "--query, report, then exit",
    )
    parser.add_argument(
        "--inspect-instance-once", action="store_true",
        help="wait for the plugin to connect, inspect the Workspace instance at "
             "--path, report, then exit",
    )
    parser.add_argument(
        "--asset-search-once", action="store_true",
        help="search the Creator Store for --query over the Open Cloud API "
             "(read-only, local HTTP, no plugin needed), report, then exit",
    )
    parser.add_argument(
        "--recommend-assets-once", action="store_true",
        help="search the Creator Store for --query, rank the results, and "
             "return a bounded list of ranked recommendations (read-only, "
             "local HTTP, no plugin needed), report, then exit",
    )
    parser.add_argument(
        "--insert-asset-once", action="store_true",
        help="wait for the plugin to connect, insert the Creator Store asset "
             "--asset-id into the project, report, then exit (the agent path "
             "instead requires the id to come from a prior asset_search / "
             "recommend_assets call)",
    )
    parser.add_argument(
        "--plan-scene-once", action="store_true",
        help="wait for the plugin to connect, plan placements for --goal "
             "(e.g. 'spread three trees along the road'), print the plan, then "
             "exit (read-only; does not modify the project)",
    )
    parser.add_argument(
        "--create-ui-once", action="store_true",
        help="wait for the plugin to connect, create one ScreenGui, report, then exit",
    )
    parser.add_argument(
        "--create-folder-once", action="store_true",
        help="wait for the plugin to connect, create one Folder, report, then exit",
    )
    parser.add_argument(
        "--create-model-once", action="store_true",
        help="wait for the plugin to connect, create one Model, report, then exit",
    )
    parser.add_argument(
        "--create-remote-once", action="store_true",
        help="wait for the plugin to connect, create one RemoteEvent, report, then exit",
    )
    parser.add_argument(
        "--run-luau-once", action="store_true",
        help="wait for the plugin to connect, run a Luau snippet in Studio, report, then exit",
    )
    parser.add_argument(
        "--code", default=None,
        help="Luau code snippet for --run-luau-once",
    )
    parser.add_argument(
        "--save-checkpoint-once", action="store_true",
        help="wait for the plugin to connect, save a scene checkpoint, report, then exit",
    )
    parser.add_argument(
        "--restore-checkpoint-once", action="store_true",
        help="wait for the plugin to connect, restore a scene checkpoint, report, then exit",
    )
    parser.add_argument(
        "--history-summary-once", action="store_true",
        help="query recent scene history, report, then exit",
    )
    parser.add_argument(
        "--undo-once", action="store_true",
        help="wait for the plugin to connect, undo the most recent scene mutation, report, then exit",
    )
    parser.add_argument(
        "--redo-once", action="store_true",
        help="wait for the plugin to connect, redo the most recent undone scene mutation, report, then exit",
    )
    parser.add_argument(
        "--lint-project-once", action="store_true",
        help="wait for the plugin to connect, lint project hierarchy and scripts, report, then exit",
    )
    parser.add_argument(
        "--lint-target", default=None,
        help="target hierarchy path for --lint-project-once (defaults to Workspace)",
    )
    parser.add_argument(
        "--profile-scene-once", action="store_true",
        help="wait for the plugin to connect, run scene performance diagnostics and budget analysis, report, then exit",
    )
    parser.add_argument(
        "--profile-target", default=None,
        help="target hierarchy path for --profile-scene-once (defaults to Workspace)",
    )
    parser.add_argument(
        "--profile-depth", type=int, default=5,
        help="depth limit for --profile-scene-once (defaults to 5)",
    )
    parser.add_argument(
        "--repair-scene-once", action="store_true",
        help="wait for the plugin to connect, run automated place repairs, report, then exit",
    )
    parser.add_argument(
        "--repair-target", default=None,
        help="target hierarchy path for --repair-scene-once (defaults to Workspace)",
    )
    parser.add_argument(
        "--repair-dry-run", action="store_true",
        help="preview repair actions without mutating place instances",
    )
    parser.add_argument(
        "--checkpoint-name", default=None,
        help="checkpoint name for --save-checkpoint-once and --restore-checkpoint-once",
    )
    parser.add_argument(
        "--checkpoint-target", default=None,
        help="target path for --save-checkpoint-once (defaults to Workspace)",
    )
    parser.add_argument(
        "--verified-only", action="store_true",
        help="filter Creator Store assets to only those from verified creators",
    )
    parser.add_argument(
        "--min-rating", type=float, default=None,
        help="minimum rating threshold (0.0 to 5.0) for Creator Store assets",
    )
    parser.add_argument(
        "--modify-script-once", action="store_true",
        help="wait for the plugin to connect, modify one Script, report, then exit",
    )
    parser.add_argument(
        "--source", default=None,
        help="Luau source code for --create-script-once or --modify-script-once",
    )
    parser.add_argument(
        "--goal", default=None,
        help="natural-language placement goal for --plan-scene-once",
    )
    parser.add_argument(
        "--plan-slot", default=None,
        help="plan slot (e.g. item_1) to insert at for --insert-asset-once; the "
             "position comes from the plan, so it may not be combined with "
             "--position or --reference-path",
    )
    parser.add_argument(
        "--depth", type=int, default=None,
        help="maximum hierarchy depth for --inspect-hierarchy-once (default: 3; "
             "must be a whole number in 1..{0})".format(MAX_HIERARCHY_DEPTH),
    )
    parser.add_argument(
        "--query", default=None,
        help="instance name query for --find-instances-once, or Creator Store "
             "query for --asset-search-once / --recommend-assets-once",
    )
    parser.add_argument(
        "--path", default=None,
        help="full instance path for --inspect-instance-once, e.g. "
             "'Workspace.SpawnLocation'",
    )
    parser.add_argument(
        "--properties", default=None,
        help="JSON object of allowlisted properties for --modify-instance-once, "
             "e.g. '{\"neutral\": false, \"duration\": 3}'",
    )
    parser.add_argument(
        "--max-results", type=int, default=None,
        help="maximum matches for --find-instances-once (default: {0}; must be a "
             "whole number in 1..{1}) or --asset-search-once (default: 5; must "
             "be a whole number in 1..20)".format(DEFAULT_FIND_MAX_RESULTS, MAX_FIND_RESULTS),
    )
    parser.add_argument(
        "--max-recommendations", type=int, default=None,
        help="maximum ranked recommendations for --recommend-assets-once "
             "(default: {0}; must be a whole number in 1..{1})".format(
                 DEFAULT_ASSET_RECOMMENDATIONS, MAX_ASSET_RECOMMENDATIONS),
    )
    ASSET_SEARCH_CLI_ASSET_TYPES = [
        "Audio", "Model", "Decal", "Plugin", "MeshPart", "Video", "FontFamily",
    ]
    parser.add_argument(
        "--asset-type", default=None, choices=ASSET_SEARCH_CLI_ASSET_TYPES,
        help="optional Creator Store category filter for --asset-search-once / "
             "--recommend-assets-once, one of Audio, Model, Decal, Plugin, "
             "MeshPart, Video, FontFamily",
    )
    parser.add_argument(
        "--creator", default=None,
        help="optional creator-name bias for --recommend-assets-once "
             "(ranking favors assets whose creator matches)",
    )
    parser.add_argument(
        "--asset-id", default=None,
        help="Creator Store asset id for --insert-asset-once (digits only; "
             "the agent path never invents ids)",
    )
    parser.add_argument(
        "--parent-path", default=None,
        help="game-rooted container path for --insert-asset-once "
             "(default: Workspace)",
    )
    parser.add_argument(
        "--export-package-once", action="store_true", default=False,
        help="export an instance subtree into a PackageManifest and exit",
    )
    parser.add_argument(
        "--export-target", default="Workspace",
        help="target hierarchy path for --export-package-once (default: Workspace)",
    )
    parser.add_argument(
        "--export-output", default=None,
        help="optional file path to save exported PackageManifest JSON",
    )
    parser.add_argument(
        "--import-package-once", action="store_true", default=False,
        help="import a PackageManifest into Studio and exit",
    )
    parser.add_argument(
        "--package-file", default=None,
        help="path of PackageManifest JSON file to import for --import-package-once",
    )
    parser.add_argument(
        "--import-target", default="Workspace",
        help="target container path for --import-package-once (default: Workspace)",
    )
    parser.add_argument(
        "--import-strategy", default="rename",
        choices=["rename", "overwrite", "skip"],
        help="conflict strategy for --import-package-once (default: rename)",
    )
    parser.add_argument(
        "--sync-session-once", action="store_true", default=False,
        help="synchronise scene session state and exit",
    )
    parser.add_argument(
        "--sync-target", default="Workspace",
        help="target hierarchy path for --sync-session-once (default: Workspace)",
    )
    parser.add_argument(
        "--sync-lock-action", default=None,
        choices=["acquire", "release", "none"],
        help="operational lock action for --sync-session-once (acquire, release, or none)",
    )
    parser.add_argument(
        "--sync-client-id", default=None,
        help="client identifier for operational locking (default: agent-1)",
    )
    parser.add_argument(
        "--bundle-assets-once", action="store_true", default=False,
        help="package scene assets into an asset bundle and exit",
    )
    parser.add_argument(
        "--bundle-target", default="Workspace",
        help="target hierarchy path for --bundle-assets-once (default: Workspace)",
    )
    parser.add_argument(
        "--bundle-name", default="AssetBundle",
        help="bundle name for --bundle-assets-once (default: AssetBundle)",
    )
    parser.add_argument(
        "--bundle-output", default=None,
        help="optional file path to save exported asset bundle JSON",
    )
    parser.add_argument(
        "--orchestrate-scene-once", action="store_true", default=False,
        help="execute autonomous scene lifecycle pipeline and exit",
    )
    parser.add_argument(
        "--orchestrate-target", default="Workspace",
        help="target hierarchy path for --orchestrate-scene-once (default: Workspace)",
    )
    parser.add_argument(
        "--orchestrate-goal", default="build landmark scene",
        help="natural-language goal for --orchestrate-scene-once",
    )
    parser.add_argument(
        "--orchestrate-output", default=None,
        help="optional asset bundle output file for --orchestrate-scene-once",
    )
    parser.add_argument(
        "--position", default=None,
        help='absolute 3D position JSON for --insert-asset-once, e.g. '
             '{"x": 0, "y": 5, "z": 0} (mutually exclusive with '
             '--reference-path)',
    )
    parser.add_argument(
        "--reference-path", default=None,
        help="full path of an existing instance to place the inserted asset "
             "near for --insert-asset-once (e.g. Workspace.SpawnLocation; "
             "mutually exclusive with --position)",
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0,
        help="seconds to wait for the plugin in the --*-once modes "
             "(default: 30)",
    )
    parser.add_argument(
        "--request-timeout", type=float, default=10.0,
        help="seconds to wait for a tool response (default: 10)",
    )
    args = parser.parse_args(argv)

    console = REPLConsole()
    rbx = RBXForge(args.host, args.port, console=console)

    if args.asset_search_once:
        # Phase 7A --asset-search-once is a local HTTP call over the Open Cloud
        # API: it deliberately does not start the WebSocket server, and there is
        # nothing to wait for plugin-wise. Validate the required flag first,
        # then run the search and exit.
        if not args.query:
            rbx.error("--asset-search-once requires --query <text>")
            return 2
        rbx.log("tools registered: {0}".format(
            ", ".join(tool.name for tool in rbx.registry.list())
        ))
        return 0 if rbx.asset_search(
            args.query, asset_type=args.asset_type,
            max_results=args.max_results, timeout=args.request_timeout,
            verified_only=args.verified_only, min_rating=args.min_rating,
        ) else 4

    if args.recommend_assets_once:
        # Phase 7B --recommend-assets-once mirrors --asset-search-once: local
        # HTTP only, no WebSocket server, nothing to wait for plugin-wise.
        if not args.query:
            rbx.error("--recommend-assets-once requires --query <text>")
            return 2
        rbx.log("tools registered: {0}".format(
            ", ".join(tool.name for tool in rbx.registry.list())
        ))
        return 0 if rbx.recommend_assets(
            args.query, asset_type=args.asset_type, creator=args.creator,
            max_results=args.max_results, limit=args.max_recommendations,
            timeout=args.request_timeout,
            verified_only=args.verified_only, min_rating=args.min_rating,
        ) else 4

    try:
        address = rbx.start()
    except OSError as exc:
        rbx.error("could not start server on {0}:{1}: {2}".format(args.host, args.port, exc))
        return 1
    rbx.log("listening on ws://{0}:{1} (protocol v{2})".format(address[0], address[1], PROTOCOL_VERSION))
    rbx.log("load the RBXForge plugin in Roblox Studio and click 'Connect'.")
    rbx.log("tools registered: {0}".format(
        ", ".join(tool.name for tool in rbx.registry.list())
    ))

    try:
        if args.ping_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.send_ping() else 3
        if args.create_part_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.create_part(args.request_timeout) else 4
        if args.create_script_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.create_script(timeout=args.request_timeout) else 4
        if args.create_ui_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.create_ui(timeout=args.request_timeout) else 4
        if args.create_folder_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.create_folder(timeout=args.request_timeout) else 4
        if args.create_model_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.create_model(timeout=args.request_timeout) else 4
        if args.create_remote_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.create_remote(timeout=args.request_timeout) else 4
        if args.run_luau_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(RUN_LUAU_DEFAULT_PARAMS)
            if args.code:
                params["code"] = args.code
            return 0 if rbx.run_luau(params, timeout=args.request_timeout) else 4
        if args.save_checkpoint_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(SAVE_CHECKPOINT_DEFAULT_PARAMS)
            if args.checkpoint_name:
                params["name"] = args.checkpoint_name
            if args.checkpoint_target:
                params["target_path"] = args.checkpoint_target
            return 0 if rbx.save_checkpoint(params, timeout=args.request_timeout) else 4
        if args.restore_checkpoint_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(RESTORE_CHECKPOINT_DEFAULT_PARAMS)
            if args.checkpoint_name:
                params["name"] = args.checkpoint_name
            return 0 if rbx.restore_checkpoint(params, timeout=args.request_timeout) else 4
        if args.history_summary_once:
            return 0 if rbx.history_summary(timeout=args.request_timeout) else 4
        if args.undo_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.history_undo(timeout=args.request_timeout) else 4
        if args.redo_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.history_redo(timeout=args.request_timeout) else 4
        if args.lint_project_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(LINT_PROJECT_DEFAULT_PARAMS)
            if args.lint_target:
                params["target_path"] = args.lint_target
            return 0 if rbx.lint_project(params, timeout=args.request_timeout) else 4
        if args.profile_scene_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(PROFILE_SCENE_DEFAULT_PARAMS)
            if args.profile_target:
                params["target_path"] = args.profile_target
            if args.profile_depth:
                params["depth"] = args.profile_depth
            return 0 if rbx.profile_scene(params, timeout=args.request_timeout) else 4
        if args.repair_scene_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(REPAIR_SCENE_DEFAULT_PARAMS)
            if args.repair_target:
                params["target_path"] = args.repair_target
            if args.repair_dry_run:
                params["dry_run"] = True
            return 0 if rbx.repair_scene(params, timeout=args.request_timeout) else 4
        if args.export_package_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = {"target_path": args.export_target or "Workspace", "name": "Package"}
            if args.export_output:
                params["output_file"] = args.export_output
            return 0 if rbx.export_package(params, timeout=args.request_timeout) else 4
        if args.import_package_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = {
                "target_container_path": args.import_target or "Workspace",
                "conflict_strategy": args.import_strategy or "rename",
            }
            if args.package_file:
                params["package_file"] = args.package_file
            return 0 if rbx.import_package(params, timeout=args.request_timeout) else 4
        if args.sync_session_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = {
                "target_path": args.sync_target or "Workspace",
            }
            if args.sync_lock_action:
                params["lock_action"] = args.sync_lock_action
            if args.sync_client_id:
                params["client_id"] = args.sync_client_id
            return 0 if rbx.sync_session(params, timeout=args.request_timeout) else 4
        if args.bundle_assets_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = {
                "target_path": args.bundle_target or "Workspace",
                "name": args.bundle_name or "AssetBundle",
            }
            if args.bundle_output:
                params["output_file"] = args.bundle_output
            return 0 if rbx.bundle_assets(params, timeout=args.request_timeout) else 4
        if args.orchestrate_scene_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = {
                "target_path": args.orchestrate_target or "Workspace",
                "goal": args.orchestrate_goal or "build landmark scene",
            }
            if args.orchestrate_output:
                params["package_output"] = args.orchestrate_output
            summary = rbx.orchestrate_scene(params, timeout=args.request_timeout)
            return 0 if (isinstance(summary, dict) and summary.get("ok")) else 4
        if args.modify_script_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            params = dict(MODIFY_SCRIPT_DEFAULT_PARAMS)
            if args.path:
                params["path"] = args.path
            if args.source:
                params["source"] = args.source
            return 0 if rbx.modify_script(params, timeout=args.request_timeout) else 4
        if args.modify_instance_once:
            if not args.path:
                rbx.error("--modify-instance-once requires --path <path>")
                return 2
            if not args.properties:
                rbx.error("--modify-instance-once requires --properties <json>")
                return 2
            try:
                properties = json.loads(args.properties)
            except ValueError:
                rbx.error("--properties must be a valid JSON object")
                return 2
            if not isinstance(properties, dict):
                rbx.error("--properties must be a JSON object")
                return 2
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.modify_instance(args.path, properties, args.request_timeout) else 4
        if args.inspect_hierarchy_once:
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.inspect_hierarchy(args.depth, args.request_timeout) else 4
        if args.find_instances_once:
            if not args.query:
                rbx.error("--find-instances-once requires --query <text>")
                return 2
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.find_instances(args.query, args.max_results, args.request_timeout) else 4
        if args.inspect_instance_once:
            if not args.path:
                rbx.error("--inspect-instance-once requires --path <text>")
                return 2
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.inspect_instance(args.path, args.request_timeout) else 4
        if args.plan_scene_once:
            # Phase 8C --plan-scene-once: read-only. It reads the live hierarchy
            # over the plugin connection, prints the plan, and exits without
            # touching the project.
            if not args.goal:
                rbx.error("--plan-scene-once requires --goal <text>")
                return 2
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            return 0 if rbx.plan_scene(args.goal, args.request_timeout) else 4
        if args.insert_asset_once:
            # Phase 7C --insert-asset-once: the human types the id explicitly,
            # so it is recorded as a known asset before execution (the Agent
            # path instead enforces that ids come from search results).
            if not args.asset_id:
                rbx.error("--insert-asset-once requires --asset-id <id>")
                return 2
            if args.position and args.reference_path:
                rbx.error("--position and --reference-path may not both be given")
                return 2
            if args.plan_slot and (args.position or args.reference_path):
                rbx.error("--plan-slot already fixes the position; it may not be "
                          "combined with --position or --reference-path")
                return 2
            position = None
            if args.position:
                try:
                    position = json.loads(args.position)
                except ValueError:
                    rbx.error('--position must be valid JSON, e.g. {"x": 0, "y": 5, "z": 0}')
                    return 2
                if not isinstance(position, dict):
                    rbx.error("--position must be a JSON object with numeric x, y, z")
                    return 2
            if not wait_for_plugin(rbx, args.timeout):
                return 2
            rbx.remember_manual_asset(args.asset_id)
            rbx.log(
                "insert_asset: accepting --asset-id {0!r} provided directly on "
                "the command line (the Agent path requires ids from "
                "asset_search / recommend_assets)".format(args.asset_id)
            )
            return 0 if rbx.insert_asset(
                args.asset_id, parent_path=args.parent_path, position=position,
                reference_path=args.reference_path, plan_slot=args.plan_slot,
                timeout=args.request_timeout,
            ) else 4
        if not getattr(args, "no_tui", False) and hasattr(sys.stdin, "isatty") and sys.stdin.isatty():
            try:
                from tui import run_tui
            except ImportError:
                try:
                    from cli.tui import run_tui
                except ImportError:
                    run_tui = None
            if run_tui is None or not run_tui(rbx):
                repl(rbx, console)
        else:
            repl(rbx, console)
    finally:
        rbx.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
