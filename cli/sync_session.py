"""Phase 11B: Live Sync & Collaboration Protocol Engine.

Coordinates multi-client and multi-agent scene synchronization with
operational locking, vector clocks, change diffing, and collision detection.
"""

import time
from typing import Any, Dict, List, Optional, Set


class OperationalLock:
    """Represents an active exclusive lock on an instance hierarchy path."""

    def __init__(
        self,
        target_path: str,
        owner_id: str,
        ttl_seconds: float = 30.0,
        acquired_at: Optional[float] = None,
    ):
        self.target_path = str(target_path)
        self.owner_id = str(owner_id)
        self.ttl_seconds = float(ttl_seconds)
        self.acquired_at = acquired_at if acquired_at is not None else time.time()

    @property
    def expires_at(self) -> float:
        return self.acquired_at + self.ttl_seconds

    def is_expired(self, current_time: Optional[float] = None) -> bool:
        now = current_time if current_time is not None else time.time()
        return now >= self.expires_at

    def to_dict(self) -> Dict[str, Any]:
        return {
            "target_path": self.target_path,
            "owner_id": self.owner_id,
            "ttl_seconds": self.ttl_seconds,
            "acquired_at": self.acquired_at,
            "expires_at": self.expires_at,
        }


class LockManager:
    """Manages acquisition, refresh, and release of operational locks."""

    def __init__(self, default_ttl: float = 30.0):
        self.default_ttl = default_ttl
        self._locks: Dict[str, OperationalLock] = {}

    def prune_expired(self, current_time: Optional[float] = None) -> int:
        now = current_time if current_time is not None else time.time()
        expired_paths = [path for path, lock in self._locks.items() if lock.is_expired(now)]
        for path in expired_paths:
            del self._locks[path]
        return len(expired_paths)

    def acquire(
        self,
        target_path: str,
        owner_id: str,
        ttl_seconds: Optional[float] = None,
        current_time: Optional[float] = None,
    ) -> bool:
        self.prune_expired(current_time)
        norm_path = target_path.strip()
        existing = self._locks.get(norm_path)
        if existing and not existing.is_expired(current_time):
            if existing.owner_id == owner_id:
                # Re-entrant refresh
                existing.acquired_at = current_time if current_time is not None else time.time()
                return True
            return False

        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl
        self._locks[norm_path] = OperationalLock(
            target_path=norm_path,
            owner_id=owner_id,
            ttl_seconds=ttl,
            acquired_at=current_time,
        )
        return True

    def release(self, target_path: str, owner_id: str) -> bool:
        norm_path = target_path.strip()
        existing = self._locks.get(norm_path)
        if not existing:
            return False
        if existing.owner_id != owner_id:
            return False
        del self._locks[norm_path]
        return True

    def is_locked(self, target_path: str, current_time: Optional[float] = None) -> bool:
        self.prune_expired(current_time)
        norm_path = target_path.strip()
        existing = self._locks.get(norm_path)
        return existing is not None and not existing.is_expired(current_time)

    def get_lock(self, target_path: str, current_time: Optional[float] = None) -> Optional[OperationalLock]:
        norm_path = target_path.strip()
        lock = self._locks.get(norm_path)
        if lock and lock.is_expired(current_time):
            del self._locks[norm_path]
            return None
        return lock

    def list_locks(self) -> List[Dict[str, Any]]:
        self.prune_expired()
        return [lock.to_dict() for lock in self._locks.values()]


class VectorClock:
    """Tracks causality and sequence ordering across multiple collaboration clients."""

    def __init__(self, clock_dict: Optional[Dict[str, int]] = None):
        self._clock: Dict[str, int] = dict(clock_dict or {})

    def get(self, client_id: str) -> int:
        return self._clock.get(client_id, 0)

    def increment(self, client_id: str) -> int:
        seq = self._clock.get(client_id, 0) + 1
        self._clock[client_id] = seq
        return seq

    def update(self, other: Any) -> None:
        other_dict = other.to_dict() if isinstance(other, VectorClock) else dict(other or {})
        for k, v in other_dict.items():
            current = self._clock.get(k, 0)
            if v > current:
                self._clock[k] = v

    def dominates(self, other: "VectorClock") -> bool:
        """Return True if self dominates other (self >= other everywhere and > somewhere)."""
        greater = False
        all_keys = set(self._clock.keys()) | set(other._clock.keys())
        for k in all_keys:
            v_self = self._clock.get(k, 0)
            v_other = other._clock.get(k, 0)
            if v_self < v_other:
                return False
            if v_self > v_other:
                greater = True
        return greater

    def is_concurrent(self, other: "VectorClock") -> bool:
        """Return True if neither clock dominates the other."""
        return not self.dominates(other) and not other.dominates(self) and self._clock != other._clock

    def to_dict(self) -> Dict[str, int]:
        return dict(self._clock)


class ChangeDelta:
    """Represents a discrete mutation delta between scene states."""

    def __init__(
        self,
        action: str,
        path: str,
        property_name: Optional[str] = None,
        old_value: Any = None,
        new_value: Any = None,
        client_id: str = "local",
        seq: int = 1,
    ):
        self.action = str(action)
        self.path = str(path)
        self.property_name = property_name
        self.old_value = old_value
        self.new_value = new_value
        self.client_id = str(client_id)
        self.seq = int(seq)

    def to_dict(self) -> Dict[str, Any]:
        d: Dict[str, Any] = {
            "action": self.action,
            "path": self.path,
            "client_id": self.client_id,
            "seq": self.seq,
        }
        if self.property_name is not None:
            d["property"] = self.property_name
            d["old_value"] = self.old_value
            d["new_value"] = self.new_value
        elif self.action == "create":
            d["instance"] = self.new_value
        elif self.action == "delete":
            d["instance"] = self.old_value
        return d


def flatten_scene_nodes(nodes: Any) -> Dict[str, Dict[str, Any]]:
    """Convert nested or list node hierarchy into a path-indexed dictionary."""
    result: Dict[str, Dict[str, Any]] = {}

    def recurse(node: Any, parent_path: str = ""):
        if not isinstance(node, dict):
            return
        name = str(node.get("name") or "Instance")
        path = str(node.get("path") or (f"{parent_path}/{name}" if parent_path else name))
        clean_node = dict(node)
        clean_node["path"] = path
        result[path] = clean_node
        children = node.get("children") or []
        if isinstance(children, list):
            for c in children:
                recurse(c, path)

    if isinstance(nodes, dict):
        if "tree" in nodes and isinstance(nodes["tree"], list):
            for root in nodes["tree"]:
                recurse(root)
        elif all(isinstance(v, dict) for v in nodes.values()) and not any(k in ("name", "className", "class") for k in nodes.keys()):
            for p, n in nodes.items():
                node_copy = dict(n)
                if "path" not in node_copy:
                    node_copy["path"] = p
                recurse(node_copy)
        else:
            recurse(nodes)
    elif isinstance(nodes, list):
        for item in nodes:
            recurse(item)

    return result


def compute_scene_diff(
    base_nodes: Any,
    current_nodes: Any,
    client_id: str = "local",
    seq: int = 1,
) -> List[ChangeDelta]:
    """Calculate the list of ChangeDeltas between base and current scene snapshots."""
    base_map = flatten_scene_nodes(base_nodes)
    curr_map = flatten_scene_nodes(current_nodes)

    deltas: List[ChangeDelta] = []

    # 1. New instances (in curr but not in base)
    for path, curr_inst in curr_map.items():
        if path not in base_map:
            deltas.append(ChangeDelta(
                action="create",
                path=path,
                new_value=curr_inst,
                client_id=client_id,
                seq=seq,
            ))
        else:
            # 2. Modified instances
            base_inst = base_map[path]
            base_props = base_inst.get("properties") or {}
            curr_props = curr_inst.get("properties") or {}
            all_prop_keys = set(base_props.keys()) | set(curr_props.keys())
            for pk in sorted(all_prop_keys):
                old_val = base_props.get(pk)
                new_val = curr_props.get(pk)
                if old_val != new_val:
                    deltas.append(ChangeDelta(
                        action="update",
                        path=path,
                        property_name=pk,
                        old_value=old_val,
                        new_value=new_val,
                        client_id=client_id,
                        seq=seq,
                    ))

    # 3. Deleted instances (in base but not in curr)
    for path, base_inst in base_map.items():
        if path not in curr_map:
            deltas.append(ChangeDelta(
                action="delete",
                path=path,
                old_value=base_inst,
                client_id=client_id,
                seq=seq,
            ))

    return deltas


def detect_collisions(
    local_deltas: List[ChangeDelta],
    remote_deltas: List[ChangeDelta],
) -> List[Dict[str, Any]]:
    """Identify conflicting operations affecting identical instance targets."""
    collisions = []
    # Index remote deltas by (path, property)
    remote_index: Dict[str, List[ChangeDelta]] = {}
    for rd in remote_deltas:
        key = f"{rd.path}::{rd.property_name or '*'}"
        remote_index.setdefault(key, []).append(rd)

    for ld in local_deltas:
        prop_key = f"{ld.path}::{ld.property_name or '*'}"
        wildcard_key = f"{ld.path}::*"

        candidates = remote_index.get(prop_key, [])
        if wildcard_key != prop_key:
            candidates.extend(remote_index.get(wildcard_key, []))

        for cand in candidates:
            # Check if conflicting (e.g. different new values on same property, or modify vs delete)
            if ld.action == cand.action and ld.property_name == cand.property_name:
                if ld.new_value != cand.new_value:
                    collisions.append({
                        "path": ld.path,
                        "property": ld.property_name,
                        "local": ld,
                        "remote": cand,
                        "type": "property_conflict",
                    })
            elif (ld.action == "delete" and cand.action in ("update", "create")) or (
                cand.action == "delete" and ld.action in ("update", "create")
            ):
                collisions.append({
                    "path": ld.path,
                    "property": ld.property_name,
                    "local": ld,
                    "remote": cand,
                    "type": "delete_modify_conflict",
                })

    return collisions


def resolve_collisions(
    collisions: List[Dict[str, Any]],
    strategy: str = "last_write_wins",
) -> List[ChangeDelta]:
    """Resolve detected collisions and return the winning ChangeDeltas."""
    strat = strategy.lower().strip()
    resolved: List[ChangeDelta] = []

    for col in collisions:
        local_d = col["local"]
        remote_d = col["remote"]

        if strat == "local_wins":
            resolved.append(local_d)
        elif strat == "remote_wins":
            resolved.append(remote_d)
        else:  # default last_write_wins
            if local_d.seq > remote_d.seq:
                resolved.append(local_d)
            elif remote_d.seq > local_d.seq:
                resolved.append(remote_d)
            else:
                # Deterministic tie break on client_id
                resolved.append(local_d if local_d.client_id >= remote_d.client_id else remote_d)

    return resolved


class SyncSession:
    """Coordinates collaboration sessions, change diffs, locks, and vector sequence updates."""

    def __init__(self, client_id: str = "agent-1", default_ttl: float = 30.0):
        self.client_id = str(client_id)
        self.lock_manager = LockManager(default_ttl=default_ttl)
        self.clock = VectorClock()
        self.last_snapshot: Dict[str, Dict[str, Any]] = {}

    def set_snapshot(self, snapshot: Any) -> None:
        self.last_snapshot = flatten_scene_nodes(snapshot)

    def sync(
        self,
        current_snapshot: Any,
        remote_deltas_raw: Optional[List[Dict[str, Any]]] = None,
        conflict_strategy: str = "last_write_wins",
    ) -> Dict[str, Any]:
        """Perform a synchronization cycle against the latest scene snapshot."""
        seq = self.clock.increment(self.client_id)
        local_deltas = compute_scene_diff(self.last_snapshot, current_snapshot, client_id=self.client_id, seq=seq)

        remote_deltas: List[ChangeDelta] = []
        if remote_deltas_raw:
            for rd in remote_deltas_raw:
                remote_deltas.append(ChangeDelta(
                    action=rd.get("action", "update"),
                    path=rd.get("path", ""),
                    property_name=rd.get("property"),
                    old_value=rd.get("old_value"),
                    new_value=rd.get("new_value", rd.get("instance")),
                    client_id=rd.get("client_id", "remote"),
                    seq=int(rd.get("seq", 1)),
                ))

        collisions = detect_collisions(local_deltas, remote_deltas)
        winning_deltas = resolve_collisions(collisions, strategy=conflict_strategy)

        # Update last snapshot to current
        self.last_snapshot = flatten_scene_nodes(current_snapshot)

        return {
            "ok": True,
            "client_id": self.client_id,
            "seq": seq,
            "local_deltas_count": len(local_deltas),
            "remote_deltas_count": len(remote_deltas),
            "collisions_count": len(collisions),
            "local_deltas": [ld.to_dict() for ld in local_deltas],
            "resolved_deltas": [wd.to_dict() for wd in winning_deltas],
            "clock": self.clock.to_dict(),
        }




