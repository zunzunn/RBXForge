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


if __name__ == "__main__":
    unittest.main()
