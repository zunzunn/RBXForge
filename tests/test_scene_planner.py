"""Phase 8C tests: bounded scene understanding and spatial planning.

These tests exercise ``cli/scene_planner.py`` directly: scene-object
extraction from a hierarchy, reference resolution, relationship parsing,
deterministic spatial placement, overlap avoidance, and the strict bounds.
They also cover the ``plan_scene`` tool as exposed by the ToolRegistry.

Run from the repository root:
    python3 tests/test_scene_planner.py
"""

import json
import os
import sys

# Add repository root to path so ``cli.scene_planner`` is importable.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

import cli.scene_planner as sp  # noqa: E402


def _node(name, className, children=None):
    node = {"name": name, "className": className}
    if children:
        node["children"] = children
    return node


def _scene_tree():
    """A small deterministic scene: spawn, baseplate, house, road, shop."""
    return [
        _node("Workspace", "Workspace", [
            _node("SpawnLocation", "SpawnLocation"),
            _node("Baseplate", "Part"),
            _node("House", "Model", [
                _node("HouseWall", "Part"),
            ]),
            _node("Road", "Part"),
            _node("Shop", "Model", [
                _node("ShopFloor", "Part"),
            ]),
        ]),
    ]


# Path -> {"Position": {...}, "Size": {...}} the fake inspector returns.
_SCENE_PROPS = {
    "Workspace/SpawnLocation": {
        "Position": {"x": 0, "y": 0, "z": 0},
    },
    "Workspace/Baseplate": {
        "Position": {"x": 0, "y": 0, "z": 0},
        "Size": {"x": 512, "y": 1, "z": 512},
    },
    "Workspace/House": {
        "Position": {"x": 20, "y": 0, "z": 0},
        "Size": {"x": 8, "y": 5, "z": 6},
    },
    "Workspace/House/HouseWall": {
        "Position": {"x": 20, "y": 2.5, "z": -3},
        "Size": {"x": 8, "y": 5, "z": 1},
    },
    "Workspace/Road": {
        "Position": {"x": 0, "y": 0, "z": 12},
        "Size": {"x": 40, "y": 1, "z": 4},
    },
    "Workspace/Shop": {
        "Position": {"x": -15, "y": 0, "z": 0},
        "Size": {"x": 10, "y": 6, "z": 8},
    },
    "Workspace/Shop/ShopFloor": {
        "Position": {"x": -15, "y": 0, "z": 0},
        "Size": {"x": 10, "y": 1, "z": 8},
    },
}


def _make_inspector(props=None):
    props = dict(_SCENE_PROPS if props is None else props)
    calls = []

    def inspector(params):
        calls.append(params.get("path"))
        path = params.get("path")
        data = props.get(path)
        if data is None:
            return {"ok": False}
        return {"ok": True, "result": {"properties": dict(data)}}

    inspector.calls = calls
    return inspector


def _plan(goal, tree=None, inspector=None, **kwargs):
    return sp.build_scene_plan(
        goal=goal,
        tree=tree if tree is not None else _scene_tree(),
        inspector=inspector if inspector is not None else _make_inspector(),
        **kwargs
    )["result"]


# --------------------------------------------------------------------------- #
# Scene object collection
# --------------------------------------------------------------------------- #


def scenario_collect_scene_objects():
    """collect_scene_objects flattens the hierarchy deterministically."""
    objects = sp.collect_scene_objects(_scene_tree())
    paths = [obj["path"] for obj in objects]
    assert paths == [
        "Workspace",
        "Workspace/SpawnLocation",
        "Workspace/Baseplate",
        "Workspace/House",
        "Workspace/House/HouseWall",
        "Workspace/Road",
        "Workspace/Shop",
        "Workspace/Shop/ShopFloor",
    ], paths
    first = objects[3]
    assert first["name"] == "House" and first["class"] == "Model", first
    assert first["parent_path"] == "Workspace", first
    assert first["child_count"] == 1, first
    print("OK  collect_scene_objects flattens hierarchy deterministically")


def scenario_collect_scene_objects_bounded():
    """Collection is capped at MAX_SCENE_OBJECTS and survives missing fields."""
    assert sp.MAX_SCENE_OBJECTS == 50, sp.MAX_SCENE_OBJECTS
    tree = [_node("Root", "Folder", [
        _node("Obj{0}".format(i), "Part") for i in range(60)
    ])]
    objects = sp.collect_scene_objects(tree)
    assert len(objects) == sp.MAX_SCENE_OBJECTS, len(objects)

    ragged = [{"name": "OnlyName"}]
    objects = sp.collect_scene_objects(ragged)
    assert objects == [{
        "name": "OnlyName",
        "class": "Unknown",
        "path": "OnlyName",
        "parent_path": "",
        "child_count": 0,
    }], objects
    print("OK  collection respects MAX_SCENE_OBJECTS and missing fields")


# --------------------------------------------------------------------------- #
# Reference resolution
# --------------------------------------------------------------------------- #


def scenario_resolve_reference_kinds():
    """Resolution returns resolved / ambiguous / missing distinctly.

    Uses a single-Part scene (only Baseplate is a Part) so aliases like
    ``floor`` resolve to Baseplate rather than colliding with other Parts;
    multi-Part ambiguity is covered by ``scenario_resolve_reference_ambiguous``.
    """
    tree = [
        _node("Root", "Folder", [
            _node("SpawnLocation", "SpawnLocation"),
            _node("Baseplate", "Part"),
            _node("House", "Model"),
        ]),
    ]
    objects = sp.collect_scene_objects(tree)

    resolved = sp.resolve_reference("house", objects)
    assert resolved["kind"] == "resolved", resolved
    assert resolved["object"]["path"] == "Root/House", resolved

    # Aliases map spawn -> SpawnLocation and floor -> Baseplate.
    spawn = sp.resolve_reference("spawn", objects)
    assert spawn["kind"] == "resolved", spawn
    assert spawn["object"]["path"] == "Root/SpawnLocation", spawn
    floor = sp.resolve_reference("floor", objects)
    assert floor["kind"] == "resolved", floor
    assert floor["object"]["path"] == "Root/Baseplate", floor

    missing = sp.resolve_reference("castle", objects)
    assert missing["kind"] == "missing", missing
    assert missing["candidates"] == [], missing
    print("OK  resolve_reference distinguishes resolved/missing")


def scenario_resolve_reference_ambiguous():
    """Multiple matches do not guess: they report ambiguity."""
    tree = [_node("Root", "Folder")]
    tree[0]["children"] = [
        _node("Tree", "Part"),
        _node("Tree", "Part"),
        _node("Tree", "Model"),
    ]
    objects = sp.collect_scene_objects(tree)
    resolution = sp.resolve_reference("tree", objects)
    assert resolution["kind"] == "ambiguous", resolution
    assert len(resolution["candidates"]) == 2, resolution  # deduped by path?
    print("OK  ambiguous references are reported, never guessed")


def scenario_resolve_reference_prefix_subset():
    """Prefix and subset matches resolve to a unique object."""
    tree = [_node("Root", "Folder")]
    tree[0]["children"] = [_node("GardenTrees", "Folder")]
    objects = sp.collect_scene_objects(tree)
    resolution = sp.resolve_reference("garden", objects)
    assert resolution["kind"] == "resolved", resolution
    assert resolution["object"]["path"] == "Root/GardenTrees", resolution
    print("OK  prefix/subset matches resolve")


# --------------------------------------------------------------------------- #
# Relationship parsing
# --------------------------------------------------------------------------- #


def scenario_extract_relations():
    """Relationships are parsed in deterministic priority order."""
    relations = sp.extract_relations("spread three trees around the house")
    assert relations == [{"relation": "spread", "terms": ["house"]}], relations

    relations = sp.extract_relations("put a lamp in front of the shop")
    assert relations == [{"relation": "in_front_of", "terms": ["shop"]}], relations

    relations = sp.extract_relations("place rocks along the road")
    assert relations == [{"relation": "along", "terms": ["road"]}], relations

    relations = sp.extract_relations("put a bench between the spawn and house")
    assert relations == [{
        "relation": "between", "terms": ["spawn", "house"],
    }], relations
    print("OK  extract_relations parses common spatial relationships")


def scenario_extract_relations_dedupe():
    """'spread ... around X' is one scatter, not a second around."""
    relations = sp.extract_relations("spread trees around the house")
    kinds = [r["relation"] for r in relations]
    assert kinds == ["spread"], kinds
    print("OK  spread/around overlap yields a single relationship")


def scenario_item_count():
    """Explicit numbers are honored and bounded; defaults otherwise."""
    assert sp.item_count("put 7 trees along the road", "along") == 7
    assert sp.item_count("put three lamps near the shop", "near") == 3
    assert sp.item_count("put a bench near the shop", "near") == 1
    assert sp.item_count("put 500 trees here", "spread") == sp.MAX_PLAN_ITEMS
    # Defaults differ per relation.
    assert sp.item_count("rocks around the house", "around") == 4
    assert sp.item_count("rocks near the house", "near") == 1
    print("OK  item_count honors numbers and falls back to defaults")


# --------------------------------------------------------------------------- #
# Placement plans
# --------------------------------------------------------------------------- #


def scenario_plan_around_house():
    """'around the house' produces N items ringed around the house."""
    inspector = _make_inspector()
    result = _plan("spread four trees around the house", inspector=inspector)
    entries = result["entries"]
    assert len(entries) == 4, entries
    slots = [entry["slot"] for entry in entries]
    assert slots == ["item_1", "item_2", "item_3", "item_4"], slots
    house = _SCENE_PROPS["Workspace/House"]["Position"]
    for entry in entries:
        assert entry["reference_name"] == "House", entry
        assert entry["relation"] == "around", entry
        p = entry["position"]
        # Around a house sized 8x6: radius = max(8,6)/2 + 2 = 6, so distance
        # from the house center is ~6 and items share the house's ground Y.
        dist = ((p["x"] - house["x"]) ** 2 + (p["z"] - house["z"]) ** 2) ** 0.5
        assert 4.5 <= dist <= 8.5, (entry, dist)
        assert p["y"] == house["y"], p
        assert "House" in entry["note"], entry
    # Everything derives from the inspected scene: house was inspected.
    assert "Workspace/House" in inspector.calls, inspector.calls
    assert not result["issues"], result["issues"]
    print("OK  plan around the house ringed with required count")


def scenario_plan_in_front_of_shop():
    """'in front of the shop' uses the documented +Z convention."""
    result = _plan("put a lamp in front of the shop")
    entries = result["entries"]
    assert len(entries) == 1, entries
    p = entries[0]["position"]
    shop = _SCENE_PROPS["Workspace/Shop"]["Position"]
    size = _SCENE_PROPS["Workspace/Shop"]["Size"]
    # In front = +Z from the shop center, offset by half-depth + spacing.
    expected_z = shop["z"] + size["z"] / 2.0 + sp.MIN_PLACEMENT_SPACING
    assert abs(p["z"] - expected_z) <= 1.0, (p, expected_z)
    assert p["x"] == shop["x"], (p, shop)
    assert p["y"] == shop["y"], p
    print("OK  in front of the shop places toward +Z")


def scenario_plan_along_road():
    """'along the road' distributes items along the road's longest axis."""
    inspector = _make_inspector()
    result = _plan("spread three trees along the road", inspector=inspector)
    entries = result["entries"]
    assert len(entries) == 3, entries
    # Road is 40 long on X; items spread along x at the road's z.
    zs = [entry["position"]["z"] for entry in entries]
    assert all(abs(z - 12) <= 1.0 for z in zs), zs
    xs = sorted(entry["position"]["x"] for entry in entries)
    assert xs[0] < xs[1] < xs[2], xs
    assert (xs[2] - xs[0]) > 15, xs  # spanned across the road length
    assert all(
        entry["reference_name"] == "Road" for entry in entries
    ), entries
    assert "Workspace/Road" in inspector.calls, inspector.calls
    print("OK  along the road distributes items across its length")


def scenario_plan_between_spawn_and_house():
    """'between the spawn and house' lands at their midpoint."""
    result = _plan("put a bench between the spawn and house")
    entries = result["entries"]
    assert len(entries) == 1, entries
    p = entries[0]["position"]
    spawn = _SCENE_PROPS["Workspace/SpawnLocation"]["Position"]
    house = _SCENE_PROPS["Workspace/House"]["Position"]
    mid_x = (spawn["x"] + house["x"]) / 2.0
    assert abs(p["x"] - mid_x) <= 1.0, (p, mid_x)
    assert entries[0]["reference_name"] == "SpawnLocation", entries[0]
    print("OK  between places at the anchor midpoint")


def scenario_plan_spread_area():
    """'around the area' scatters within the scene bounds."""
    inspector = _make_inspector()
    result = _plan("spread these trees around the area", inspector=inspector)
    entries = result["entries"]
    assert len(entries) == 3, entries
    # Baseplate is 512 wide; scatter stays within it.
    for entry in entries:
        assert abs(entry["position"]["x"]) <= 256, entry
        assert abs(entry["position"]["z"]) <= 256, entry
        assert entry["reference_name"] == "the area", entry
    assert "Workspace/Baseplate" in inspector.calls, inspector.calls
    print("OK  around the area scatters inside the baseplate bounds")


def scenario_plan_missing_reference():
    """An unresolvable reference produces an issue, not a fabricated spot."""
    result = _plan("put a statue next to the castle")
    assert result["entries"] == [], result
    assert any("castle" in issue for issue in result["issues"]), result["issues"]
    unresolved = result["unresolved_references"]
    assert unresolved == [{
        "term": "castle", "relation": "near", "kind": "missing",
    }], unresolved
    print("OK  missing references are reported, never invented")


def scenario_plan_not_invented():
    """Positions always come from inspected scene data or defaults - never
    from invented per-object facts, and objects not inspected are skipped."""
    inspector = _make_inspector(props={
        # Road exists in the tree and resolves, but inspection returns no data.
        "Workspace/Road": {"ok": True, "result": {"properties": {}}},
    })
    result = _plan(
        "spread three trees along the road",
        inspector=inspector,
    )
    # The road was inspected but exposed no Position/Size: the planner uses the
    # documented default run, so it can still place items - but it never invents
    # a scene fact like a fabricated position for an object it could not read.
    assert len(result["entries"]) == 3, result["entries"]
    assert result["inspected_objects"][0]["position"] is None, result
    print("OK  planner never invents scene facts for uninspectable anchors")


def scenario_plan_overlap_avoidance():
    """Overlapping candidates are jittered or skipped, never silently stacked."""
    # A tiny scene: the house is 2x2, so the ring radius is only 3 studs and a
    # 10-item ring cannot fit without collisions.
    tree = [_node("Workspace", "Workspace", [
        _node("Baseplate", "Part"),
        _node("House", "Model"),
    ])]
    inspector = _make_inspector(props={
        "Workspace/House": {
            "Position": {"x": 0, "y": 0, "z": 0},
            "Size": {"x": 2, "y": 2, "z": 2},
        },
    })

    def min_spacing(entries):
        positions = [e["position"] for e in entries]
        return min(
            ((a["x"] - b["x"]) ** 2 + (a["z"] - b["z"]) ** 2) ** 0.5
            for i, a in enumerate(positions) for b in positions[i + 1:]
        )

    # Eight items fit the ring: every placement keeps the minimum spacing.
    roomy = _plan("spread eight rocks around the house", tree=tree,
                  inspector=inspector)
    assert len(roomy["entries"]) == 8, roomy["entries"]
    assert min_spacing(roomy["entries"]) >= sp.MIN_PLACEMENT_SPACING - 1e-6
    assert not roomy["issues"], roomy["issues"]

    # Ten cannot: the planner degrades visibly - it drops the placements it
    # cannot space out and says so, rather than stacking them on each other.
    crowded = _plan("spread ten rocks around the house", tree=tree,
                    inspector=inspector)
    assert len(crowded["entries"]) < 10, crowded["entries"]
    assert len(crowded["entries"]) <= sp.MAX_PLAN_ITEMS, crowded["entries"]
    assert min_spacing(crowded["entries"]) >= sp.MIN_PLACEMENT_SPACING - 1e-6
    assert crowded["issues"], "crowded ring must report the placements it skipped"
    assert all("collision-free spot" in issue for issue in crowded["issues"]), (
        crowded["issues"]
    )
    print("OK  overlap avoidance keeps placements spaced and reports skips")


def scenario_plan_determinism():
    """Identical goal + scene yields byte-identical plans; different goals differ."""
    inspector_a = _make_inspector()
    inspector_b = _make_inspector()
    plan_a = _plan("spread three trees around the house", inspector=inspector_a)
    plan_b = _plan("spread three trees around the house", inspector=inspector_b)
    assert plan_a["entries"] == plan_b["entries"], (plan_a, plan_b)
    assert plan_a["bounded"]["plan_seed"] == plan_b["bounded"]["plan_seed"]

    inspector_c = _make_inspector()
    plan_c = _plan("spread three trees along the road", inspector=inspector_c)
    assert plan_a["entries"] != plan_c["entries"], (plan_a, plan_c)
    assert plan_a["bounded"]["seed_derived"] is True
    print("OK  plans are deterministic but differ across goals")


def scenario_plan_limits():
    """Plan size, inspections, and considered objects are strictly bounded."""
    assert sp.MAX_PLAN_ITEMS == 10
    assert sp.MAX_SCENE_INSPECTIONS == 20

    tree = [_node("Workspace", "Workspace")]
    heavy = tree[0].setdefault("children", [])
    for i in range(sp.MAX_SCENE_OBJECTS + 20):
        heavy.append(_node("Part{0}".format(i), "Part"))
    inspector = _make_inspector(props={
        "Workspace/Part{0}".format(i): {
            "Position": {"x": float(i), "y": 0, "z": 0},
            "Size": {"x": 2, "y": 2, "z": 2},
        }
        for i in range(sp.MAX_SCENE_OBJECTS + 20)
    })
    result = _plan(
        "put 100 statues around the area",
        tree=tree,
        inspector=inspector,
        max_items=sp.MAX_PLAN_ITEMS,
    )
    assert len(result["entries"]) <= sp.MAX_PLAN_ITEMS, result["entries"]
    assert result["bounded"]["items"] <= sp.MAX_PLAN_ITEMS, result["bounded"]
    assert result["bounded"]["objects_truncated"] is True, result["bounded"]
    assert result["bounded"]["inspections_used"] <= sp.MAX_SCENE_INSPECTIONS, (
        result["bounded"]
    )
    assert len(inspector.calls) <= sp.MAX_SCENE_INSPECTIONS, inspector.calls
    print("OK  plan size / inspections / objects stay within bounds")


def scenario_plan_relation_cap():
    """At most MAX_RELATIONS relationships are honored; extras are ignored."""
    assert sp.MAX_RELATIONS == 4
    goal = ("rocks near the house and barrels beside the road and bushes "
            "behind the shop and flowers in front of the spawn "
            "and more rocks around the house")
    relations = sp.extract_relations(goal)
    assert len(relations) <= sp.MAX_RELATIONS, relations
    result = _plan(goal)
    assert result["bounded"]["items"] <= sp.MAX_PLAN_ITEMS, result["bounded"]
    print("OK  relationships are capped at MAX_RELATIONS")


# --------------------------------------------------------------------------- #
# ToolRegistry integration
# --------------------------------------------------------------------------- #


def scenario_registry_exposes_plan_scene():
    """The plan_scene tool is registered, read-only, and returns the plan."""
    import cli.rbxforge as rbxforge

    registry = rbxforge.default_registry()
    names = [t.name for t in registry.list()]
    assert "plan_scene" in names, names
    tool = registry.get("plan_scene")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description
    assert "plan_slot" in tool.description
    assert tool.input_schema["type"] == "object"
    assert set(tool.input_schema["required"]) == {"goal"}
    assert tool.input_schema["properties"]["goal"]["type"] == "string"

    class FakeRBX:
        def __init__(self):
            self.requests = []
            self.logs = []

        def send_request(self, tool_name, params, timeout):
            self.requests.append((tool_name, params))
            if tool_name == "inspect_hierarchy":
                return {"ok": True, "result": {"tree": _scene_tree()}}
            path = params.get("path")
            data = _SCENE_PROPS.get(path)
            if data is None:
                return {"ok": False}
            return {"ok": True, "result": {"properties": dict(data)}}

        def log(self, msg):
            self.logs.append(msg)

    rbx = FakeRBX()
    output = registry.execute(
        rbx, "plan_scene", {"goal": "spread three trees around the house"}
    )
    assert output and output.get("ok") is True, output
    result = output["result"]
    assert len(result["entries"]) == 3, result
    assert result["entries"][0]["slot"] == "item_1", result
    # Hierarchy + per-object inspections went through the connection.
    assert rbx.requests[0] == ("inspect_hierarchy", {"depth": 3}), rbx.requests
    assert any(
        r == ("inspect_instance", {"path": "Workspace/House"}) for r in rbx.requests
    ), rbx.requests
    print("OK  registry exposes plan_scene as a read-only tool")


def scenario_registry_plan_scene_hierarchy_failure():
    """A failed hierarchy read is reported as a tool failure (returns False)."""
    import cli.rbxforge as rbxforge

    registry = rbxforge.default_registry()

    class FakeRBX:
        def __init__(self):
            self.requests = []
            self.logs = []

        def send_request(self, tool_name, params, timeout):
            self.requests.append((tool_name, params))
            return {"ok": False, "error": {"code": "hierarchy_unavailable"}}

        def log(self, msg):
            self.logs.append(msg)

    rbx = FakeRBX()
    output = registry.execute(
        rbx, "plan_scene", {"goal": "spread trees around the house"}
    )
    assert output is False, output
    assert any("plan_scene failed" in line for line in rbx.logs), rbx.logs
    print("OK  plan_scene hierarchy failure is handled without crash")


# --------------------------------------------------------------------------- #
# insert_asset(plan_slot=...): the plan is the only source of a position
# --------------------------------------------------------------------------- #


def _plan_then_insert(goal, insert_params, insertable_id="135522"):
    """Run plan_scene, then insert_asset with ``insert_params``.

    Returns ``(plan, rbx)`` using a real RBXForge (so the plan-slot registry is
    the production one) wired to a fake plugin.
    """
    import cli.rbxforge as rbxforge

    rbx = rbxforge.RBXForge()
    rbx._now_ts = lambda: 1_700_000_000.0
    sent = []

    def send_request(tool_name, params, timeout):
        sent.append((tool_name, params))
        if tool_name == "inspect_hierarchy":
            return {"ok": True, "result": {"tree": _scene_tree()}}
        if tool_name == "inspect_instance":
            data = _SCENE_PROPS.get(params.get("path"))
            if data is None:
                return {"ok": False}
            return {"ok": True, "result": {"properties": dict(data)}}
        return {"ok": True, "result": {"asset_id": params.get("asset_id"),
                                       "name": "Tree", "class": "Model",
                                       "path": "Workspace/Tree"}}

    rbx.send_request = send_request
    rbx.log = lambda message: None
    rbx.remember_assets([{"asset_id": insertable_id,
                          "asset_type": "Model", "name": "Tree"}])

    plan_output = rbx.registry.execute(rbx, "plan_scene", {"goal": goal})
    assert plan_output and plan_output.get("ok") is True, plan_output
    plan = plan_output["result"]

    sent_before = len(sent)
    params = {"asset_id": insertable_id}
    params.update(insert_params)
    registry = rbxforge.default_registry()
    try:
        inserted = registry.execute(rbx, "insert_asset", params)
        error = None
    except rbxforge.InsertionPolicyError as exc:
        inserted = False
        error = exc
    return plan, sent[sent_before:], inserted, error


def scenario_insert_asset_uses_planned_position():
    """A plan_slot sends the plan's absolute position, not the caller's."""
    plan, sent, inserted, error = _plan_then_insert(
        "spread three trees along the road",
        {"plan_slot": "item_2"},
    )
    assert error is None, error
    assert inserted is True, inserted
    assert len(sent) == 1, sent
    tool_name, params = sent[0]
    assert tool_name == "insert_asset", sent
    planned = plan["entries"][1]["position"]
    assert params["position"] == planned, (params, planned)
    # plan_slot is a CLI-side concept: the plugin never sees it.
    assert "plan_slot" not in params, params
    print("OK  insert_asset(plan_slot) sends the planned position only")


def scenario_insert_asset_plan_slot_rejections():
    """Unknown slots, wrong positions, and reference_path conflicts are refused
    before anything is sent."""
    import cli.scene_planner as sp

    # A slot that the plan never produced is never honoured.
    _plan, sent, inserted, error = _plan_then_insert(
        "spread three trees along the road", {"plan_slot": "item_9"},
    )
    assert inserted is False and error is not None, (inserted, error)
    assert error.code == "unknown_plan_slot", error.code
    assert sent == [], sent

    # A position that disagrees with the plan is rejected, not silently applied.
    _plan, sent, inserted, error = _plan_then_insert(
        "spread three trees along the road",
        {"plan_slot": "item_1", "position": {"x": 999, "y": 0, "z": 999}},
    )
    assert inserted is False and error is not None, (inserted, error)
    assert error.code == "plan_position_mismatch", error.code
    assert sent == [], sent

    # The same position is accepted (float tolerance), so a model that echoes
    # the plan back verbatim is not punished for it.
    planned = sp.build_scene_plan(
        goal="spread three trees along the road",
        tree=_scene_tree(),
        inspector=_make_inspector(),
    )["result"]["entries"][0]["position"]
    _plan, sent, inserted, error = _plan_then_insert(
        "spread three trees along the road",
        {"plan_slot": "item_1", "position": planned},
    )
    assert error is None, error
    assert inserted is True, inserted
    assert sent[0][1]["position"] == planned, sent

    # reference_path cannot override a slot that already fixes the position.
    _plan, sent, inserted, error = _plan_then_insert(
        "spread three trees along the road",
        {"plan_slot": "item_1", "reference_path": "Workspace.SpawnLocation"},
    )
    assert inserted is False and error is not None, (inserted, error)
    assert error.code == "conflicting_placement", error.code
    assert sent == [], sent

    # Without plan_slot, nothing changes: no position is invented.
    _plan, sent, inserted, error = _plan_then_insert(
        "spread three trees along the road", {},
    )
    assert error is None, error
    assert sent[0][1] == {"asset_id": "135522"}, sent
    print("OK  plan_slot misuse is rejected before anything is sent")


def scenario_plan_slot_registry_is_bounded():
    """Slots are stored per plan, bounded, and replaced by the next plan."""
    import cli.rbxforge as rbxforge

    rbx = rbxforge.RBXForge()
    assert rbx.scene_plan_slots() == [], rbx.scene_plan_slots()

    rbx.set_scene_plan([
        {"slot": "item_1", "position": {"x": 1, "y": 0, "z": 2}},
        "not a dict",
        {"position": {"x": 0, "y": 0, "z": 0}},          # no slot: skipped
        {"slot": "", "position": {"x": 0, "y": 0, "z": 0}},  # blank: skipped
    ])
    assert rbx.scene_plan_slots() == ["item_1"], rbx.scene_plan_slots()
    assert rbx.scene_plan_slot("item_1")["position"] == {"x": 1, "y": 0, "z": 2}
    assert rbx.scene_plan_slot("item_2") is None

    # The table is hard-bounded, so a malformed plan cannot grow it.
    many = [{"slot": "item_{0}".format(i), "position": None}
            for i in range(rbxforge.MAX_SCENE_PLAN_SLOTS + 25)]
    rbx.set_scene_plan(many)
    assert len(rbx.scene_plan_slots()) == rbxforge.MAX_SCENE_PLAN_SLOTS, (
        len(rbx.scene_plan_slots())
    )

    # A new plan replaces the old one: slots computed from a scene that has
    # since changed must not stay usable.
    rbx.set_scene_plan([{"slot": "item_1", "position": {"x": 9, "y": 0, "z": 9}}])
    assert rbx.scene_plan_slots() == ["item_1"], rbx.scene_plan_slots()
    assert rbx.scene_plan_slot("item_2") is None
    print("OK  scene-plan slot registry is bounded and last-plan-wins")


def scenario_plan_slot_rejected_without_plan():
    """plan_slot with no plan at all is refused rather than ignored."""
    import cli.rbxforge as rbxforge

    rbx = rbxforge.RBXForge()
    rbx._now_ts = lambda: 1_700_000_000.0
    rbx.remember_assets([{"asset_id": "135522", "asset_type": "Model",
                          "name": "Cafe Shop"}])
    sent = []

    def send_request(tool_name, params, timeout):
        sent.append((tool_name, params))
        return {"ok": True, "result": {}}

    rbx.send_request = send_request
    rbx.log = lambda message: None
    try:
        rbxforge.default_registry().execute(
            rbx, "insert_asset", {"asset_id": "135522", "plan_slot": "item_1"}
        )
    except rbxforge.InsertionPolicyError as exc:
        assert exc.code == "unknown_plan_slot", exc.code
    else:
        raise AssertionError("plan_slot was accepted with no plan")
    assert sent == [], sent
    print("OK  plan_slot without a plan is rejected, nothing sent")


def main():
    scenario_collect_scene_objects()
    scenario_collect_scene_objects_bounded()
    scenario_resolve_reference_kinds()
    scenario_resolve_reference_ambiguous()
    scenario_resolve_reference_prefix_subset()
    scenario_extract_relations()
    scenario_extract_relations_dedupe()
    scenario_item_count()
    scenario_plan_around_house()
    scenario_plan_in_front_of_shop()
    scenario_plan_along_road()
    scenario_plan_between_spawn_and_house()
    scenario_plan_spread_area()
    scenario_plan_missing_reference()
    scenario_plan_not_invented()
    scenario_plan_overlap_avoidance()
    scenario_plan_determinism()
    scenario_plan_limits()
    scenario_plan_relation_cap()
    scenario_registry_exposes_plan_scene()
    scenario_registry_plan_scene_hierarchy_failure()
    scenario_insert_asset_uses_planned_position()
    scenario_insert_asset_plan_slot_rejections()
    scenario_plan_slot_registry_is_bounded()
    scenario_plan_slot_rejected_without_plan()
    print("\nAll scene-planner scenarios passed.")


if __name__ == "__main__":
    main()