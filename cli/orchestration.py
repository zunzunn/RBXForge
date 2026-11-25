"""Autonomous Scene Orchestration Engine for RBXForge (Phase 12B).

Chains inspect -> plan -> build -> lint -> repair -> profile -> package -> sync
into a unified, deterministic, reversible autonomous scene lifecycle pipeline.
Standard library only.
"""

from __future__ import annotations

import json
import time
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Set, Tuple


class StepStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"
    ROLLED_BACK = "rolled_back"


class RecoveryPolicy(str, Enum):
    ABORT = "abort"          # Stop pipeline and report failure
    ROLLBACK = "rollback"    # Trigger history_undo/checkpoint rollback then stop
    RETRY = "retry"          # Retry the step once
    IGNORE = "ignore"        # Log failure and continue to next stage


class OrchestrationStep:
    """A discrete step in an autonomous scene orchestration pipeline."""

    def __init__(
        self,
        name: str,
        tool: str,
        arguments: Optional[Dict[str, Any]] = None,
        recovery_policy: RecoveryPolicy = RecoveryPolicy.ABORT,
        required: bool = True,
        description: str = "",
    ):
        self.name = str(name)
        self.tool = str(tool)
        self.arguments = dict(arguments) if arguments is not None else {}
        self.recovery_policy = recovery_policy
        self.required = bool(required)
        self.description = str(description)
        self.status = StepStatus.PENDING
        self.result: Optional[Any] = None
        self.error: Optional[str] = None
        self.started_at: Optional[float] = None
        self.completed_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "tool": self.tool,
            "arguments": dict(self.arguments),
            "recovery_policy": self.recovery_policy.value,
            "required": self.required,
            "description": self.description,
            "status": self.status.value,
            "error": self.error,
            "duration": (
                (self.completed_at - self.started_at)
                if (self.started_at and self.completed_at)
                else None
            ),
        }


class OrchestrationPipeline:
    """Defines an ordered sequence of orchestration steps with lifecycle controls."""

    def __init__(self, name: str = "AutonomousScenePipeline"):
        self.name = str(name)
        self.steps: List[OrchestrationStep] = []
        self.created_at = time.time()

    def add_step(
        self,
        name: str,
        tool: str,
        arguments: Optional[Dict[str, Any]] = None,
        recovery_policy: RecoveryPolicy = RecoveryPolicy.ABORT,
        required: bool = True,
        description: str = "",
    ) -> OrchestrationStep:
        step = OrchestrationStep(
            name=name,
            tool=tool,
            arguments=arguments,
            recovery_policy=recovery_policy,
            required=required,
            description=description,
        )
        self.steps.append(step)
        return step


class OrchestrationContext:
    """Shared state context passed through pipeline stages with variable interpolation."""

    def __init__(self, initial_data: Optional[Dict[str, Any]] = None):
        self.data: Dict[str, Any] = dict(initial_data) if initial_data is not None else {}
        self.step_results: Dict[str, Any] = {}
        self.artifacts: List[Dict[str, Any]] = []

    def set(self, key: str, value: Any) -> None:
        self.data[key] = value

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    def record_step_result(self, step_name: str, result: Any) -> None:
        self.step_results[step_name] = result
        if isinstance(result, dict):
            for k, v in result.items():
                self.data[f"{step_name}.{k}"] = v

    def interpolate_arguments(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Interpolates ${key} or ${step.field} expressions into arguments."""
        interpolated = {}
        for k, v in args.items():
            if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
                token = v[2:-1].strip()
                val = self.data.get(token)
                interpolated[k] = val if val is not None else v
            else:
                interpolated[k] = v
        return interpolated


class OrchestrationRunner:
    """Executes orchestration pipelines against the tool registry with policy handling."""

    def __init__(self, rbx_client: Any):
        self.rbx = rbx_client
        self.history: List[Dict[str, Any]] = []

    def execute_step(
        self,
        step: OrchestrationStep,
        context: OrchestrationContext,
    ) -> bool:
        """Executes a single pipeline step and updates context."""
        step.status = StepStatus.RUNNING
        step.started_at = time.time()
        args = context.interpolate_arguments(step.arguments)

        try:
            res = self.rbx.execute_tool(step.tool, args)
        except Exception as ex:
            res = False
            step.error = str(ex)

        step.completed_at = time.time()

        if res and (not isinstance(res, dict) or res.get("ok", True)):
            step.status = StepStatus.COMPLETED
            step.result = res
            context.record_step_result(step.name, res)
            return True
        else:
            step.status = StepStatus.FAILED
            step.result = res
            if not step.error:
                step.error = (
                    res.get("error", {}).get("message", "Tool execution failed")
                    if isinstance(res, dict)
                    else "Tool returned failure"
                )
            return False

    def rollback(self, executed_steps: List[OrchestrationStep]) -> int:
        """Executes differential rollbacks for all mutating steps in reverse order."""
        rollback_count = 0
        for step in reversed(executed_steps):
            if step.status == StepStatus.COMPLETED and step.tool not in (
                "inspect_hierarchy", "find_instances", "inspect_instance",
                "lint_project", "profile_scene", "analyze_scene", "export_package", "bundle_assets",
            ):
                try:
                    res = self.rbx.execute_tool("history_undo", {})
                    if res:
                        step.status = StepStatus.ROLLED_BACK
                        rollback_count += 1
                except Exception:
                    pass
        return rollback_count

    def handle_step_failure(
        self,
        step: OrchestrationStep,
        executed_steps: List[OrchestrationStep],
        remaining_steps: List[OrchestrationStep],
        context: OrchestrationContext,
    ) -> bool:
        """Applies RecoveryPolicy when a step fails. Returns whether pipeline should continue."""
        if step.recovery_policy == RecoveryPolicy.RETRY:
            # Attempt one retry
            success = self.execute_step(step, context)
            if success:
                return True

        if step.recovery_policy == RecoveryPolicy.IGNORE:
            return True

        if step.recovery_policy == RecoveryPolicy.ROLLBACK:
            self.rollback(executed_steps)
            for rem in remaining_steps:
                rem.status = StepStatus.SKIPPED
            return False

        # Default ABORT
        for rem in remaining_steps:
            rem.status = StepStatus.SKIPPED
        return False

    def run_pipeline(
        self,
        pipeline: OrchestrationPipeline,
        context: Optional[OrchestrationContext] = None,
    ) -> Dict[str, Any]:
        """Executes full pipeline and returns comprehensive execution summary."""
        ctx = context or OrchestrationContext()
        executed_steps: List[OrchestrationStep] = []
        overall_ok = True
        start_time = time.time()

        for idx, step in enumerate(pipeline.steps):
            remaining_steps = pipeline.steps[idx + 1 :]
            success = self.execute_step(step, ctx)
            executed_steps.append(step)

            if not success:
                if step.required:
                    overall_ok = False
                    should_continue = self.handle_step_failure(
                        step, executed_steps, remaining_steps, ctx
                    )
                    if not should_continue:
                        break

        total_duration = time.time() - start_time
        summary = {
            "ok": overall_ok,
            "pipeline_name": pipeline.name,
            "total_steps": len(pipeline.steps),
            "executed_count": len(executed_steps),
            "completed_count": sum(1 for s in executed_steps if s.status == StepStatus.COMPLETED),
            "failed_count": sum(1 for s in executed_steps if s.status == StepStatus.FAILED),
            "skipped_count": sum(1 for s in pipeline.steps if s.status == StepStatus.SKIPPED),
            "duration": total_duration,
            "steps": [s.to_dict() for s in pipeline.steps],
            "context_keys": list(ctx.data.keys()),
        }
        return summary


def create_standard_scene_lifecycle_pipeline(
    target_path: str = "Workspace",
    build_goal: str = "village arena",
    package_output: Optional[str] = None,
) -> OrchestrationPipeline:
    """Creates standard 7-stage end-to-end autonomous scene orchestration pipeline."""
    pipeline = OrchestrationPipeline("StandardSceneLifecycle")

    pipeline.add_step(
        name="inspect_stage",
        tool="inspect_hierarchy",
        arguments={"depth": 2},
        recovery_policy=RecoveryPolicy.ABORT,
        description="Inspect existing scene hierarchy before modification",
    )
    pipeline.add_step(
        name="plan_stage",
        tool="plan_scene",
        arguments={"goal": build_goal},
        recovery_policy=RecoveryPolicy.ABORT,
        description="Generate deterministic spatial placement plan",
    )
    pipeline.add_step(
        name="lint_stage",
        tool="lint_project",
        arguments={"target_path": target_path},
        recovery_policy=RecoveryPolicy.IGNORE,
        description="Run static hygiene checks on scene instances",
    )
    pipeline.add_step(
        name="repair_stage",
        tool="repair_scene",
        arguments={"target_path": target_path, "dry_run": False},
        recovery_policy=RecoveryPolicy.IGNORE,
        description="Perform automated scene defect healing",
    )
    pipeline.add_step(
        name="profile_stage",
        tool="profile_scene",
        arguments={"target_path": target_path},
        recovery_policy=RecoveryPolicy.IGNORE,
        description="Verify performance budgets and draw call limits",
    )
    pkg_args: Dict[str, Any] = {"target_path": target_path, "name": "OrchestratedScene"}
    if package_output:
        pkg_args["output_file"] = package_output
    pipeline.add_step(
        name="package_stage",
        tool="bundle_assets",
        arguments=pkg_args,
        recovery_policy=RecoveryPolicy.ABORT,
        description="Package finalized scene hierarchy into an asset bundle",
    )
    return pipeline
