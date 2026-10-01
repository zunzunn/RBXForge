"""Phase 8C: bounded scene understanding and spatial planning.

``build_scene_plan`` reads the live Roblox hierarchy (a bounded, deterministic
snapshot like ``analyze_scene`` uses) plus a natural-language ``goal`` and
produces a deterministic placement plan that answers spatial relationships such
as:

- "around the house"              -> items ringed around the house
- "spread three trees around the house" -> items ringed around the house
- "along the road"                -> items distributed along the road's longest axis
- "in front of the shop"          -> items placed just in front of the shop (+Z convention)
- "between the spawn and house"   -> items at the midpoint between two anchors
- "spread these trees around the area" -> items scattered across the scene bounds

The planner is strictly bounded: it considers at most ``MAX_SCENE_OBJECTS``
instances, issues at most ``MAX_SCENE_INSPECTIONS`` ``inspect_instance`` calls,
emits at most ``MAX_PLAN_ITEMS`` placement entries, retries overlapping
placements at most ``MAX_OVERLAP_RETRIES`` times, and never invents scene facts.
Every position derives only from the ``Position``/``Size`` data the plugin
reports for real objects; references that cannot be resolved to one unique
instance are reported as missing/ambiguous instead of guessed. All randomness
comes from a seed derived from the goal, so identical inputs always produce the
identical plan.

Convention: the plugin does not expose instance orientation, so "in front of"
uses the documented deterministic default of the +Z global axis, at ground
level (the anchor's own Y). This is a stable convention, not a guess about the
object's facing.

This module is read-only and never changes the project. It mirrors the style of
``cli/intent.py`` (rule-based, standard library only).
"""

import math
import random
import re
import zlib

# --------------------------------------------------------------------------- #
# Bounds (phase 8C: strictly bounded scene understanding / spatial planning)
# --------------------------------------------------------------------------- #

#: Maximum instances collected from the hierarchy before truncation.
MAX_SCENE_OBJECTS = 50

#: Maximum ``inspect_instance`` round-trips issued while planning. Extra
#: references/landmarks beyond this are reported as truncated, not inspected.
MAX_SCENE_INSPECTIONS = 20

#: Maximum placement entries emitted per plan.
MAX_PLAN_ITEMS = 10

#: Maximum overlap-avoidance jitters attempted per candidate placement.
MAX_OVERLAP_RETRIES = 3

#: Maximum spatial relationships parsed from one goal.
MAX_RELATIONS = 4

#: Minimum ground-plane (x, z) separation the planner keeps between placements.
MIN_PLACEMENT_SPACING = 2.0

#: Fixed base seed; the per-plan seed is this XOR a stable hash of the goal so
#: plans are deterministic but differ between different requests.
PLAN_SEED = 0x8C8C2024

#: Fallback run length (world units) used for "along" when the anchor exposes
#: no Size.
_DEFAULT_ALONG_RUN = 40.0

#: Fallback scene bounds used for "spread around the area" when no Baseplate
#: (or other size-bearing landmark) was inspected.
_DEFAULT_AREA_CENTER = (0.0, 0.0, 0.0)
_DEFAULT_AREA_EXTENT = (40.0, 0.0, 40.0)

#: Default item counts per relationship when the goal carries no explicit number.
_DEFAULT_COUNTS = {
    "around": 4,
    "spread": 3,
    "along": 3,
    "near": 1,
    "in_front_of": 1,
    "behind": 1,
    "left_of": 1,
    "right_of": 1,
    "between": 1,
}

#: Deterministic priority order for parsing relationships (spread/around first
#: so "spread ... around X" is read as a scatter, then the directed ones).
_RELATION_PATTERNS = (
    ("between", re.compile(
        r"between(?: the)? ([a-z0-9_]+) and(?: the)? ([a-z0-9_]+)")),
    ("spread", re.compile(
        r"spread(?: the)?(?: [a-z0-9_]+){0,3} around(?: the)? ([a-z0-9_]+)")),
    ("in_front_of", re.compile(r"in front of(?: the)? ([a-z0-9_]+)")),
    ("along", re.compile(r"along(?: the)? ([a-z0-9_]+)")),
    ("around", re.compile(r"around(?: the)? ([a-z0-9_]+)")),
    ("near", re.compile(
        r"(?:near|close to|next to|beside|by the|by)(?: the)? ([a-z0-9_]+)")),
    ("behind", re.compile(r"behind(?: the)? ([a-z0-9_]+)")),
    ("left_of", re.compile(r"(?:to the left of|left of)(?: the)? ([a-z0-9_]+)")),
    ("right_of", re.compile(r"(?:to the right of|right of)(?: the)? ([a-z0-9_]+)")),
)

#: Human label for each relationship kind (used in plan notes).
_RELATION_LABELS = {
    "around": "around",
    "spread": "scattered around",
    "along": "along",
    "in_front_of": "in front of",
    "behind": "behind",
    "left_of": "left of",
    "right_of": "right of",
    "near": "near",
    "between": "between",
}


def effective_relation(relation, anchor):
    """The relationship actually used to place items for ``anchor``.

    "spread" is an adverb, not a distinct placement shape: "spread three trees
    around the house" means *ring the named house*, so it resolves to ``around``.
    Only a ``spread`` anchored on the scene area ("spread these trees around the
    area") stays a scatter across the scene bounds, because there is no object to
    ring. The parsed kind is kept in ``references``; this is the shape the
    planner places with.
    """
    if relation == "spread" and anchor.get("object"):
        return "around"
    return relation

#: Reference-word aliases that map onto known landmark names/classes.
_ALIASES = {
    "spawn": {"names": ("spawnlocation",), "classes": ("spawnlocation",)},
    "spawnlocation": {"names": ("spawnlocation",), "classes": ("spawnlocation",)},
    "spawnpoint": {"names": ("spawnlocation",), "classes": ("spawnlocation",)},
    "spawnpointlocation": {"names": ("spawnlocation",), "classes": ("spawnlocation",)},
    "baseplate": {"names": ("baseplate",), "classes": ("part", "baseplate")},
    "floor": {"names": ("baseplate",), "classes": ("part",)},
    "ground": {"names": ("baseplate",), "classes": ("part",)},
}

_DETERMINERS = frozenset(
    {"the", "a", "an", "our", "my", "your", "its", "his", "her",
     "this", "that", "these", "those", "some", "any", "all"}
)

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


def _normalize(text):
    """Lowercase and strip punctuation (keeps spaces and underscores)."""
    if not text:
        return ""
    return re.sub(r"[^a-z0-9_\s]", "", text.lower())


def _normalize_ref(term):
    """Normalize a reference term and strip leading determiners."""
    tokens = _normalize(term).split()
    tokens = [tok for tok in tokens if tok not in _DETERMINERS]
    return "_".join(tokens)


def _vec3_tuple(value, default=None):
    """Coerce a plugin vec3 dict into an (x, y, z) tuple of floats.

    Returns ``default`` (None) when the value is missing, not a dict, or any
    component is non-numeric, so callers can distinguish "no data" from zero.
    """
    if not isinstance(value, dict):
        return default
    out = []
    for axis in ("x", "y", "z"):
        component = value.get(axis)
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            return default
        out.append(float(component))
    return (out[0], out[1], out[2])


def _vec3_dict(value):
    """Coerce an (x, y, z) tuple into a plugin-style vec3 dict."""
    return {"x": round(value[0], 3), "y": round(value[1], 3), "z": round(value[2], 3)}


def _ground_distance(a, b):
    """Euclidean distance in the ground plane (x, z)."""
    return math.hypot(a[0] - b[0], a[2] - b[2])


def collect_scene_objects(tree, max_objects=MAX_SCENE_OBJECTS):
    """Flatten a bounded ``inspect_hierarchy`` tree into scene objects.

    Returns a list of ``{"name", "class", "path", "parent_path", "child_count"}``
    dicts, in deterministic depth-first order, capped at ``max_objects``.
    """
    objects = []

    def walk(node, parent_path):
        if len(objects) >= max_objects:
            return
        name = node.get("name") or "?"
        path = parent_path + "/" + name if parent_path else name
        objects.append({
            "name": name,
            "class": node.get("className") or "Unknown",
            "path": path,
            "parent_path": parent_path,
            "child_count": len(node.get("children") or []),
        })
        for child in node.get("children") or []:
            walk(child, path)

    for root in tree or []:
        walk(root, "")
    return objects


# --------------------------------------------------------------------------- #
# Reference resolution
# --------------------------------------------------------------------------- #


def resolve_reference(term, objects):
    """Resolve one natural-language reference against the scene object list.

    Returns a dict with ``"kind"`` in {"resolved", "ambiguous", "missing"}:
    - resolved: exactly one object matched ("object" set)
    - ambiguous: several distinct instances matched ("candidates" set, capped)
    - missing: nothing matched
    """
    ref = _normalize_ref(term)
    if not ref:
        return {"kind": "missing", "term": term, "candidates": []}

    def name_key(obj):
        return _normalize(obj.get("name") or "").replace(" ", "_")

    def class_key(obj):
        return _normalize(obj.get("class") or "").replace(" ", "_")

    alias = _ALIASES.get(ref)
    candidates = []
    if alias is not None:
        name_matches = [obj for obj in objects if name_key(obj) in alias["names"]]
        class_matches = [obj for obj in objects if class_key(obj) in alias["classes"]]
        candidates = _unique_paths(name_matches + class_matches)
    if not candidates:
        candidates = _unique_paths([obj for obj in objects if name_key(obj) == ref])
    if not candidates:
        prefix = [obj for obj in objects if ref and name_key(obj).startswith(ref)]
        subset = [obj for obj in objects if ref and ref in name_key(obj)]
        candidates = _unique_paths(prefix) or _unique_paths(subset)
    if not candidates:
        candidates = _unique_paths([obj for obj in objects if class_key(obj) == ref])

    if not candidates:
        return {"kind": "missing", "term": term, "candidates": []}
    if len(candidates) == 1:
        return {"kind": "resolved", "term": term, "object": candidates[0]}
    return {"kind": "ambiguous", "term": term, "candidates": candidates[:5]}


def _unique_paths(objects):
    """Deduplicate a list of object dicts by (path, class), preserving order.

    A bare path can collide across distinct instances (two same-named sibling
    ``Part``s), which must survive as a single *kind* of match rather than be
    collapsed into one silent guess. Keying on the class keeps Part vs Model
    visibly distinct so a name collision stays genuinely ambiguous.
    """
    seen = set()
    out = []
    for obj in objects:
        key = (obj.get("path"), obj.get("class"))
        if key in seen:
            continue
        seen.add(key)
        out.append(obj)
    return out


# --------------------------------------------------------------------------- #
# Goal parsing
# --------------------------------------------------------------------------- #


def extract_relations(goal):
    """Parse spatial relationships from a goal into a bounded, ordered list.

    Each entry is ``{"relation": kind, "terms": [anchor, ...]}``; at most
    ``MAX_RELATIONS`` entries are returned, in deterministic priority order.
    """
    text = _normalize(goal)
    relations = []
    consumed = []
    for kind, pattern in _RELATION_PATTERNS:
        if len(relations) >= MAX_RELATIONS:
            break
        match = pattern.search(text)
        if match is None:
            continue
        start, end = match.span()
        if any(not (end <= other_start or other_end <= start)
               for (other_start, other_end) in consumed):
            # The relationship was already consumed by a higher-priority pattern
            # (e.g. "spread ... around X" is handled as a single scatter, not a
            # second "around" relationship).
            continue
        consumed.append((start, end))
        groups = []
        for group in match.groups():
            term = _normalize_ref(group)
            if term:
                groups.append(term)
        if groups:
            relations.append({"relation": kind, "terms": groups})
    return relations[:MAX_RELATIONS]


def item_count(goal, relation):
    """The number of items requested for ``relation``, bounded to [1, MAX_PLAN_ITEMS].

    Reads the first explicit number in the goal ("3 trees", "five lamps"); falls
    back to a per-relation default otherwise.
    """
    text = _normalize(goal)
    count_match = re.search(r"\b(\d{1,3})\b", text)
    if count_match is not None:
        count = int(count_match.group(1))
    else:
        found = None
        for word, number in _WORD_NUMBERS.items():
            if re.search(r"\b" + word + r"\b", text):
                found = number
                break
        count = found if found is not None else _DEFAULT_COUNTS.get(relation, 1)
    return max(1, min(count, MAX_PLAN_ITEMS))


# --------------------------------------------------------------------------- #
# Spatial placement (deterministic; seeded RNG + overlap avoidance)
# --------------------------------------------------------------------------- #


class _Planner:
    """Deterministic placement engine holding one seed-derived RNG."""

    def __init__(self, anchor_spatial, rng):
        # anchor_spatial: path -> {"position": (x,y,z) or None, "size": (x,y,z) or None}
        self.anchors = anchor_spatial
        self.rng = rng

    def _ground_offset(self, anchor_spatial):
        pos = anchor_spatial["position"]
        size = anchor_spatial["size"]
        if size is not None:
            return max(size[0], size[2]) * 0.5 + MIN_PLACEMENT_SPACING
        return MIN_PLACEMENT_SPACING

    def candidates(self, relation, anchors):
        """Generate ``count`` raw candidate positions for a relationship.

        ``anchors`` is a list of anchor spatial dicts (already resolved); the
        first is the primary anchor. Each anchor carries a ``count`` set by the
        caller. Returns a list of compact (x, y, z) tuples.
        """
        if relation == "between":
            if len(anchors) < 2:
                return []
            return self._between_positions(
                anchors[0], anchors[1], anchors[0].get("count", 1)
            )
        primary = anchors[0]
        count = primary.get("count", _DEFAULT_COUNTS.get(relation, 1))
        if relation == "around":
            return self._around_positions(primary, count)
        if relation == "spread":
            return self._spread_positions(primary, count)
        if relation == "along":
            return self._along_positions(primary, count)
        if relation in ("in_front_of", "behind", "left_of", "right_of"):
            return self._directed_positions(primary, count, relation)
        return self._near_positions(primary, count)

    def _around_positions(self, anchor, count):
        pos = anchor["position"] or (0.0, 0.0, 0.0)
        radius = self._ground_offset(anchor)
        out = []
        for i in range(count):
            angle = (2.0 * math.pi * i) / count + self.rng.uniform(-0.12, 0.12)
            out.append((
                pos[0] + math.cos(angle) * radius,
                pos[1],
                pos[2] + math.sin(angle) * radius,
            ))
        return out

    def _spread_positions(self, anchor, count):
        center = anchor["position"] or _DEFAULT_AREA_CENTER
        size = anchor["size"] or _DEFAULT_AREA_EXTENT
        extent = tuple(max(abs(c), MIN_PLACEMENT_SPACING) for c in size)
        out = []
        for _ in range(count):
            out.append((
                center[0] + self.rng.uniform(-extent[0] / 2.0, extent[0] / 2.0),
                center[1],
                center[2] + self.rng.uniform(-extent[2] / 2.0, extent[2] / 2.0),
            ))
        return out

    def _along_positions(self, anchor, count):
        pos = anchor["position"] or (0.0, 0.0, 0.0)
        size = anchor["size"]
        if size is not None and max(size[0], size[2]) > 0:
            axis = 0 if size[0] >= size[2] else 2
            run = max(abs(size[axis]), MIN_PLACEMENT_SPACING * 2)
        else:
            axis = 0
            run = _DEFAULT_ALONG_RUN
        step = run / count
        start = pos[axis] - run / 2.0 + step / 2.0
        out = []
        for i in range(count):
            along = start + i * step
            if axis == 0:
                out.append((along, pos[1], pos[2]))
            else:
                out.append((pos[0], pos[1], along))
        return out

    def _directed_positions(self, anchor, count, relation):
        pos = anchor["position"] or (0.0, 0.0, 0.0)
        size = anchor["size"]
        axis = 0 if relation in ("left_of", "right_of") else 2
        sign = -1.0 if relation in ("behind", "left_of") else 1.0
        if size is not None and abs(size[axis]) > 0:
            base = abs(size[axis]) * 0.5 + MIN_PLACEMENT_SPACING
        else:
            base = MIN_PLACEMENT_SPACING
        perp = 2 if axis == 0 else 0
        start_x = -((count - 1) * MIN_PLACEMENT_SPACING) / 2.0
        out = []
        for i in range(count):
            along = pos[axis] + sign * base
            lateral = pos[perp] + start_x + i * MIN_PLACEMENT_SPACING
            if axis == 0:
                out.append((along, pos[1], lateral))
            else:
                out.append((lateral, pos[1], along))
        return out

    def _between_positions(self, a, b, count=None):
        pa = a["position"] or (0.0, 0.0, 0.0)
        pb = b["position"] or (0.0, 0.0, 0.0)
        count = count if count is not None else 1
        mid = (
            (pa[0] + pb[0]) / 2.0,
            (pa[1] + pb[1]) / 2.0,
            (pa[2] + pb[2]) / 2.0,
        )
        out = []
        if count <= 1:
            out.append(mid)
            return out
        dx = pb[0] - pa[0]
        dz = pb[2] - pa[2]
        length = math.hypot(dx, dz)
        if length <= 1e-6:
            nx, nz = 0.0, 1.0
        else:
            nx, nz = dz / length, -dx / length
        for i in range(count):
            lateral = (i - (count - 1) / 2.0) * MIN_PLACEMENT_SPACING
            out.append((mid[0] + nx * lateral, mid[1], mid[2] + nz * lateral))
        return out

    def _near_positions(self, anchor, count):
        pos = anchor["position"] or (0.0, 0.0, 0.0)
        out = []
        for _ in range(count):
            angle = self.rng.uniform(0.0, 2.0 * math.pi)
            dist = MIN_PLACEMENT_SPACING + self.rng.uniform(0.0, 2.0)
            out.append((
                pos[0] + math.cos(angle) * dist,
                pos[1],
                pos[2] + math.sin(angle) * dist,
            ))
        return out


def _area_anchor(objects, inspected):
    """The scene-area anchor for "around the area": Baseplate bounds, else a
    deterministic default rectangle. Never invents data - a Baseplate that was
    not inspected yields the documented default bounds."""
    baseplate = next(
        (obj for obj in objects if obj.get("name") == "Baseplate"), None
    )
    if baseplate is not None and baseplate.get("path") in inspected:
        spatial = inspected[baseplate["path"]]
        return {
            "position": spatial["position"],
            "size": spatial["size"],
        }
    return {"position": _DEFAULT_AREA_CENTER, "size": _DEFAULT_AREA_EXTENT}


# --------------------------------------------------------------------------- #
# Plan construction
# --------------------------------------------------------------------------- #


def build_scene_plan(
    goal,
    tree,
    inspector,
    max_inspections=MAX_SCENE_INSPECTIONS,
    max_items=MAX_PLAN_ITEMS,
    seed=None,
):
    """Build a bounded, deterministic placement plan (Phase 8C).

    - ``goal``: the natural-language placement goal ("spread three trees along
      the road").
    - ``tree``: the parsed ``inspect_hierarchy`` tree (list of root nodes with
      ``name``/``className``/``children``).
    - ``inspector``: callable taking ``{"path": ...}`` and returning the plugin
      ``inspect_instance`` payload (or None), used for the bounded spatial read.
    - Returned dict has ``{"result": {...}}`` shape (truthy, agent/direct-call
      friendly). `result` holds the bounded plan: references, inspected
      objects, placement ``entries`` (each with a ``slot`` usable as
      ``insert_asset``'s ``plan_slot``), and human-readable ``issues``.

    Deterministic: the same goal + scene yields the exact same plan.
    """
    if not goal or not isinstance(goal, str):
        goal = ""
    objects = collect_scene_objects(tree)
    objects_truncated = len(objects) >= MAX_SCENE_OBJECTS

    relations = extract_relations(goal)

    # ---- reference resolution -------------------------------------------- #
    references = []
    for relation in relations:
        for term in relation["terms"]:
            resolution = resolve_reference(term, objects)
            references.append({
                "term": term,
                "relation": relation["relation"],
                "kind": resolution["kind"],
                "object": resolution.get("object"),
                "candidates": resolution.get("candidates") or [],
            })

    # ---- bounded spatial inspection --------------------------------------- #
    resolved_paths = []
    for ref in references:
        obj = ref.get("object")
        if ref["kind"] == "resolved" and obj and obj["path"] not in resolved_paths:
            resolved_paths.append(obj["path"])

    landmark_paths = []
    for obj in objects:
        if obj["path"] in resolved_paths:
            continue
        name = _normalize(obj.get("name") or "")
        cls = _normalize(obj.get("class") or "")
        if name in ("spawnlocation", "baseplate") or cls == "spawnlocation":
            landmark_paths.append(obj["path"])

    inspect_order = []
    for path in resolved_paths:
        inspect_order.append(path)
    for path in landmark_paths:
        if path not in inspect_order:
            inspect_order.append(path)

    inspected = {}
    inspections_used = 0
    for path in inspect_order[:max_inspections]:
        if inspections_used >= max_inspections:
            break
        payload = None
        try:
            payload = inspector({"path": path})
        except Exception:
            payload = None
        inspections_used += 1
        spatial = {"position": None, "size": None}
        if payload and payload.get("ok"):
            result = payload.get("result") or {}
            properties = result.get("properties") or {}
            spatial["position"] = _vec3_tuple(properties.get("Position"))
            spatial["size"] = _vec3_tuple(properties.get("Size"))
            if obj_meta := next(
                (o for o in objects if o["path"] == path), None
            ):
                spatial["object"] = dict(obj_meta)
        inspected[path] = spatial
    inspections_truncated = len(inspect_order) > max_inspections

    # ---- placement construction ------------------------------------------- #
    if seed is None:
        rng_seed = PLAN_SEED ^ (zlib.crc32(goal.encode("utf-8")) & 0xFFFFFFFF)
    else:
        rng_seed = seed
    rng = random.Random(rng_seed)

    items_remaining = max_items
    entries = []
    issues = []
    slot_index = 0

    # Occupied ground centers start with every inspected anchor, so the planner
    # keeps new placements clear of existing scene objects. Each entry is
    # ``(path, point)`` where ``path`` is the scene object the point came from
    # (``None`` for a placement this plan already made). An anchor is only an
    # obstacle to relationships that do *not* anchor on it - "along the road"
    # deliberately puts items on the road's own center line.
    occupied = [
        (path, spatial["position"])
        for path, spatial in inspected.items()
        if spatial.get("position") is not None
    ]

    for relation in relations:
        if items_remaining <= 0:
            break
        count = item_count(goal, relation["relation"])

        area_keywords = ("area", "workspace", "scene", "map")
        anchor_spatials = []
        for ref in references:
            if ref["relation"] != relation["relation"]:
                continue
            term = ref.get("term") or ""
            if relation["relation"] in ("around", "spread") and \
                    _normalize_ref(term) in area_keywords:
                # "the area" is handled by the scene-area fallback below; it is
                # a bounded documented default, not an invented scene fact.
                continue
            if ref["kind"] != "resolved":
                message = "no unique object for {0!r} ({1} reference: {2})".format(
                    term, relation["relation"],
                    "ambiguous" if ref["kind"] == "ambiguous" else "missing",
                )
                if message not in issues:
                    issues.append("Skipped {0}: {1}".format(
                        _RELATION_LABELS.get(relation["relation"], relation["relation"]),
                        message,
                    ))
                continue
            path = ref["object"].get("path")
            if path not in inspected:
                issues.append(
                    "Skipped {0}: reference {1!r} could not be inspected "
                    "(inspection cap reached)".format(
                        _RELATION_LABELS.get(relation["relation"], relation["relation"]),
                        term,
                    )
                )
                continue
            spatial = dict(inspected[path])
            spatial["count"] = count
            anchor_spatials.append(spatial)

        if not anchor_spatials and relation["relation"] in ("around", "spread"):
            term = relation["terms"][0]
            if _normalize_ref(term) in area_keywords:
                area = _area_anchor(objects, inspected)
                area["count"] = count
                anchor_spatials = [area]

        if not anchor_spatials:
            continue

        planner = _Planner(inspected, rng)
        shape = effective_relation(relation["relation"], anchor_spatials[0])
        label = _RELATION_LABELS.get(shape, shape)
        candidates = planner.candidates(shape, anchor_spatials)
        own_paths = {
            anchor["object"]["path"]
            for anchor in anchor_spatials
            if anchor.get("object")
        }

        for candidate in candidates:
            if items_remaining <= 0:
                break
            final_pos = candidate
            chosen = None
            for attempt in range(MAX_OVERLAP_RETRIES + 1):
                conflict = False
                for path, point in occupied:
                    if path is not None and path in own_paths:
                        continue
                    if _ground_distance(final_pos, point) < MIN_PLACEMENT_SPACING:
                        conflict = True
                        break
                if not conflict:
                    chosen = final_pos
                    break
                final_pos = (
                    candidate[0] + rng.uniform(-0.8, 0.8),
                    candidate[1],
                    candidate[2] + rng.uniform(-0.8, 0.8),
                )
            if chosen is None:
                issues.append(
                    "Skipped one {0} placement: no collision-free spot after "
                    "{1} retries".format(label, MAX_OVERLAP_RETRIES)
                )
                continue
            slot_index += 1
            occupied.append((None, chosen))
            anchor_label = "the area" if not anchor_spatials[0].get("object") \
                else anchor_spatials[0]["object"].get("name", "?")
            entries.append({
                "slot": "item_{0}".format(slot_index),
                "item_index": slot_index,
                "reference": anchor_spatials[0].get("object", {}).get("path"),
                "reference_name": anchor_label,
                "relation": shape,
                "position": _vec3_dict(chosen),
                "note": "Item {0} placed {1} {2}".format(
                    slot_index, label, anchor_label,
                ),
            })
            items_remaining -= 1

    unresolved = [
        {"term": ref["term"], "relation": ref["relation"], "kind": ref["kind"]}
        for ref in references if ref["kind"] != "resolved"
    ]

    inspected_objects = []
    for path, spatial in inspected.items():
        obj_meta = spatial.get("object") or {"path": path, "name": path.split("/")[-1]}
        inspected_objects.append({
            "name": obj_meta.get("name"),
            "class": obj_meta.get("class"),
            "path": path,
            "position": _vec3_dict(spatial["position"]) if spatial["position"] else None,
            "size": _vec3_dict(spatial["size"]) if spatial["size"] else None,
        })

    result = {
        "goal": goal,
        "bounded": {
            "plan_seed": PLAN_SEED,
            "seed_derived": bool(seed is None),
            "objects_considered": len(objects),
            "objects_max": MAX_SCENE_OBJECTS,
            "objects_truncated": objects_truncated,
            "inspections_used": inspections_used,
            "inspections_max": max_inspections,
            "inspections_truncated": inspections_truncated,
            "items": len(entries),
            "items_max": max_items,
            "references": len(references),
        },
        "references": [
            {
                "term": ref["term"],
                "relation": ref["relation"],
                "kind": ref["kind"],
                "path": ref["object"].get("path") if ref["kind"] == "resolved" else None,
            }
            for ref in references
        ],
        "unresolved_references": unresolved,
        "inspected_objects": inspected_objects,
        "entries": entries,
        "issues": issues,
    }
    return {"result": result}