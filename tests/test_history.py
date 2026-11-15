"""Phase 9C tests: Session History and Differential State Tracking.

Exercises ``cli/session_history.py`` transaction recording, stack bounding,
undo/redo differential transitions, and history serialization.
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from cli.session_history import SessionHistory, HistoryEntry


class TestSessionHistory(unittest.TestCase):
    def test_record_and_get_history(self):
        history = SessionHistory(max_entries=10)
        self.assertFalse(history.can_undo())
        self.assertFalse(history.can_redo())

        entry1 = history.record(
            "create_part",
            "Workspace/Part1",
            previous_state=None,
            new_state={"size": {"x": 4, "y": 1, "z": 2}},
            description="created initial floor part",
        )
        self.assertIsNotNone(entry1)
        self.assertTrue(history.can_undo())
        self.assertFalse(history.can_redo())
        self.assertEqual(history.total_records, 1)

        entry2 = history.record(
            "modify_instance",
            "Workspace/Part1",
            previous_state={"size": {"x": 4, "y": 1, "z": 2}},
            new_state={"size": {"x": 8, "y": 1, "z": 4}},
            description="expanded floor part",
        )
        self.assertEqual(history.total_records, 2)

        records = history.get_history(limit=5)
        self.assertEqual(len(records), 2)
        # Newest record first
        self.assertEqual(records[0]["action"], "modify_instance")
        self.assertEqual(records[1]["action"], "create_part")
        self.assertEqual(records[0]["target_path"], "Workspace/Part1")

    def test_undo_and_redo_cycle(self):
        history = SessionHistory(max_entries=10)
        history.record("create_part", "Workspace/Part1", new_state={"name": "Part1"})
        history.record("create_part", "Workspace/Part2", new_state={"name": "Part2"})

        self.assertTrue(history.can_undo())
        undone = history.undo()
        self.assertEqual(undone.target_path, "Workspace/Part2")
        self.assertTrue(history.can_redo())
        self.assertEqual(history.total_records, 1)

        redone = history.redo()
        self.assertEqual(redone.target_path, "Workspace/Part2")
        self.assertFalse(history.can_redo())
        self.assertEqual(history.total_records, 2)

    def test_record_clears_redo_stack(self):
        history = SessionHistory(max_entries=10)
        history.record("create_part", "Workspace/Part1")
        history.undo()
        self.assertTrue(history.can_redo())

        # A new action should discard redo history
        history.record("create_part", "Workspace/Part3")
        self.assertFalse(history.can_redo())
        self.assertEqual(history.total_records, 1)
        self.assertEqual(history.get_history()[0]["target_path"], "Workspace/Part3")

    def test_bounding_max_entries(self):
        history = SessionHistory(max_entries=5)
        for i in range(10):
            history.record("create_part", f"Workspace/Part_{i}")

        self.assertEqual(history.total_records, 5)
        records = history.get_history(limit=10)
        self.assertEqual(len(records), 5)
        self.assertEqual(records[0]["target_path"], "Workspace/Part_9")
        self.assertEqual(records[-1]["target_path"], "Workspace/Part_5")

    def test_empty_record_rejection(self):
        history = SessionHistory(max_entries=5)
        self.assertIsNone(history.record("", "Workspace/Part"))
        self.assertIsNone(history.record("create_part", ""))
        self.assertEqual(history.total_records, 0)

    def test_repair_scene_history_recording(self):
        history = SessionHistory(max_entries=10)
        entry = history.record(
            action="repair_scene",
            target_path="Workspace/FloatingPart",
            previous_state={"anchored": False},
            new_state={"anchored": True},
            description="Auto-repaired unanchored floating part",
        )
        self.assertIsNotNone(entry)
        self.assertEqual(entry.action, "repair_scene")
        self.assertEqual(entry.target_path, "Workspace/FloatingPart")
        self.assertEqual(entry.previous_state, {"anchored": False})
        self.assertEqual(entry.new_state, {"anchored": True})
        self.assertTrue(history.can_undo())
        self.assertEqual(history.total_records, 1)

        entries = history.get_history(limit=5)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["action"], "repair_scene")
        self.assertEqual(entries[0]["target_path"], "Workspace/FloatingPart")

    def test_repair_scene_undo_and_redo_cycle(self):
        history = SessionHistory(max_entries=10)
        history.record(
            action="repair_scene",
            target_path="Workspace/FloatingPart",
            previous_state={"anchored": False},
            new_state={"anchored": True},
            description="Auto-repaired unanchored floating part",
        )
        self.assertTrue(history.can_undo())
        undone = history.undo()
        self.assertIsNotNone(undone)
        self.assertEqual(undone.action, "repair_scene")
        self.assertEqual(undone.previous_state, {"anchored": False})
        self.assertTrue(history.can_redo())

        redone = history.redo()
        self.assertIsNotNone(redone)
        self.assertEqual(redone.action, "repair_scene")
        self.assertEqual(redone.new_state, {"anchored": True})
        self.assertTrue(history.can_undo())
        self.assertFalse(history.can_redo())

    def test_clear(self):
        history = SessionHistory(max_entries=5)
        history.record("create_part", "Workspace/Part1")
        history.undo()
        self.assertTrue(history.can_redo())
        history.clear()
        self.assertFalse(history.can_undo())
        self.assertFalse(history.can_redo())
        self.assertEqual(history.total_records, 0)


def main():
    suite = unittest.TestLoader().loadTestsFromTestCase(TestSessionHistory)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("OK  SessionHistory unit test suite passed.")


if __name__ == "__main__":
    main()
