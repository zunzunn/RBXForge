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


def repair_dangling_primaryparts(nodes, dry_run=False):
    """Auto-repair Models with missing or dangling PrimaryPart references."""
    actions = []
    base_part_classes = {
        "Part", "MeshPart", "WedgePart", "CornerWedgePart", "TrussPart",
        "SpawnLocation", "UnionOperation", "NegateOperation",
    }

    for node in nodes:
        if not isinstance(node, dict):
            continue
        class_name = str(node.get("className") or node.get("class") or "").strip()
        if class_name == "Model":
            children = node.get("children") or []
            if not isinstance(children, list):
                children = []
            child_parts = [
                c for c in children
                if isinstance(c, dict) and str(c.get("className") or c.get("class") or "").strip() in base_part_classes
            ]
            if not child_parts:
                continue

            current_pp = node.get("primary_part") or node.get("PrimaryPart") or node.get("primaryPart")
            valid = False
            if current_pp:
                for cp in child_parts:
                    if cp.get("name") == current_pp or cp.get("path") == current_pp:
                        valid = True
                        break

            if not valid:
                candidate = child_parts[0]
                candidate_name = str(candidate.get("name") or "PrimaryPart")
                path = str(node.get("path") or node.get("name") or "Model")
                action = RepairAction(
                    rule_id="fix-primarypart",
                    target_path=path,
                    property_name="primary_part",
                    old_value=current_pp,
                    new_value=candidate_name,
                    message="Assigned PrimaryPart to child BasePart {0!r}".format(candidate_name),
                )
                actions.append(action)
                if not dry_run:
                    node["primary_part"] = candidate_name
                    if "PrimaryPart" in node:
                        node["PrimaryPart"] = candidate_name
                    if "primaryPart" in node:
                        node["primaryPart"] = candidate_name

    return actions


def repair_sanitize_instance_names(nodes, dry_run=False):
    """Auto-trim whitespace and sanitize malformed instance names."""
    actions = []

    for node in nodes:
        if not isinstance(node, dict):
            continue
        raw_name = node.get("name")
        if raw_name is None:
            continue
        name_str = str(raw_name)
        cleaned = name_str.strip()

        if not cleaned:
            class_name = str(node.get("className") or node.get("class") or "Instance").strip()
            cleaned = class_name

        if cleaned != name_str:
            path = str(node.get("path") or name_str)
            action = RepairAction(
                rule_id="sanitize-names",
                target_path=path,
                property_name="name",
                old_value=name_str,
                new_value=cleaned,
                message="Sanitized instance name from {0!r} to {1!r}".format(name_str, cleaned),
            )
            actions.append(action)
            if not dry_run:
                node["name"] = cleaned

    return actions


def repair_prune_orphaned_instances(nodes, dry_run=False):
    """Prune or flag orphaned instances disconnected from valid place roots."""
    actions = []

    for node in nodes:
        if not isinstance(node, dict):
            continue
        parent = node.get("parent")
        is_orphan = bool(node.get("is_orphan", False)) or (
            "parent" in node and str(parent).strip().lower() in ("nil", "null", "none")
        )

        if is_orphan:
            path = str(node.get("path") or node.get("name") or "OrphanInstance")
            action = RepairAction(
                rule_id="prune-orphans",
                target_path=path,
                property_name="parent",
                old_value=parent,
                new_value=None,
                message="Pruned orphaned instance disconnected from root hierarchy",
            )
            actions.append(action)
            if not dry_run:
                node["pruned"] = True

    return actions


def repair_optimize_lighting_shadows(nodes, max_shadow_lights=15, dry_run=False):
    """Disable shadow casting on secondary point/spot lights exceeding the performance budget."""
    actions = []
    light_classes = {"PointLight", "SpotLight", "SurfaceLight"}
    shadow_count = 0

    for node in nodes:
        if not isinstance(node, dict):
            continue
        class_name = str(node.get("className") or node.get("class") or "").strip()
        if class_name in light_classes:
            has_shadows = bool(node.get("shadows", node.get("cast_shadow", True)))
            if has_shadows:
                shadow_count += 1
                if shadow_count > max_shadow_lights:
                    path = str(node.get("path") or node.get("name") or "Light")
                    action = RepairAction(
                        rule_id="disable-shadows",
                        target_path=path,
                        property_name="shadows",
                        old_value=True,
                        new_value=False,
                        message="Disabled shadow casting on secondary light to optimize draw call passes",
                    )
                    actions.append(action)
                    if not dry_run:
                        node["shadows"] = False
                        if "cast_shadow" in node:
                            node["cast_shadow"] = False

    return actions


def _flatten_nodes(scene_nodes):
    """Recursively flatten hierarchy trees into a list of node dictionaries."""
    flat = []
    if isinstance(scene_nodes, dict):
        stack = [scene_nodes]
    elif isinstance(scene_nodes, list):
        stack = list(scene_nodes)
    else:
        return flat

    while stack:
        current = stack.pop(0)
        if isinstance(current, dict):
            flat.append(current)
            children = current.get("children") or []
            if isinstance(children, list):
                for child in children:
                    if isinstance(child, dict):
                        stack.append(child)
    return flat


def repair_scene(scene_nodes, rules=None, dry_run=False):
    """Coordinate automated scene repairs across hierarchy and instances.

    Applies deterministic repair algorithms: anchoring floating parts, resolving
    dangling PrimaryParts, sanitizing naming defects, pruning orphans, and
    optimizing secondary shadows. Supports dry_run to preview planned repairs.
    """
    nodes = _flatten_nodes(scene_nodes)
    all_actions = []

    available_rules = {
        "anchor-floating": repair_anchor_floating_parts,
        "fix-primarypart": repair_dangling_primaryparts,
        "sanitize-names": repair_sanitize_instance_names,
        "prune-orphans": repair_prune_orphaned_instances,
        "disable-shadows": repair_optimize_lighting_shadows,
    }

    active_rules = []
    if rules:
        for r in rules:
            if r in available_rules:
                active_rules.append(r)
    else:
        active_rules = list(available_rules.keys())

    for rule_id in active_rules:
        handler = available_rules[rule_id]
        rule_actions = handler(nodes, dry_run=dry_run)
        all_actions.extend(rule_actions)

    return {
        "repaired_count": len(all_actions),
        "actions": [a.to_dict() for a in all_actions],
        "dry_run": bool(dry_run),
        "rules_applied": active_rules,
    }
