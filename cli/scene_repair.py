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


def repair_anchor_floating_parts(nodes, dry_run=False):
    """Auto-anchor unanchored parts floating in mid-air (height Y > 2.0)."""
    actions = []
    base_part_classes = {
        "Part", "MeshPart", "WedgePart", "CornerWedgePart", "TrussPart",
        "SpawnLocation", "UnionOperation", "NegateOperation",
    }

    for node in nodes:
        if not isinstance(node, dict):
            continue
        class_name = str(node.get("className") or node.get("class") or "").strip()
        if class_name in base_part_classes:
            anchored = bool(node.get("anchored", True))
            if not anchored:
                pos = node.get("position") or {}
                y = float(pos.get("y", 0.0) if isinstance(pos, dict) else 0.0)
                if y > 2.0:
                    path = str(node.get("path") or node.get("name") or "Part")
                    action = RepairAction(
                        rule_id="anchor-floating",
                        target_path=path,
                        property_name="anchored",
                        old_value=False,
                        new_value=True,
                        message="Anchored suspended floating part at Y={0:.2f}".format(y),
                    )
                    actions.append(action)
                    if not dry_run:
                        node["anchored"] = True

    return actions
