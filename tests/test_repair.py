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


class TestNamingAndOrphanRepairs(unittest.TestCase):
    """Verify name sanitization and orphan pruning repairs."""

    def test_sanitize_whitespace_names(self):
        nodes = [
            {"className": "Part", "name": "   Door   "},
            {"className": "Script", "name": "   "},
            {"className": "Model", "name": "CleanModel"},
        ]
        actions = repair.repair_sanitize_instance_names(nodes, dry_run=False)
        self.assertEqual(len(actions), 2)
        self.assertEqual(nodes[0]["name"], "Door")
        self.assertEqual(nodes[1]["name"], "Script")
        self.assertEqual(nodes[2]["name"], "CleanModel")

    def test_prune_orphaned_instances(self):
        nodes = [
            {"className": "Part", "name": "Orphan1", "parent": "nil"},
            {"className": "Part", "name": "ValidPart", "parent": "Workspace"},
        ]
        actions = repair.repair_prune_orphaned_instances(nodes, dry_run=False)
        self.assertEqual(len(actions), 1)
        self.assertEqual(actions[0].rule_id, "prune-orphans")
        self.assertTrue(nodes[0].get("pruned"))
        self.assertFalse(nodes[1].get("pruned"))


class TestDryRunAndLightingOptimization(unittest.TestCase):
    """Verify dry-run execution safety and lighting shadow optimization."""

    def test_dry_run_preview_does_not_mutate(self):
        nodes = [
            {"className": "Part", "name": "Floating", "anchored": False, "position": {"x": 0, "y": 10, "z": 0}},
        ]
        res = repair.repair_scene(nodes, dry_run=True)
        self.assertTrue(res["dry_run"])
        self.assertEqual(res["repaired_count"], 1)
        self.assertFalse(nodes[0]["anchored"])

    def test_optimize_lighting_shadows(self):
        lights = [
            {"className": "PointLight", "name": "Light{0}".format(i), "shadows": True}
            for i in range(20)
        ]
        actions = repair.repair_optimize_lighting_shadows(lights, max_shadow_lights=15, dry_run=False)
        self.assertEqual(len(actions), 5)
        disabled_count = sum(1 for l in lights if l.get("shadows") is False)
        self.assertEqual(disabled_count, 5)

    def test_repair_scene_full_healing_cycle(self):
        scene = [
            {
                "className": "Part",
                "name": "FloatingBox",
                "path": "Workspace/FloatingBox",
                "anchored": False,
                "position": {"y": 25},
            },
            {
                "className": "Model",
                "name": "DanglingModel",
                "path": "Workspace/DanglingModel",
                "primaryPart": "Workspace/MissingPart",
                "children": [
                    {"className": "Part", "name": "BaseChild", "path": "Workspace/DanglingModel/BaseChild"}
                ],
            },
            {
                "className": "Part",
                "name": "  Weird#Name  ",
                "path": "Workspace/Weird#Name",
                "anchored": True,
            },
        ]
        # 1. Dry run preview
        preview_report = repair.repair_scene(scene, dry_run=True)
        self.assertTrue(preview_report["dry_run"])
        self.assertGreater(preview_report["repaired_count"], 0)
        self.assertFalse(scene[0]["anchored"])
        self.assertEqual(scene[2]["name"], "  Weird#Name  ")

        # 2. Live execution
        exec_report = repair.repair_scene(scene, dry_run=False)
        self.assertFalse(exec_report["dry_run"])
        self.assertGreater(exec_report["repaired_count"], 0)
        self.assertTrue(scene[0]["anchored"])
        self.assertEqual(scene[1]["primaryPart"], "BaseChild")
        self.assertEqual(scene[2]["name"], "Weird#Name")


if __name__ == "__main__":
    unittest.main()
