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
