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

    def get_lock(self, target_path: str) -> Optional[OperationalLock]:
        norm_path = target_path.strip()
        lock = self._locks.get(norm_path)
        if lock and lock.is_expired():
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

