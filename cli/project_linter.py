"""Phase 10A: Project Linting & Static Validation.

Provides pure Python, deterministic linting and static analysis for
Roblox Studio projects: hierarchy validation, property checks, and
Luau script anti-pattern detection.
"""

import re


class LintIssue:
    """Represents a single detected lint violation."""

    def __init__(self, rule_id, severity, target_path, message, suggestion=None, line=None):
        self.rule_id = str(rule_id or "").strip()
        self.severity = str(severity or "warning").strip().lower()  # "error", "warning", "info"
        self.target_path = str(target_path or "").strip()
        self.message = str(message or "").strip()
        self.suggestion = str(suggestion or "").strip() if suggestion else None
        self.line = int(line) if line is not None else None

    def to_dict(self):
        result = {
            "rule_id": self.rule_id,
            "severity": self.severity,
            "target_path": self.target_path,
            "message": self.message,
        }
        if self.suggestion:
            result["suggestion"] = self.suggestion
        if self.line is not None:
            result["line"] = self.line
        return result

    def __repr__(self):
        return "<LintIssue {0} [{1}] at {2}: {3}>".format(
            self.rule_id, self.severity, self.target_path, self.message
        )


def check_deprecated_task_library(script_path, source):
    """Detect deprecated global wait(), spawn(), and delay() calls in Luau source."""
    issues = []
    lines = (source or "").splitlines()
    deprecated_patterns = [
        (re.compile(r"(?<![\w\.])wait\s*\("), "wait() is deprecated", "task.wait()"),
        (re.compile(r"(?<![\w\.])spawn\s*\("), "spawn() is deprecated", "task.spawn()"),
        (re.compile(r"(?<![\w\.])delay\s*\("), "delay() is deprecated", "task.delay()"),
    ]
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        for pattern, msg, suggestion in deprecated_patterns:
            if pattern.search(line):
                issues.append(
                    LintIssue(
                        rule_id="deprecated-task-api",
                        severity="warning",
                        target_path=script_path,
                        message="{0}; use {1} instead".format(msg, suggestion),
                        suggestion=suggestion,
                        line=idx,
                    )
                )
    return issues


def check_unyielding_loops(script_path, source):
    """Detect while true do or repeat loops that contain no yielding calls."""
    issues = []
    # Simple block parser for loops
    lines = (source or "").splitlines()
    in_loop = False
    loop_start_line = None
    loop_body = []

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        if re.search(r"\bwhile\s+true\s+do\b", stripped):
            do_pos = stripped.find("do")
            if re.search(r"\bend\b", stripped[do_pos + 2:]):
                # Single-line loop
                if not re.search(r"\b(wait|task\.wait|yield|coroutine\.yield)\b", stripped):
                    issues.append(
                        LintIssue(
                            rule_id="unyielding-loop",
                            severity="error",
                            target_path=script_path,
                            message="Infinite loop without yielding will exhaust execution budget or freeze client",
                            suggestion="add task.wait() inside the loop body",
                            line=idx,
                        )
                    )
                continue
            in_loop = True
            loop_start_line = idx
            loop_body = []
        elif in_loop:
            if stripped == "end" or stripped.startswith("end "):
                # Check loop body for yielding calls
                body_text = "\n".join(loop_body)
                if not re.search(r"\b(wait|task\.wait|yield|coroutine\.yield)\b", body_text):
                    issues.append(
                        LintIssue(
                            rule_id="unyielding-loop",
                            severity="error",
                            target_path=script_path,
                            message="Infinite loop without yielding will exhaust execution budget or freeze client",
                            suggestion="add task.wait() inside the loop body",
                            line=loop_start_line,
                        )
                    )
                in_loop = False
                loop_start_line = None
                loop_body = []
            else:
                loop_body.append(line)
    return issues


ROBLOX_GLOBALS = frozenset({
    "game", "workspace", "script", "math", "table", "string", "task",
    "Color3", "Vector3", "CFrame", "Instance", "Enum", "print", "warn",
    "error", "pcall", "xpcall", "pairs", "ipairs", "type", "typeof",
    "tostring", "tonumber", "assert", "coroutine", "os", "debug", "tick",
    "time", "plugin", "shared", "_G", "setmetatable", "getmetatable",
    "rawget", "rawset", "rawequal", "unpack", "select", "next", "newproxy"
})


def check_global_assignment_leaks(script_path, source):
    """Detect accidental assignments to undeclared global variables."""
    issues = []
    lines = (source or "").splitlines()
    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("--"):
            continue
        # Match lines like "my_var = 123" without local/self/return/table assignment
        m = re.match(r"^([a-zA-Z_][a-zA-Z0-9_]*)\s*=[^=]", stripped)
        if m:
            var_name = m.group(1)
            if var_name not in ROBLOX_GLOBALS:
                issues.append(
                    LintIssue(
                        rule_id="global-leak",
                        severity="warning",
                        target_path=script_path,
                        message="Assignment to global variable '{0}' without 'local' keyword".format(var_name),
                        suggestion="local {0} = ...".format(var_name),
                        line=idx,
                    )
                )
    return issues


def check_floating_unanchored_parts(instances):
    """Detect unanchored parts positioned high above the ground."""
    issues = []
    basepart_classes = {"Part", "WedgePart", "CornerWedgePart", "TrussPart", "MeshPart", "SpawnLocation"}
    for inst in instances or []:
        cls = inst.get("class") or inst.get("className")
        if cls in basepart_classes:
            anchored = inst.get("anchored", True)
            pos = inst.get("position")
            y_pos = 0.0
            if isinstance(pos, dict):
                y_pos = float(pos.get("y", 0.0))
            elif isinstance(pos, (list, tuple)) and len(pos) >= 2:
                y_pos = float(pos[1])
            if not anchored and y_pos > 2.0:
                issues.append(
                    LintIssue(
                        rule_id="unanchored-floating-part",
                        severity="warning",
                        target_path=inst.get("path", "Workspace/Part"),
                        message="Part is unanchored at height Y={0:.1f} and may fall or cause physics lag".format(y_pos),
                        suggestion="set Anchored = true or weld to a static anchor",
                    )
                )
    return issues


def check_hierarchy_references(instances):
    """Detect broken hierarchy references such as missing parents or dangling PrimaryParts."""
    issues = []
    known_paths = {inst.get("path") for inst in instances or [] if inst.get("path")}

    for inst in instances or []:
        path = inst.get("path") or ""
        cls = inst.get("class") or inst.get("className")
        parent = inst.get("parent") or inst.get("parent_path")

        # Check if parent is missing (excluding top-level services)
        if parent and parent not in ("game", "Workspace", "ServerScriptService", "ReplicatedStorage", "StarterGui") and parent not in known_paths:
            issues.append(
                LintIssue(
                    rule_id="orphaned-instance",
                    severity="error",
                    target_path=path,
                    message="Instance references non-existent parent path '{0}'".format(parent),
                    suggestion="re-parent under a valid service or container",
                )
            )

        # Check Model PrimaryPart
        if cls == "Model":
            primary_part = inst.get("primary_part") or inst.get("PrimaryPart")
            if primary_part:
                # If primary_part is a path string, check existence
                if isinstance(primary_part, str) and primary_part not in known_paths and not primary_part.startswith(path):
                    issues.append(
                        LintIssue(
                            rule_id="dangling-primarypart",
                            severity="error",
                            target_path=path,
                            message="Model has PrimaryPart '{0}' that does not exist or is outside the model".format(primary_part),
                            suggestion="assign PrimaryPart to a child BasePart",
                        )
                    )
    return issues


def check_naming_conventions(instances):
    """Detect accidental whitespace or uninformative generic names."""
    issues = []
    for inst in instances or []:
        name = inst.get("name") or ""
        path = inst.get("path") or "Workspace"
        cls = inst.get("class") or inst.get("className")

        if name != name.strip():
            issues.append(
                LintIssue(
                    rule_id="naming-whitespace",
                    severity="warning",
                    target_path=path,
                    message="Instance name '{0}' contains leading or trailing whitespace".format(name),
                    suggestion="trim name to '{0}'".format(name.strip()),
                )
            )

        # Flag generic "Model" or "Folder" name if it has children
        if cls in ("Model", "Folder") and name in ("Model", "Folder") and inst.get("child_count", 0) > 2:
            issues.append(
                LintIssue(
                    rule_id="generic-instance-name",
                    severity="info",
                    target_path=path,
                    message="Container uses default generic name '{0}'".format(name),
                    suggestion="give container a descriptive domain name (e.g. 'HouseModel', 'ShopProps')",
                )
            )
    return issues


ALL_RULES = {
    "deprecated-task-api",
    "unyielding-loop",
    "global-leak",
    "unanchored-floating-part",
    "orphaned-instance",
    "dangling-primarypart",
    "naming-whitespace",
    "generic-instance-name",
}


def lint_project(instances=None, scripts=None, enabled_rules=None):
    """Execute static lint checks across scene instances and scripts.

    Returns a structured summary dict with validity flag, issue count,
    categorized severities, and bounded issue list.
    """
    instances = list(instances or [])
    scripts = dict(scripts or {})
    active_rules = set(enabled_rules) if enabled_rules is not None else ALL_RULES

    issues = []

    # Run script checks
    if any(r in active_rules for r in ("deprecated-task-api", "unyielding-loop", "global-leak")):
        for script_path, source in scripts.items():
            if "deprecated-task-api" in active_rules:
                issues.extend(check_deprecated_task_library(script_path, source))
            if "unyielding-loop" in active_rules:
                issues.extend(check_unyielding_loops(script_path, source))
            if "global-leak" in active_rules:
                issues.extend(check_global_assignment_leaks(script_path, source))

    # Run instance checks
    if "unanchored-floating-part" in active_rules:
        issues.extend(check_floating_unanchored_parts(instances))
    if any(r in active_rules for r in ("orphaned-instance", "dangling-primarypart")):
        ref_issues = check_hierarchy_references(instances)
        issues.extend(iss for iss in ref_issues if iss.rule_id in active_rules)
    if any(r in active_rules for r in ("naming-whitespace", "generic-instance-name")):
        name_issues = check_naming_conventions(instances)
        issues.extend(iss for iss in name_issues if iss.rule_id in active_rules)

    error_count = sum(1 for iss in issues if iss.severity == "error")
    warning_count = sum(1 for iss in issues if iss.severity == "warning")
    info_count = sum(1 for iss in issues if iss.severity == "info")

    return {
        "valid": error_count == 0,
        "issue_count": len(issues),
        "error_count": error_count,
        "warning_count": warning_count,
        "info_count": info_count,
        "issues": [iss.to_dict() for iss in issues],
    }
