#!/usr/bin/env python3
"""Phase 10C tests: Automated Place Repair & Diagnostics.

Unit tests for cli/scene_repair.py: floating part auto-anchoring,
dangling PrimaryPart resolution, naming defect sanitization, orphan pruning,
and lighting shadow optimization.
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

import cli.scene_repair as repair


class TestAnchorAndPrimaryPartRepairs(unittest.TestCase):
    """Verify anchoring and PrimaryPart repair algorithms."""

    def test_anchor_floating_parts(self):
        nodes = [
            {"className": "Part", "name": "GroundPart", "anchored": False, "position": {"x": 0, "y": 0, "z": 0}},
            {"className": "Part", "name": "FloatingPart", "anchored": False, "position": {"x": 0, "y": 15, "z": 0}},
            {"className": "Part", "name": "AlreadyAnchored", "anchored": True, "position": {"x": 0, "y": 20, "z": 0}},
        ]
        actions = repair.repair_anchor_floating_parts(nodes, dry_run=False)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].rule_id, "anchor-floating")
        self.assertEqual(actions[0].target_path, "FloatingPart")
        self.assertTrue(nodes[1]["anchored"])
        self.assertFalse(nodes[0]["anchored"])

    def test_fix_dangling_primaryparts(self):
        model = {
            "className": "Model",
            "name": "Car",
            "primary_part": "NonExistentPart",
            "children": [
                {"className": "Part", "name": "Chassis"},
                {"className": "Part", "name": "Wheel"},
            ],
        }
        actions = repair.repair_dangling_primaryparts([model], dry_run=False)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].rule_id, "fix-primarypart")
        self.assertEqual(actions[0].new_value, "Chassis")
        self.assertEqual(model["primary_part"], "Chassis")


if __name__ == "__main__":
    unittest.main()
