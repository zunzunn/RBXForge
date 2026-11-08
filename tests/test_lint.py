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


def main():
    suite = unittest.TestLoader().loadTestsFromTestCase(TestScriptLinting)
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    if not result.wasSuccessful():
        sys.exit(1)
    print("OK  Script linting unit tests passed.")


if __name__ == "__main__":
    main()
