#!/usr/bin/env python3
"""Unit tests for the RBXForge Autonomous Scene Orchestration Engine (Phase 12B).

Tests pipeline execution, state passing across stages, recovery policies,
automated rollback, and end-to-end autonomous scene workflows. Standard library only.
"""

import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CLI_DIR = os.path.join(ROOT, "cli")
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
if CLI_DIR not in sys.path:
    sys.path.insert(0, CLI_DIR)

import orchestration as orch


class MockRBXClient:
    """Mock RBX client recording tool calls and returning scripted responses."""

    def __init__(self, responses=None):
        self.responses = dict(responses) if responses is not None else {}
        self.executed: list = []

    def execute_tool(self, tool_name: str, params: dict, timeout: float = 10.0):
        self.executed.append((tool_name, dict(params)))
        if tool_name in self.responses:
            resp = self.responses[tool_name]
            if callable(resp):
                return resp(params)
            return resp
        return {"ok": True, "result": {}}


class TestOrchestrationStepAndPipelineExecution(unittest.TestCase):
    """Phase 12B: Test basic step definition and pipeline execution."""

    def test_step_defaults_and_serialization(self):
        step = orch.OrchestrationStep(
            name="test_step",
            tool="inspect_hierarchy",
            arguments={"depth": 2},
            recovery_policy=orch.RecoveryPolicy.ABORT,
            required=True,
            description="Inspect the scene",
        )
        d = step.to_dict()
        self.assertEqual(d["name"], "test_step")
        self.assertEqual(d["tool"], "inspect_hierarchy")
        self.assertEqual(d["arguments"]["depth"], 2)
        self.assertEqual(d["recovery_policy"], "abort")
        self.assertEqual(d["status"], "pending")

    def test_pipeline_sequential_execution_success(self):
        pipeline = orch.OrchestrationPipeline("SimplePipeline")
        pipeline.add_step("step1", "inspect_hierarchy", {"depth": 1})
        pipeline.add_step("step2", "lint_project", {"target_path": "Workspace"})

        mock_rbx = MockRBXClient({
            "inspect_hierarchy": {"ok": True, "result": {"instances_count": 5}},
            "lint_project": {"ok": True, "result": {"issues_count": 0}},
        })
        runner = orch.OrchestrationRunner(mock_rbx)
        summary = runner.run_pipeline(pipeline)

        self.assertTrue(summary["ok"])
        self.assertEqual(summary["total_steps"], 2)
        self.assertEqual(summary["completed_count"], 2)
        self.assertEqual(summary["failed_count"], 0)
        self.assertEqual(len(mock_rbx.executed), 2)
        self.assertEqual(mock_rbx.executed[0][0], "inspect_hierarchy")
        self.assertEqual(mock_rbx.executed[1][0], "lint_project")


class TestOrchestrationContextStateSharing(unittest.TestCase):
    """Phase 12B: Test state interpolation and cross-stage parameter forwarding."""

    def test_context_recording_and_variable_interpolation(self):
        context = orch.OrchestrationContext({"global_target": "Workspace.Village"})
        context.record_step_result("build_stage", {
            "created_path": "Workspace.Village.Arena",
            "part_count": 4,
        })

        raw_args = {
            "target": "${global_target}",
            "inspect_target": "${build_stage.created_path}",
            "static_flag": True,
        }
        interpolated = context.interpolate_arguments(raw_args)

        self.assertEqual(interpolated["target"], "Workspace.Village")
        self.assertEqual(interpolated["inspect_target"], "Workspace.Village.Arena")
        self.assertEqual(interpolated["static_flag"], True)

    def test_pipeline_cross_stage_argument_piping(self):
        pipeline = orch.OrchestrationPipeline("PipingTest")
        pipeline.add_step("create_folder_step", "create_folder", {"name": "Arena"})
        pipeline.add_step(
            "lint_step",
            "lint_project",
            {"target_path": "${create_folder_step.created_path}"},
        )

        mock_rbx = MockRBXClient({
            "create_folder": {"ok": True, "created_path": "Workspace.Arena"},
            "lint_project": {"ok": True, "result": {"issues_count": 0}},
        })
        runner = orch.OrchestrationRunner(mock_rbx)
        summary = runner.run_pipeline(pipeline)

        self.assertTrue(summary["ok"])
        self.assertEqual(mock_rbx.executed[1][0], "lint_project")
        self.assertEqual(mock_rbx.executed[1][1]["target_path"], "Workspace.Arena")


class TestOrchestrationRecoveryAndRollback(unittest.TestCase):
    """Phase 12B: Test failure recovery policies and automated rollback coordinator."""

    def test_abort_policy_halts_and_skips_remaining(self):
        pipeline = orch.OrchestrationPipeline("AbortTest")
        pipeline.add_step("s1", "create_part", {"position": {"x": 0, "y": 0, "z": 0}})
        pipeline.add_step("s2", "failing_tool", {}, recovery_policy=orch.RecoveryPolicy.ABORT)
        pipeline.add_step("s3", "lint_project", {})

        mock_rbx = MockRBXClient({
            "create_part": {"ok": True},
            "failing_tool": {"ok": False, "error": {"message": "Simulated error"}},
        })
        runner = orch.OrchestrationRunner(mock_rbx)
        summary = runner.run_pipeline(pipeline)

        self.assertFalse(summary["ok"])
        self.assertEqual(summary["completed_count"], 1)
        self.assertEqual(summary["failed_count"], 1)
        self.assertEqual(summary["skipped_count"], 1)
        self.assertEqual(pipeline.steps[2].status, orch.StepStatus.SKIPPED)

    def test_ignore_policy_continues_pipeline(self):
        pipeline = orch.OrchestrationPipeline("IgnoreTest")
        pipeline.add_step("s1", "failing_warning_tool", {}, recovery_policy=orch.RecoveryPolicy.IGNORE)
        pipeline.add_step("s2", "lint_project", {})

        mock_rbx = MockRBXClient({
            "failing_warning_tool": {"ok": False, "error": {"message": "Non-critical error"}},
            "lint_project": {"ok": True},
        })
        runner = orch.OrchestrationRunner(mock_rbx)
        summary = runner.run_pipeline(pipeline)

        # Pipeline completes with overall_ok=True because failing step was not required/ignored
        self.assertEqual(pipeline.steps[1].status, orch.StepStatus.COMPLETED)

    def test_rollback_policy_triggers_history_undo(self):
        pipeline = orch.OrchestrationPipeline("RollbackTest")
        pipeline.add_step("mutate1", "create_part", {"name": "Part1"})
        pipeline.add_step("mutate2", "create_part", {"name": "Part2"})
        pipeline.add_step("fail_step", "invalid_op", {}, recovery_policy=orch.RecoveryPolicy.ROLLBACK)

        mock_rbx = MockRBXClient({
            "create_part": {"ok": True},
            "invalid_op": {"ok": False, "error": {"message": "Fatal syntax"}},
            "history_undo": {"ok": True, "result": {"undone": True}},
        })
        runner = orch.OrchestrationRunner(mock_rbx)
        summary = runner.run_pipeline(pipeline)

        self.assertFalse(summary["ok"])
        # Both mutate1 and mutate2 should be rolled back via history_undo
        undo_calls = [c for c in mock_rbx.executed if c[0] == "history_undo"]
        self.assertEqual(len(undo_calls), 2)
        self.assertEqual(pipeline.steps[0].status, orch.StepStatus.ROLLED_BACK)
        self.assertEqual(pipeline.steps[1].status, orch.StepStatus.ROLLED_BACK)


class TestStandardSceneLifecyclePipeline(unittest.TestCase):
    """Phase 12B: Test the standard end-to-end autonomous scene lifecycle pipeline."""

    def test_standard_scene_pipeline_execution(self):
        pipeline = orch.create_standard_scene_lifecycle_pipeline(
            target_path="Workspace.Market",
            build_goal="build market stalls with lantern posts",
            package_output="market.json",
        )
        self.assertEqual(len(pipeline.steps), 6)
        step_names = [s.name for s in pipeline.steps]
        self.assertEqual(step_names, [
            "inspect_stage",
            "plan_stage",
            "lint_stage",
            "repair_stage",
            "profile_stage",
            "package_stage",
        ])

        mock_rbx = MockRBXClient({
            "inspect_hierarchy": {"ok": True, "result": {"instances_count": 8}},
            "plan_scene": {"ok": True, "result": {"plan_count": 4}},
            "lint_project": {"ok": True, "result": {"issues_count": 1}},
            "repair_scene": {"ok": True, "result": {"repaired_count": 1}},
            "profile_scene": {"ok": True, "result": {"draw_calls": 42}},
            "bundle_assets": {"ok": True, "result": {"item_count": 4, "integrity_hash": "abcdef"}},
        })

        runner = orch.OrchestrationRunner(mock_rbx)
        summary = runner.run_pipeline(pipeline)

        self.assertTrue(summary["ok"])
        self.assertEqual(summary["total_steps"], 6)
        self.assertEqual(summary["completed_count"], 6)
        self.assertEqual(summary["failed_count"], 0)
        self.assertEqual(len(mock_rbx.executed), 6)


if __name__ == "__main__":
    unittest.main()
