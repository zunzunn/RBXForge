"""Phase 9C: Session History and Differential State Tracking.

Maintains an in-memory, bounded transaction log of all scene modifications
performed during an active RBXForge session. Enables differential undo/redo
tracking, audit summaries, and agent introspection over recent mutations.
"""

import time


class HistoryEntry:
    """Represents a single recorded scene mutation action."""

    def __init__(self, action, target_path, previous_state=None, new_state=None, description=""):
        self.action = str(action or "").strip()
        self.target_path = str(target_path or "").strip()
        self.previous_state = dict(previous_state) if isinstance(previous_state, dict) else previous_state
        self.new_state = dict(new_state) if isinstance(new_state, dict) else new_state
        self.description = str(description or "").strip()
        self.timestamp = time.time()

    def to_dict(self):
        return {
            "action": self.action,
            "target_path": self.target_path,
            "previous_state": self.previous_state,
            "new_state": self.new_state,
            "description": self.description,
            "timestamp": self.timestamp,
        }

    def __repr__(self):
        return "<HistoryEntry action={0!r} path={1!r}>".format(self.action, self.target_path)


class SessionHistory:
    """Bounded, bi-directional transaction stack for scene mutations."""

    def __init__(self, max_entries=50):
        self.max_entries = max(5, int(max_entries or 50))
        self._undo_stack = []
        self._redo_stack = []

    def record(self, action, target_path, previous_state=None, new_state=None, description=""):
        """Record a new mutating action onto the undo stack and clear redo."""
        if not action or not target_path:
            return None
        entry = HistoryEntry(
            action=action,
            target_path=target_path,
            previous_state=previous_state,
            new_state=new_state,
            description=description,
        )
        self._undo_stack.append(entry)
        if len(self._undo_stack) > self.max_entries:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        return entry

    def can_undo(self):
        return len(self._undo_stack) > 0

    def can_redo(self):
        return len(self._redo_stack) > 0

    def undo(self):
        """Pop the most recent entry from undo stack to redo stack."""
        if not self.can_undo():
            return None
        entry = self._undo_stack.pop()
        self._redo_stack.append(entry)
        return entry

    def redo(self):
        """Pop the most recent undone entry from redo stack to undo stack."""
        if not self.can_redo():
            return None
        entry = self._redo_stack.pop()
        self._undo_stack.append(entry)
        return entry

    def get_history(self, limit=10):
        """Return the most recent recorded actions up to ``limit`` (newest first)."""
        limit = max(1, min(int(limit or 10), self.max_entries))
        return [entry.to_dict() for entry in reversed(self._undo_stack[-limit:])]

    def clear(self):
        """Clear both undo and redo stacks."""
        self._undo_stack.clear()
        self._redo_stack.clear()

    @property
    def total_records(self):
        return len(self._undo_stack)
