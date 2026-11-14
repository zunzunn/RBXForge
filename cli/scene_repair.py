"""Phase 10C: Automated Place Repair & Diagnostics.

Provides deterministic, reversible place repair algorithms for Roblox Studio:
anchoring floating parts, resolving dangling PrimaryParts, sanitizing naming
defects, pruning orphaned instances, and optimizing shadow-casting lights.
"""


class RepairAction:
    """Represents a single automated repair operation."""

    def __init__(self, rule_id, target_path, property_name=None, old_value=None, new_value=None, message=""):
        self.rule_id = str(rule_id or "").strip()
        self.target_path = str(target_path or "").strip()
        self.property_name = str(property_name or "").strip() if property_name else None
        self.old_value = old_value
        self.new_value = new_value
        self.message = str(message or "").strip()

    def to_dict(self):
        res = {
            "rule_id": self.rule_id,
            "target_path": self.target_path,
            "message": self.message,
        }
        if self.property_name is not None:
            res["property"] = self.property_name
            res["old_value"] = self.old_value
            res["new_value"] = self.new_value
        return res

    def __repr__(self):
        return "<RepairAction {0} on {1}: {2}>".format(
            self.rule_id, self.target_path, self.message
        )
