"""Phase 9B: natural-language build intent and task decomposition.

``decompose_intent`` translates higher-level build/edit requests into a
structured, bounded plan that uses only the tools RBXForge already implements.
It is intentionally lightweight and rule-based: it recognizes a small set of
action verbs, target structures, spatial references, and style/size modifiers,
then emits a plan containing only actions the current toolset can perform.
Unsupported capabilities are reported explicitly rather than hallucinated.
"""

import re

# Action verbs the intent layer understands.  Verbs can appear in multiple
# sets because context (target, reference) disambiguates them.
_BUILD_VERBS = {"build", "create", "construct", "spawn", "place"}
_EDIT_VERBS = {"turn", "change", "convert", "transform", "make", "modify",
               "detail", "upgrade", "expand", "renovate"}
_ADD_VERBS = {"add", "attach", "append", "extend"}

# Structures we can decompose into concrete parts.  Each entry defines the
# default parts produced when building that structure from scratch.
_STRUCTURES = {
    "shop": {
        "parts": ["Floor", "Walls", "Roof", "Sign", "Counter"],
        "category": "building",
    },
    "house": {
        "parts": ["Floor", "Walls", "Roof", "Door", "Window"],
        "category": "building",
    },
    "garage": {
        "parts": ["Floor", "Walls", "Roof", "Door"],
        "category": "building",
    },
    "room": {
        "parts": ["Floor", "Walls", "Ceiling"],
        "category": "building",
    },
    "tower": {
        "parts": ["Base", "MidSection", "Top"],
        "category": "building",
    },
    "bridge": {
        "parts": ["Deck", "PillarA", "PillarB"],
        "category": "structure",
    },
}

# Style/size modifiers that map to create_part-compatible properties.
_STYLE_MAP = {
    "modern": {"material": "SmoothPlastic", "color": "gray"},
    "wooden": {"material": "Wood", "color": "red"},
    "medieval": {"material": "Slate", "color": "gray"},
    "stone": {"material": "Slate", "color": "gray"},
    "metal": {"material": "Metal", "color": "gray"},
    "neon": {"material": "Neon", "color": "blue"},
    "red": {"color": "red"},
    "blue": {"color": "blue"},
    "green": {"color": "green"},
    "yellow": {"color": "yellow"},
    "white": {"color": "white"},
    "black": {"color": "black"},
    "gray": {"color": "gray"},
    "small": {"size_factor": 0.7},
    "big": {"size_factor": 1.4},
    "large": {"size_factor": 1.6},
    "tiny": {"size_factor": 0.5},
}

# Capabilities the current toolset cannot perform.  Requests mentioning these
# are flagged as unsupported instead of being silently ignored.
_UNSUPPORTED_TERMS = {
    "particle", "particles", "terrain", "lighting", "skybox", "animation",
    "animations", "rig", "rigging", "mesh", "shirt",
    "pants", "decal", "texture", "textures", "paint", "painting",
}

# Supported create_part colors and materials for validation.
_SUPPORTED_COLORS = {"red", "blue", "green", "yellow", "white", "black", "gray"}
_SUPPORTED_MATERIALS = {
    "Plastic", "SmoothPlastic", "Neon", "Wood", "WoodPlanks", "Metal",
    "DiamondPlate", "Concrete", "Brick", "Glass", "Granite", "Marble",
    "Slate", "Sand", "Fabric", "Grass", "Ice",
}

# Maximum number of actionable steps the intent layer will ever emit.
# This aligns with the plan_build limit and the build-mode tool budget.
_MAX_PLAN_STEPS = 5


def _normalize(text):
    """Lowercase and strip punctuation for matching."""
    if not text:
        return ""
    return re.sub(r"[^a-z0-9_\s]", "", text.lower())


def _tokens(text):
    """Split text into tokens, preserving multi-word phrases for spatial/asset matching."""
    normalized = _normalize(text)
    # Merge common multi-word phrases before splitting
    phrase_merges = [
        ("in front", "IN_FRONT"),
        ("behind back", "BEHIND_BACK"),
        ("above head", "ABOVE_HEAD"),
        ("below waist", "BELOW_WAIST"),
        ("spawn location", "SPAWN_LOCATION"),
        ("house model", "HOUSE_MODEL"),
        ("tree asset", "TREE_ASSET"),
        ("lamp asset", "LAMP_ASSET"),
        ("bench asset", "BENCH_ASSET"),
        ("road asset", "ROAD_ASSET"),
        ("nearby", "NEARBY"),
        ("next to", "NEXT_TO"),
    ]
    # Process phrases: replace spaces with a marker, then split, then reconstruct
    # Simple approach: just normalize and split; callers handle phrase matching
    return normalized.split()


def _find_reference(tokens, scene_summary):
    """Find an existing object in the scene summary referenced by the request.

    Looks for patterns like "the house", "this room", "existing shop",
    "near the tree", "beside SpawnLocation", "in front of the house",
    "behind the shed", "above the platform", "between the two buildings".
    Returns the first matching landmark/model/group entry or None.
    """
    if not scene_summary:
        return None

    reference_indicators = {
        "the", "this", "that", "existing", "near", "beside",
        "next to", "by", "in front of", "behind", "above",
        "below", "between", "nearby"
    }
    candidates = []
    for group in ("landmarks", "models", "groups", "relevant"):
        for item in scene_summary.get(group) or []:
            name = item.get("name") or ""
            if not name:
                continue
            candidates.append((name.lower(), item))

    # Strategy 1: Prefer matches preceded by a reference indicator in the token stream.
    for i, tok in enumerate(tokens):
        if tok in reference_indicators:
            # Check for multi-word phrases like "in front of", "behind", "above", "below", "between"
            if tok == "in" and i + 1 < len(tokens) and tokens[i + 1] == "front" and i + 2 < len(tokens) and tokens[i + 2] == "of":
                # "in front of <object>"
                for name, item in candidates:
                    name_lower = name.lower()
                    # Check if the object name appears after "in front of"
                    remaining = tokens[i + 4:]
                    if any(tok == name_lower.split()[0] if name_lower.split() else '' in remaining for tok in remaining):
                        # More robust: check if any candidate name token appears after the phrase
                        for candidate_name, candidate_item in candidates:
                            c_tokens = candidate_name.lower().split()
                            if len(c_tokens) <= len(remaining):
                                if all(tok in remaining for tok in c_tokens):
                                    return candidate_item
                            # Also check if the full name appears as a substring of remaining tokens
                            remaining_str = ' '.join(remaining)
                            if candidate_name.lower() in remaining_str:
                                return candidate_item

            elif tok == "behind" and i + 1 < len(tokens):
                # "behind <object>"
                for name, item in candidates:
                    name_lower = name.lower()
                    remaining = tokens[i + 2:]
                    # Check if object name appears after "behind"
                    if name_lower in remaining or any(
                        tok == name_lower.split()[0] if name_lower.split() else '' in remaining
                        for tok in remaining
                    ):
                        return item

            elif tok == "above" and i + 1 < len(tokens):
                # "above <object>"
                for name, item in candidates:
                    name_lower = name.lower()
                    remaining = tokens[i + 2:]
                    if name_lower in remaining or any(
                        tok == name_lower.split()[0] if name_lower.split() else '' in remaining
                        for tok in remaining
                    ):
                        return item

            elif tok == "below" and i + 1 < len(tokens):
                # "below <object>"
                for name, item in candidates:
                    name_lower = name.lower()
                    remaining = tokens[i + 2:]
                    if name_lower in remaining or any(
                        tok == name_lower.split()[0] if name_lower.split() else '' in remaining
                        for tok in remaining
                    ):
                        return item

            elif tok == "between" and i + 2 < len(tokens):
                # "between <object1> and <object2>"
                # Simple heuristic: both objects should appear after "between"
                for name, item in candidates:
                    name_lower = name.lower()
                    remaining = tokens[i + 1:]
                    names_in_remaining = []
                    for candidate_name, _ in candidates:
                        c_lower = candidate_name.lower()
                        if c_lower in remaining:
                            names_in_remaining.append(c_lower)
                    if len(names_in_remaining) >= 2:
                        return item

            else:
                # Standard single-word reference indicator: "near", "beside", "next to", "by"
                for name, item in candidates:
                    name_lower = name.lower()
                    # Check if the object name appears after the indicator
                    window_start = i + 1
                    window = tokens[window_start:window_start + len(name_lower.split())]
                    if window == name_lower.split():
                        return item
                    # Allow compound names like "big tree" split across tokens
                    name_tokens = name_lower.split()
                    if len(name_tokens) > 1:
                        window = tokens[i + 1:i + 1 + len(name_tokens)]
                        if window == name_tokens:
                            return item

    # Strategy 2: Fallback - direct name match anywhere in the request.
    for name, item in candidates:
        if name in tokens:
            return item
        name_tokens = name.split()
        if len(name_tokens) > 1 and any(
            tokens[j:j + len(name_tokens)] == name_tokens
            for j in range(len(tokens) - len(name_tokens) + 1)
        ):
            return item

    return None


def _find_spawn_location(scene_summary):
    """Return the SpawnLocation landmark if present."""
    for item in scene_summary.get("landmarks") or []:
        if item.get("name") == "SpawnLocation" or item.get("class") == "SpawnLocation":
            return item
    return None


def _extract_target(tokens):
    """Find a known structure type or asset keyword in the request tokens."""
    # Check autonomous orchestration keywords first
    if "orchestrate" in tokens or "orchestration" in tokens or "lifecycle" in tokens:
        return "orchestrate_scene"
    # Check asset bundle pipeline keywords before generic asset search
    if "bundle" in tokens or "bundling" in tokens or "pipeline" in tokens:
        return "bundle_assets"
    # Check asset search/recommend keywords first
    if "asset" in tokens or "assets" in tokens:
        return "asset"
    # First check known structures (shop, house, garage, etc.)
    for name in _STRUCTURES:
        if name in tokens:
            return name
    # Accept plural-ish forms.
    if "shops" in tokens:
        return "shop"
    if "houses" in tokens:
        return "house"
    if "garages" in tokens:
        return "garage"
    if "rooms" in tokens:
        return "room"
    if "towers" in tokens:
        return "tower"
    if "bridges" in tokens:
        return "bridge"
    # Then check UI keywords
    ui_keywords = {"ui", "gui", "hud", "screen", "screengui"}
    for kw in ui_keywords:
        if kw in tokens:
            return "ui"
    # Then check folder and model keywords
    if "folder" in tokens or "folders" in tokens:
        return "folder"
    if "model" in tokens or "models" in tokens:
        return "model"
    # Then check script keywords
    if "script" in tokens or "scripts" in tokens:
        return "script"
    # Then check remote keywords
    if "remote" in tokens or "remoteevent" in tokens or "remotefunction" in tokens or "remotes" in tokens:
        return "remote"
    # Then check luau keywords
    if "luau" in tokens or "evaluate" in tokens or "eval" in tokens:
        return "luau"
    # Then check checkpoint keywords
    if "checkpoint" in tokens or "checkpoints" in tokens or "snapshot" in tokens or "snapshots" in tokens:
        return "checkpoint"
    # Then check history, undo, and redo keywords
    if "undo" in tokens or "revert" in tokens:
        return "undo"
    if "redo" in tokens:
        return "redo"
    if "history" in tokens:
        return "history"
    # Then check lint keywords
    if "lint" in tokens or "linting" in tokens:
        return "lint"
    # Then check profile and performance diagnostics keywords
    if "profile" in tokens or "profiling" in tokens or "performance" in tokens or "budget" in tokens or "budgets" in tokens:
        return "profile"
    # Then check repair and scene auto-healing keywords
    if "repair" in tokens or "heal" in tokens or "autofix" in tokens or "fix" in tokens:
        return "repair"
    # Then check package export keywords
    if "export" in tokens:
        return "export_package"
    # Then check package import keywords
    if "import" in tokens:
        return "import_package"
    # Then check sync session keywords
    if "sync" in tokens or "synchronize" in tokens or "synchronise" in tokens:
        return "sync_session"
    # Then check operational lock keywords
    if "lock" in tokens or "unlock" in tokens or "locking" in tokens:
        return "sync_lock"
    # Then check asset bundle pipeline keywords
    if "bundle" in tokens or "bundling" in tokens or "pipeline" in tokens:
        return "bundle_assets"
    # Then check marketplace asset keywords
    asset_keywords = {"bench", "lamp", "tree", "sign", "chair", "table", "crate"}
    for kw in asset_keywords:
        if kw in tokens:
            return kw
    return None


def _extract_style(tokens):
    """Extract style/size modifiers that map to supported create_part props."""
    style = {"size_factor": 1.0}
    for tok in tokens:
        if tok in _STYLE_MAP:
            style.update(_STYLE_MAP[tok])
    return style


def _check_unsupported(tokens):
    """Return a list of unsupported capabilities mentioned in the request."""
    found = []
    for tok in tokens:
        if tok in _UNSUPPORTED_TERMS:
            found.append(tok)
    return sorted(set(found))


def _position_for_step(index, size_factor, reference_item, total_steps):
    """Produce a deterministic, illustrative position for a plan step.

    Positions are relative to a default origin when no reference is known.
    Spatial constraints (returned separately) describe the intended placement
    relative to real scene objects; execution can refine positions after
    inspecting the reference object.
    """
    base = {"x": 0, "y": 0, "z": 0}
    if reference_item:
        # Place slightly offset from the reference object's path.
        base = {"x": 5, "y": 0, "z": 5}

    spacing = 4 * size_factor
    offsets = [
        {"x": 0, "y": 0, "z": 0},
        {"x": 0, "y": spacing, "z": 0},
        {"x": 0, "y": spacing * 2, "z": 0},
        {"x": spacing, "y": spacing, "z": 0},
        {"x": -spacing, "y": spacing / 2, "z": 0},
    ]
    off = offsets[index % len(offsets)]
    return {
        "x": base["x"] + off["x"],
        "y": base["y"] + off["y"],
        "z": base["z"] + off["z"],
    }


def _size_for_part(part_name, size_factor):
    """Return an illustrative size for a named structural part."""
    part_lower = part_name.lower()
    if "floor" in part_lower or "deck" in part_lower or "base" in part_lower:
        return {"x": 12 * size_factor, "y": 1, "z": 12 * size_factor}
    if "wall" in part_lower or "walls" in part_lower:
        return {"x": 12 * size_factor, "y": 8 * size_factor, "z": 1}
    if "roof" in part_lower or "ceiling" in part_lower or "top" in part_lower:
        return {"x": 13 * size_factor, "y": 1, "z": 13 * size_factor}
    if "door" in part_lower:
        return {"x": 4 * size_factor, "y": 6 * size_factor, "z": 1}
    if "window" in part_lower:
        return {"x": 3 * size_factor, "y": 3 * size_factor, "z": 1}
    if "sign" in part_lower:
        return {"x": 4 * size_factor, "y": 2 * size_factor, "z": 1}
    if "counter" in part_lower or "shelf" in part_lower:
        return {"x": 6 * size_factor, "y": 2 * size_factor, "z": 2 * size_factor}
    if "pillar" in part_lower:
        return {"x": 2 * size_factor, "y": 10 * size_factor, "z": 2 * size_factor}
    return {"x": 4 * size_factor, "y": 4 * size_factor, "z": 4 * size_factor}


def _build_actions(structure, style, reference_item):
    """Generate create_part actions for a structure template."""
    parts = _STRUCTURES[structure]["parts"]
    size_factor = style.get("size_factor", 1.0)
    actions = []
    for idx, part in enumerate(parts[:_MAX_PLAN_STEPS]):
        args = {
            "name": part,
            "position": _position_for_step(idx, size_factor, reference_item, len(parts)),
            "size": _size_for_part(part, size_factor),
            "anchored": True,
            "can_collide": True,
        }
        color = style.get("color")
        if color in _SUPPORTED_COLORS:
            args["color"] = color
        material = style.get("material")
        if material in _SUPPORTED_MATERIALS:
            args["material"] = material

        depends_on = []
        if idx > 0:
            # Simple vertical dependency chain for structural parts.
            depends_on.append(idx - 1)

        actions.append({
            "tool": "create_part",
            "arguments": args,
            "reason": "{0} for the {1}".format(part, structure),
            "depends_on": depends_on,
        })
    return actions


def _detail_actions(reference_item, style):
    """Generate create_part actions that add detail around an existing object."""
    size_factor = style.get("size_factor", 1.0)
    parts = ["Trim", "Window", "Awning"] if "shop" in (reference_item or {}).get("name", "").lower() else ["Trim", "Window", "PorchLight"]
    actions = []
    for idx, part in enumerate(parts[:_MAX_PLAN_STEPS]):
        args = {
            "name": part,
            "position": _position_for_step(idx, size_factor, reference_item, len(parts)),
            "size": _size_for_part(part, size_factor),
            "anchored": True,
            "can_collide": True,
        }
        color = style.get("color")
        if color in _SUPPORTED_COLORS:
            args["color"] = color
        material = style.get("material")
        if material in _SUPPORTED_MATERIALS:
            args["material"] = material
        actions.append({
            "tool": "create_part",
            "arguments": args,
            "reason": "add {0} detail".format(part),
            "depends_on": [],
        })
    return actions


def _convert_actions(target, reference_item, style):
    """Generate actions for converting an existing object into a new use.

    Keeps the reference object and adds the functional pieces the current
    toolset can actually create.
    """
    size_factor = style.get("size_factor", 1.0)
    actions = []
    if "weapon" in target or "shop" in target:
        parts = ["WeaponCounter", "WeaponRack", "Sign"]
    elif "house" in target or "room" in target:
        parts = ["Window", "Door", "Trim"]
    else:
        parts = ["Counter", "Sign"]
    for idx, part in enumerate(parts[:_MAX_PLAN_STEPS - 1]):
        args = {
            "name": part,
            "position": _position_for_step(idx, size_factor, reference_item, len(parts)),
            "size": _size_for_part(part, size_factor),
            "anchored": True,
            "can_collide": True,
        }
        color = style.get("color")
        if color in _SUPPORTED_COLORS:
            args["color"] = color
        material = style.get("material")
        if material in _SUPPORTED_MATERIALS:
            args["material"] = material
        actions.append({
            "tool": "create_part",
            "arguments": args,
            "reason": "convert space into a {0}".format(target),
            "depends_on": [],
        })
    return actions


def classify_intent(request):
    """Classify a natural-language request into a lightweight intent sketch."""
    tokens = _tokens(request)
    if not tokens:
        return {"action": "ambiguous", "target": None, "reference": None,
                "modifiers": [], "confidence": 0.0}

    unsupported = _check_unsupported(tokens)
    if unsupported:
        return {"action": "unsupported", "target": None, "reference": None,
                "modifiers": unsupported, "confidence": 1.0}

    has_build = any(t in _BUILD_VERBS for t in tokens)
    has_edit = any(t in _EDIT_VERBS for t in tokens)
    has_add = any(t in _ADD_VERBS for t in tokens)
    target = _extract_target(tokens)
    style = _extract_style(tokens)
    modifiers = [k for k in style if k != "size_factor"]

    if target == "luau":
        return {"action": "query", "target": "luau", "reference": None,
                "modifiers": modifiers, "confidence": 0.9}

    if target == "checkpoint":
        action = "edit" if any(t in ("restore", "revert", "rollback", "load") for t in tokens) else "build"
        return {"action": action, "target": "checkpoint", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "asset":
        return {"action": "query", "target": "asset", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "undo":
        return {"action": "edit", "target": "undo", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "redo":
        return {"action": "edit", "target": "redo", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "history":
        return {"action": "query", "target": "history", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "lint":
        return {"action": "query", "target": "lint", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "profile":
        return {"action": "query", "target": "profile", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "repair":
        return {"action": "mutate", "target": "repair", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "export_package":
        return {"action": "query", "target": "export_package", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "import_package":
        return {"action": "mutate", "target": "import_package", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "sync_session":
        return {"action": "query", "target": "sync_session", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "sync_lock":
        return {"action": "mutate", "target": "sync_lock", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "bundle_assets":
        return {"action": "query", "target": "bundle_assets", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    if target == "orchestrate_scene":
        return {"action": "mutate", "target": "orchestrate_scene", "reference": None,
                "modifiers": modifiers, "confidence": 0.95}

    # Disambiguate "make": build if a new structure is mentioned, edit if an
    # existing reference is implied and no new structure type is given.
    if not has_build and not has_edit and not has_add:
        if target:
            has_build = True
        else:
            return {"action": "ambiguous", "target": None, "reference": None,
                    "modifiers": modifiers, "confidence": 0.3}

    # An explicit "add <structure> to <existing>" is treated as a build/add.
    if has_add and target:
        return {"action": "build", "target": target, "reference": None,
                "modifiers": modifiers, "confidence": 0.9}

    # Edit/conversion when we have an existing reference but no new structure.
    if has_edit and not target:
        return {"action": "edit", "target": None, "reference": "implied",
                "modifiers": modifiers, "confidence": 0.7}

    # Build a new structure.
    if has_build and target:
        return {"action": "build", "target": target, "reference": None,
                "modifiers": modifiers, "confidence": 0.9}

    # Edit/conversion of an existing object into a new structure.
    if has_edit and target:
        return {"action": "edit", "target": target, "reference": "implied",
                "modifiers": modifiers, "confidence": 0.8}

    return {"action": "ambiguous", "target": target, "reference": None,
            "modifiers": modifiers, "confidence": 0.4}


def decompose_intent(request, scene_summary=None):
    """Translate a natural-language request into a bounded, structured plan.

    ``scene_summary`` is the dict returned by ``analyze_scene`` (the ``result``
    field).  The returned plan contains only actions the current toolset can
    perform; unsupported capabilities are reported in
    ``unsupported_capabilities``.
    """
    scene_summary = scene_summary or {}
    tokens = _tokens(request)
    classification = classify_intent(request)
    action = classification["action"]
    target = classification["target"]
    style = _extract_style(tokens)
    reference_item = _find_reference(tokens, scene_summary)

    # Spatial default: if the user said "here" and a SpawnLocation exists, use it.
    if "here" in tokens and not reference_item:
        reference_item = _find_spawn_location(scene_summary)

    if action == "unsupported":
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "unsupported",
                "reference_objects": [],
                "required_actions": [],
                "dependencies": [],
                "spatial_constraints": [],
                "verification_criteria": [],
                "unsupported_capabilities": classification["modifiers"],
                "note": "These requested capabilities are not available yet.",
            },
        }

    if action == "ambiguous":
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "ambiguous",
                "reference_objects": [],
                "required_actions": [],
                "dependencies": [],
                "spatial_constraints": [],
                "verification_criteria": [],
                "unsupported_capabilities": [],
                "note": "The request is too vague. Try specifying a structure "
                        "(shop, house, garage, room) and a location.",
            },
        }

    # Build/add: create a new structure from a template.
    # If the target is a marketplace asset keyword, handle via insert_asset instead.
    asset_keywords = {"bench", "lamp", "tree", "sign", "chair", "table", "crate"}
    is_asset_target = target in asset_keywords

    if target == "ui":
        ui_name = "GameUI"
        actions = [
            {
                "tool": "create_ui",
                "arguments": {
                    "name": ui_name,
                    "type": "ScreenGui",
                    "parent_path": "StarterGui",
                    "enabled": True,
                },
                "reason": "Root ScreenGui container for player interface",
                "depends_on": [],
            },
            {
                "tool": "create_ui",
                "arguments": {
                    "name": "MainFrame",
                    "type": "Frame",
                    "parent_path": "StarterGui/" + ui_name,
                    "visible": True,
                },
                "reason": "Container frame for UI layout",
                "depends_on": [0],
            },
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "build",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": ["StarterGui container"],
                "verification_criteria": ["every created ui element exists"],
                "unsupported_capabilities": [],
                "note": "Ready to build UI using create_ui steps.",
            },
        }

    if target == "folder":
        folder_name = "Props"
        m = re.search(r"(?:named|called)\s+([A-Za-z0-9_]+)", request, re.IGNORECASE)
        if m:
            folder_name = m.group(1)
        actions = [
            {
                "tool": "create_folder",
                "arguments": {
                    "name": folder_name,
                    "parent_path": "Workspace",
                },
                "reason": "Folder container for organizing instances",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "build",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": ["Workspace container"],
                "verification_criteria": ["created folder exists at target path"],
                "unsupported_capabilities": [],
                "note": "Ready to create folder using create_folder step.",
            },
        }

    if target == "model":
        model_name = "PropModel"
        m = re.search(r"(?:named|called)\s+([A-Za-z0-9_]+)", request, re.IGNORECASE)
        if m:
            model_name = m.group(1)
        actions = [
            {
                "tool": "create_model",
                "arguments": {
                    "name": model_name,
                    "parent_path": "Workspace",
                },
                "reason": "Model container for grouping parts",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "build",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": ["Workspace container"],
                "verification_criteria": ["created model exists at target path"],
                "unsupported_capabilities": [],
                "note": "Ready to create model using create_model step.",
            },
        }

    if target == "script":
        script_path = "ServerScriptService/GameManager"
        m = re.search(r"(?:at|in|named|called)\s+([A-Za-z0-9_/.]+)", request, re.IGNORECASE)
        if m:
            val = m.group(1)
            if "/" in val or "." in val:
                script_path = val.replace(".", "/")
            else:
                script_path = "ServerScriptService/" + val

        mode = "append" if "append" in tokens else "replace"
        source = 'print("Updated script logic")\n'
        actions = [
            {
                "tool": "modify_script",
                "arguments": {
                    "path": script_path,
                    "source": source,
                    "mode": mode,
                },
                "reason": "Update script source code with requested logic",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "edit",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": [],
                "verification_criteria": ["script at target path exists with updated source"],
                "unsupported_capabilities": [],
                "note": "Ready to modify script using modify_script step.",
            },
        }

    if target == "remote":
        remote_name = "GameEvent"
        m = re.search(r"(?:named|called)\s+([A-Za-z0-9_]+)", request, re.IGNORECASE)
        if m:
            remote_name = m.group(1)
        remote_type = "RemoteFunction" if ("function" in tokens or "remotefunction" in tokens) else "RemoteEvent"
        actions = [
            {
                "tool": "create_remote",
                "arguments": {
                    "name": remote_name,
                    "type": remote_type,
                    "parent_path": "ReplicatedStorage",
                },
                "reason": "Create client-server communication remote",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "build",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": ["ReplicatedStorage container"],
                "verification_criteria": ["created remote exists at target path"],
                "unsupported_capabilities": [],
                "note": "Ready to create remote using create_remote step.",
            },
        }

    if target == "luau":
        code = "return #workspace:GetChildren()"
        m = re.search(r"(?:code|snippet|run|eval|evaluate)\s*[:=]?\s*[\"']([^\"']+)[\"']", request)
        if m:
            code = m.group(1)
        actions = [
            {
                "tool": "run_luau",
                "arguments": {
                    "code": code,
                    "description": "Execute Luau snippet in Studio",
                },
                "reason": "Execute Luau query or code in Roblox Studio",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": [],
                "verification_criteria": ["code snippet executed and output returned"],
                "unsupported_capabilities": [],
                "note": "Ready to execute Luau snippet using run_luau step.",
            },
        }

    if target == "checkpoint":
        cp_name = "initial_scene"
        m = re.search(r"(?:named|called)\s+([A-Za-z0-9_]+)", request, re.IGNORECASE)
        if m:
            cp_name = m.group(1)
        is_restore = action == "edit" or any(t in ("restore", "revert", "rollback", "load") for t in tokens)
        if is_restore:
            actions = [
                {
                    "tool": "restore_checkpoint",
                    "arguments": {"name": cp_name},
                    "reason": "Restore scene hierarchy from named checkpoint",
                    "depends_on": [],
                }
            ]
            note = "Ready to restore scene from checkpoint."
            crit = ["scene restored to checkpoint state"]
        else:
            actions = [
                {
                    "tool": "save_checkpoint",
                    "arguments": {
                        "name": cp_name,
                        "target_path": "Workspace",
                    },
                    "reason": "Save scene hierarchy state to named checkpoint",
                    "depends_on": [],
                }
            ]
            note = "Ready to save scene checkpoint."
            crit = ["checkpoint snapshot saved"]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "edit" if is_restore else "build",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": [],
                "verification_criteria": crit,
                "unsupported_capabilities": [],
                "note": note,
            },
        }

    if target == "asset":
        verified_only = any(t in ("verified", "trusted", "official") for t in tokens)
        ignore_words = {
            "find", "search", "recommend", "suggest", "verified", "trusted",
            "official", "assets", "asset", "for", "the", "a", "an", "marketplace",
            "store", "creator", "model", "models", "with", "only"
        }
        query_words = [t for t in tokens if t not in ignore_words]
        query_str = " ".join(query_words) if query_words else "shop"
        actions = [
            {
                "tool": "recommend_assets",
                "arguments": {
                    "query": query_str,
                    "verified_only": verified_only,
                },
                "reason": "Recommend Creator Store assets matching request",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": [],
                "verification_criteria": ["assets recommended from Creator Store"],
                "unsupported_capabilities": [],
                "note": "Ready to recommend assets using recommend_assets step.",
            },
        }

    if target == "undo":
        actions = [
            {
                "tool": "history_undo",
                "arguments": {},
                "reason": "Undo the most recent scene mutation",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "edit",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["previous scene state restored"],
                "unsupported_capabilities": [],
                "note": "Ready to undo last change using history_undo step.",
            },
        }

    if target == "redo":
        actions = [
            {
                "tool": "history_redo",
                "arguments": {},
                "reason": "Redo the most recent undone scene mutation",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "edit",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["undone scene state reapplied"],
                "unsupported_capabilities": [],
                "note": "Ready to redo change using history_redo step.",
            },
        }

    if target == "history":
        actions = [
            {
                "tool": "history_summary",
                "arguments": {"limit": 10},
                "reason": "Query recent scene history transactions",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["session history retrieved"],
                "unsupported_capabilities": [],
                "note": "Ready to inspect session history using history_summary step.",
            },
        }

    if target == "lint":
        target_path = "Workspace"
        m = re.search(r"(?:in|at|for|under)\s+([A-Za-z0-9_/]+)", request)
        if m:
            target_path = m.group(1).strip()
        actions = [
            {
                "tool": "lint_project",
                "arguments": {"target_path": target_path},
                "reason": "Perform static analysis and linting across project",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["static linting completed"],
                "unsupported_capabilities": [],
                "note": "Ready to lint project using lint_project step.",
            },
        }

    if target == "profile":
        target_path = "Workspace"
        m = re.search(r"(?:in|at|for|under)\s+([A-Za-z0-9_/.]+)", request)
        if m:
            target_path = m.group(1).strip()
        args = {"target_path": target_path}
        m_budget = re.search(r"budget\s+([a-z_]+)\s+(\d+)", request)
        if m_budget:
            metric_key = m_budget.group(1)
            val = int(m_budget.group(2))
            args["budget"] = {metric_key: val}
        actions = [
            {
                "tool": "profile_scene",
                "arguments": args,
                "reason": "Perform performance diagnostics, draw call estimation, and budget checks",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["scene performance diagnostics completed"],
                "unsupported_capabilities": [],
                "note": "Ready to profile scene using profile_scene step.",
            },
        }

    if target == "repair":
        target_path = "Workspace"
        m = re.search(r"(?:in|at|for|under)\s+([A-Za-z0-9_/.]+)", request)
        if m:
            target_path = m.group(1).strip()
        dry_run = "preview" in request.lower() or "dry" in request.lower()
        args = {"target_path": target_path, "dry_run": dry_run}
        actions = [
            {
                "tool": "repair_scene",
                "arguments": args,
                "reason": "Perform automated reversible repairs on scene defects",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "mutate",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["scene repairs applied"],
                "unsupported_capabilities": [],
                "note": "Ready to repair scene using repair_scene step.",
            },
        }

    if target == "export_package":
        target_path = "Workspace"
        m = re.search(r"(?:in|at|for|under|from)\s+([A-Za-z0-9_/.]+)", request)
        if m:
            target_path = m.group(1).strip()
        name = "Package"
        m_name = re.search(r"(?:name|named|called|as)\s+([A-Za-z0-9_]+)", request)
        if m_name:
            name = m_name.group(1).strip()
        args = {"target_path": target_path, "name": name}
        m_file = re.search(r"(?:to|file)\s+([A-Za-z0-9_./\-]+\.json)", request)
        if m_file:
            args["output_file"] = m_file.group(1).strip()

        actions = [
            {
                "tool": "export_package",
                "arguments": args,
                "reason": "Export instance hierarchy into portable PackageManifest with integrity hash",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["package manifest exported"],
                "unsupported_capabilities": [],
                "note": "Ready to export package using export_package step.",
            },
        }

    if target == "import_package":
        target_container_path = "Workspace"
        m = re.search(r"(?:into|to|under|in)\s+([A-Za-z0-9_/.]+)", request)
        if m:
            target_container_path = m.group(1).strip()
        args = {"target_container_path": target_container_path}
        m_file = re.search(r"([A-Za-z0-9_./\-]+\.json)", request)
        if m_file:
            args["package_file"] = m_file.group(1).strip()
        strategy = "rename"
        if "overwrite" in request.lower():
            strategy = "overwrite"
        elif "skip" in request.lower():
            strategy = "skip"
        args["conflict_strategy"] = strategy

        actions = [
            {
                "tool": "import_package",
                "arguments": args,
                "reason": "Import PackageManifest instances with conflict resolution",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "mutate",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["package instances imported into container"],
                "unsupported_capabilities": [],
                "note": "Ready to import package using import_package step.",
            },
        }

    if target in ("sync_session", "sync_lock"):
        target_path = "Workspace"
        m_path = re.search(r"(Workspace[A-Za-z0-9_/.]*)", request)
        if m_path:
            target_path = m_path.group(1).strip()
        else:
            m = re.search(r"(?:under|in|at|on|path|lock|unlock)\s+([A-Za-z0-9_/.]+)", request, re.IGNORECASE)
            if m:
                candidate = m.group(1).strip()
                if candidate.lower() not in ("state", "scene", "session"):
                    target_path = candidate
        lock_action = "none"
        if "lock" in request.lower() or target == "sync_lock":
            if "release" in request.lower() or "unlock" in request.lower():
                lock_action = "release"
            else:
                lock_action = "acquire"
        client_id = "agent-1"
        m_client = re.search(r"(?:client|agent|owner)\s+([A-Za-z0-9_\-]+)", request)
        if m_client:
            client_id = m_client.group(1).strip()
        args = {
            "target_path": target_path,
            "lock_action": lock_action,
            "client_id": client_id,
        }
        actions = [
            {
                "tool": "sync_session",
                "arguments": args,
                "reason": "Synchronize state and manage operational locks for concurrent editing",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "mutate" if lock_action != "none" else "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["session synchronized and locks updated"],
                "unsupported_capabilities": [],
                "note": "Ready to synchronize session using sync_session step.",
            },
        }

    if target == "bundle_assets":
        target_path = "Workspace"
        m = re.search(r"(?:in|at|for|under|from)\s+([A-Za-z0-9_/.]+)", request)
        if m:
            target_path = m.group(1).strip()
        name = "AssetBundle"
        m_name = re.search(r"(?:name|named|called|as)\s+([A-Za-z0-9_]+)", request)
        if m_name:
            name = m_name.group(1).strip()
        args = {"target_path": target_path, "name": name}
        m_file = re.search(r"(?:to|file)\s+([A-Za-z0-9_./\-]+\.json)", request)
        if m_file:
            args["output_file"] = m_file.group(1).strip()

        actions = [
            {
                "tool": "bundle_assets",
                "arguments": args,
                "reason": "Package multi-asset hierarchy into deduplicated, dependency-resolved bundle",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "query",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["asset bundle packaged with integrity hash"],
                "unsupported_capabilities": [],
                "note": "Ready to package assets using bundle_assets step.",
            },
        }

    if target == "orchestrate_scene":
        target_path = "Workspace"
        m = re.search(r"(?:in|at|for|under|from)\s+([A-Za-z0-9_/.]+)", request)
        if m:
            target_path = m.group(1).strip()
        args = {"target_path": target_path, "goal": request}
        m_file = re.search(r"(?:to|file)\s+([A-Za-z0-9_./\-]+\.json)", request)
        if m_file:
            args["package_output"] = m_file.group(1).strip()

        actions = [
            {
                "tool": "orchestrate_scene",
                "arguments": args,
                "reason": "Autonomous end-to-end lifecycle orchestration with automated recovery",
                "depends_on": [],
            }
        ]
        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "mutate",
                "reference_objects": [],
                "required_actions": actions,
                "dependencies": [[]],
                "spatial_constraints": [],
                "verification_criteria": ["autonomous scene lifecycle completed"],
                "unsupported_capabilities": [],
                "note": "Ready to orchestrate scene using orchestrate_scene step.",
            },
        }

    if action == "build" and target and not is_asset_target:
        actions = _build_actions(target, style, reference_item)
        spatial = []
        if reference_item:
            spatial.append("build near {0}".format(reference_item.get("name")))
        else:
            spatial.append("build at default location")
        if "small" in tokens or "tiny" in tokens:
            spatial.append("small scale")
        if "big" in tokens or "large" in tokens:
            spatial.append("large scale")

        verification = ["every created part exists"]
        if reference_item:
            verification.append("{0} still exists".format(reference_item.get("name")))

        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "build",
                "reference_objects": [reference_item] if reference_item else [],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": spatial,
                "verification_criteria": verification,
                "unsupported_capabilities": [],
                "note": "Ready to build a {0} using up to {1} create_part steps.".format(
                    target, len(actions)),
            },
        }


    # Asset placement: insert marketplace assets at scene-aware positions.
    # If the request mentions marketplace assets (bench, lamp, tree, etc.) and
    # a reference object (SpawnLocation, house, road, etc.), resolve position
    # from the reference and produce insert_asset steps.
    if action == "build" and target and reference_item:
        # Check if this is a marketplace asset request
        asset_keywords = {"bench", "lamp", "tree", "sign", "chair", "table", "crate"}
        asset_tokens = [tok for tok in tokens if tok in asset_keywords]
        if asset_tokens:
            # Determine which asset type from the tokens
            primary_asset = asset_tokens[0]
            # Map asset type to insert_asset parameters
            asset_type_map = {
                "bench": "Bench",
                "lamp": "Lamp",
                "tree": "Tree",
                "sign": "Sign",
                "chair": "Chair",
                "table": "Table",
                "crate": "Crate",
            }
            asset_type = asset_type_map.get(primary_asset, primary_asset.capitalize())
            # Determine spatial relationship from remaining tokens
            spatial_keywords = [tok for tok in tokens if tok in {"near", "beside", "next to", "in front", "behind", "above", "below", "between"}]
            relationship = spatial_keywords[0] if spatial_keywords else "near"
            # Build insert_asset action with position resolution
            if relationship == "near":
                position = {"x": 5, "y": 0, "z": 5}  # offset from reference
            elif relationship == "beside":
                position = {"x": -5, "y": 0, "z": 0}
            elif relationship == "in front":
                position = {"x": 8, "y": 0, "z": 0}
            elif relationship == "behind":
                position = {"x": -8, "y": 0, "z": 0}
            elif relationship == "above":
                position = {"x": 0, "y": 3, "z": 0}
            elif relationship == "below":
                position = {"x": 0, "y": -3, "z": 0}
            else:
                position = {"x": 5, "y": 0, "z": 5}
            
            actions = [
                {
                    "tool": "insert_asset",
                    "arguments": {
                        "asset_id": "rbxmarketplace:{0}".format(asset_type.lower()),
                        "parent_path": reference_item.get("path", ""),
                        "position": position,
                    },
                    "reason": "{0} placed {1} the {2}".format(asset_type, relationship, reference_item.get("name")),
                    "depends_on": [],
                }
            ]
            spatial = ["place {0} {1} {2}".format(asset_type, relationship, reference_item.get("name"))]
            verification = [
                "{0} instance exists at {1}".format(asset_type, position),
                reference_item.get("name", "reference"), "still exists",
            ]
            return {
                "ok": True,
                "result": {
                    "goal": request,
                    "action": "insert_asset",
                    "reference_objects": [reference_item],
                    "required_actions": actions,
                    "dependencies": [a["depends_on"] for a in actions],
                    "spatial_constraints": spatial,
                    "verification_criteria": verification,
                    "unsupported_capabilities": [],
                    "note": "Ready to insert {0} {1} using 1 insert_asset step.".format(
                        asset_type, relationship
                    ),
                },
            }    # Edit: modify/convert an existing object.
    if action == "edit":
        if not reference_item:
            return {
                "ok": True,
                "result": {
                    "goal": request,
                    "action": "ambiguous",
                    "reference_objects": [],
                    "required_actions": [],
                    "dependencies": [],
                    "spatial_constraints": [],
                    "verification_criteria": [],
                    "unsupported_capabilities": [],
                    "note": "Edit requests need a reference object (e.g. 'this room', "
                            "'the house').",
                },
            }

        # If a new structure type is requested, convert; otherwise detail.
        if target:
            actions = _convert_actions(target, reference_item, style)
        else:
            actions = _detail_actions(reference_item, style)

        spatial = ["modify or add near {0}".format(reference_item.get("name"))]
        verification = ["{0} still exists".format(reference_item.get("name"))]
        verification.extend("created part '{0}' exists".format(a["arguments"]["name"])
                             for a in actions)

        return {
            "ok": True,
            "result": {
                "goal": request,
                "action": "edit",
                "reference_objects": [reference_item],
                "required_actions": actions,
                "dependencies": [a["depends_on"] for a in actions],
                "spatial_constraints": spatial,
                "verification_criteria": verification,
                "unsupported_capabilities": [],
                "note": "Ready to edit {0} using only create_part actions.".format(
                    reference_item.get("name")),
            },
        }

    # Fallback: treat as ambiguous.
    return {
        "ok": True,
        "result": {
            "goal": request,
            "action": "ambiguous",
            "reference_objects": [],
            "required_actions": [],
            "dependencies": [],
            "spatial_constraints": [],
            "verification_criteria": [],
            "unsupported_capabilities": [],
            "note": "Could not determine a concrete build or edit intent.",
        },
    }
