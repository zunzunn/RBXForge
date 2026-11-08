"""Phase 10A tests: Project Linting & Static Validation.

Tests Luau script anti-patterns, hierarchy sanity rules, naming convention checks,
and composite lint_project reporting.
"""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

from cli.project_linter import (
    check_deprecated_task_library,
    check_unyielding_loops,
    check_global_assignment_leaks,
    check_floating_unanchored_parts,
    check_hierarchy_references,
    check_naming_conventions,
    lint_project,
)


class TestScriptLinting(unittest.TestCase):
    def test_deprecated_task_calls(self):
        source = """
        -- Setup
        local part = Instance.new("Part")
        wait(1.5)
        spawn(function()
            delay(2.0, function()
                print("done")
            end)
        end)
        """
        issues = check_deprecated_task_library("ServerScriptService/Script1", source)
        self.assertEqual(len(issues), 3)
        rule_ids = {iss.rule_id for iss in issues}
        self.assertEqual(rule_ids, {"deprecated-task-api"})
        self.assertTrue(all(iss.severity == "warning" for iss in issues))
        suggestions = [iss.suggestion for iss in issues]
        self.assertIn("task.wait()", suggestions)
        self.assertIn("task.spawn()", suggestions)
        self.assertIn("task.delay()", suggestions)

    def test_clean_task_calls(self):
        source = """
        task.wait(1.0)
        task.spawn(function() end)
        task.delay(1.0, function() end)
        """
        issues = check_deprecated_task_library("ServerScriptService/Script2", source)
        self.assertEqual(len(issues), 0)

    def test_unyielding_loop_detection(self):
        bad_source = """
        while true do
            local x = 10
            x = x + 1
        end
        """
        issues = check_unyielding_loops("ServerScriptService/LoopScript", bad_source)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].rule_id, "unyielding-loop")
        self.assertEqual(issues[0].severity, "error")

        good_source = """
        while true do
            task.wait(0.1)
            print("heartbeat")
        end
        """
        clean_issues = check_unyielding_loops("ServerScriptService/GoodLoop", good_source)
        self.assertEqual(len(clean_issues), 0)

    def test_global_leak_detection(self):
        source = """
        local valid_var = 10
        leaked_var = 20
        game.Workspace.Part.Transparency = 0.5
        """
        issues = check_global_assignment_leaks("ServerScriptService/LeakScript", source)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].rule_id, "global-leak")
        self.assertIn("leaked_var", issues[0].message)


class TestHierarchyAndNamingLinting(unittest.TestCase):
    def test_floating_unanchored_parts(self):
        instances = [
            {"path": "Workspace/Floating", "class": "Part", "anchored": False, "position": {"x": 0, "y": 8.0, "z": 0}},
            {"path": "Workspace/Grounded", "class": "Part", "anchored": False, "position": {"x": 0, "y": 0.5, "z": 0}},
            {"path": "Workspace/AnchoredHigh", "class": "Part", "anchored": True, "position": {"x": 0, "y": 20.0, "z": 0}},
        ]
        issues = check_floating_unanchored_parts(instances)
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].rule_id, "unanchored-floating-part")
        self.assertEqual(issues[0].target_path, "Workspace/Floating")

    def test_orphaned_instances_and_primary_part(self):
        instances = [
            {"path": "Workspace/Orphan", "class": "Part", "parent": "Workspace/NonExistentModel"},
            {"path": "Workspace/ValidModel", "class": "Model", "primary_part": "Workspace/ValidModel/Head", "parent": "Workspace"},
            {"path": "Workspace/ValidModel/Head", "class": "Part", "parent": "Workspace/ValidModel"},
            {"path": "Workspace/BrokenModel", "class": "Model", "primary_part": "Workspace/OtherPlace/MissingPart", "parent": "Workspace"},
        ]
        issues = check_hierarchy_references(instances)
        self.assertEqual(len(issues), 2)
        rule_ids = {iss.rule_id for iss in issues}
        self.assertEqual(rule_ids, {"orphaned-instance", "dangling-primarypart"})

    def test_naming_conventions(self):
        instances = [
            {"path": "Workspace/Part ", "name": "Part ", "class": "Part"},
            {"path": "Workspace/Model", "name": "Model", "class": "Model", "child_count": 5},
            {"path": "Workspace/GoodShop", "name": "GoodShop", "class": "Model", "child_count": 5},
        ]
        issues = check_naming_conventions(instances)
        self.assertEqual(len(issues), 2)
        rule_ids = {iss.rule_id for iss in issues}
        self.assertEqual(rule_ids, {"naming-whitespace", "generic-instance-name"})


class TestCompositeLinting(unittest.TestCase):
    def test_lint_project_all_rules(self):
        instances = [
            {"path": "Workspace/Floating", "class": "Part", "anchored": False, "position": {"x": 0, "y": 8.0, "z": 0}},
            {"path": "Workspace/Part ", "name": "Part ", "class": "Part"},
        ]
        scripts = {
            "ServerScriptService/Loop": "while true do print('bad') end",
            "ServerScriptService/Wait": "wait(1)",
        }
        res = lint_project(instances=instances, scripts=scripts)
        self.assertFalse(res["valid"])
        self.assertEqual(res["error_count"], 1)  # unyielding loop is error
        self.assertEqual(res["warning_count"], 3)  # wait, floating, whitespace
        self.assertEqual(res["issue_count"], 4)

    def test_lint_project_rule_filtering(self):
        scripts = {
            "ServerScriptService/Loop": "while true do print('bad') end",
            "ServerScriptService/Wait": "wait(1)",
        }
        res = lint_project(scripts=scripts, enabled_rules=["deprecated-task-api"])
        self.assertTrue(res["valid"])  # only warning, no error
        self.assertEqual(res["issue_count"], 1)
        self.assertEqual(res["issues"][0]["rule_id"], "deprecated-task-api")

    def test_clean_project_passes(self):
        instances = [
            {"path": "Workspace/Baseplate", "class": "Part", "anchored": True, "position": {"x": 0, "y": 0, "z": 0}},
        ]
        scripts = {
            "ServerScriptService/Clean": "local x = 1\ntask.wait(x)",
        }
        res = lint_project(instances=instances, scripts=scripts)
        self.assertTrue(res["valid"])
        self.assertEqual(res["issue_count"], 0)
        self.assertEqual(res["issues"], [])


def main():
    loader = unittest.TestLoader()
    suite = unittest.TestSuite([
        loader.loadTestsFromTestCase(TestScriptLinting),
        loader.loadTestsFromTestCase(TestHierarchyAndNamingLinting),
        loader.loadTestsFromTestCase(TestCompositeLinting),
    ])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("OK  Script, hierarchy, naming, and composite linting unit tests passed.")


if __name__ == "__main__":
    main()
