"""Phase 9B tests: natural-language build intent and task decomposition.

These tests exercise ``cli/intent.decompose_intent`` and its integration with
the ToolRegistry / Agent loop.  They verify that higher-level requests are
broken into bounded, structured plans that use only the current toolset.
"""

import json
import os
import sys

# Add repository root to path so ``cli.intent`` is importable.
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_ROOT)

import cli.intent as intent
import cli.rbxforge as rbxforge


def _scene_with_spawn_and_house():
    return {
        "total_nodes": 5,
        "truncated": False,
        "landmarks": [
            {
                "name": "SpawnLocation",
                "class": "SpawnLocation",
                "path": "Workspace/SpawnLocation",
            },
            {"name": "Baseplate", "class": "Part", "path": "Workspace/Baseplate"},
        ],
        "models": [
            {
                "name": "House",
                "class": "Model",
                "path": "Workspace/House",
                "child_count": 4,
            },
            {
                "name": "Room",
                "class": "Model",
                "path": "Workspace/Room",
                "child_count": 3,
            },
        ],
        "groups": [],
        "class_counts": {"SpawnLocation": 1, "Part": 1, "Model": 2},
        "relevant": [],
    }


def scenario_simple_build_intent():
    """A simple build request decomposes into create_part steps."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("build a small modern shop here", summary)
    result = output["result"]
    assert result["action"] == "build", result
    assert "shop" in result["goal"].lower(), result
    assert any(r["name"] == "SpawnLocation" for r in result["reference_objects"]), (
        result
    )
    actions = result["required_actions"]
    assert 3 <= len(actions) <= 5, actions
    assert all(a["tool"] == "create_part" for a in actions), actions
    assert actions[0]["arguments"]["name"] == "Floor", actions
    assert actions[0]["arguments"].get("material") == "SmoothPlastic", actions
    assert result["spatial_constraints"], result
    assert result["verification_criteria"], result
    assert result["unsupported_capabilities"] == [], result
    print("OK  simple build intent decomposes into create_part steps")


def scenario_edit_intent():
    """An edit request decomposes into changes around an existing object."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("turn this room into a weapons shop", summary)
    result = output["result"]
    assert result["action"] == "edit", result
    assert any(r["name"] == "Room" for r in result["reference_objects"]), result
    actions = result["required_actions"]
    assert 1 <= len(actions) <= 5, actions
    assert all(a["tool"] == "create_part" for a in actions), actions
    assert result["verification_criteria"], result
    print("OK  edit intent decomposes around an existing reference")


def scenario_ambiguous_intent():
    """A vague request is classified ambiguous and produces no actions."""
    output = intent.decompose_intent("make it nicer", {})
    result = output["result"]
    assert result["action"] == "ambiguous", result
    assert result["required_actions"] == [], result
    assert result["reference_objects"] == [], result
    print("OK  ambiguous intent is reported safely")


def scenario_scene_dependent_intent():
    """A request that depends on an existing object picks the right reference."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("add a garage to the existing house", summary)
    result = output["result"]
    assert result["action"] == "build", result
    refs = result["reference_objects"]
    assert len(refs) == 1 and refs[0]["name"] == "House", result
    assert any("House" in sc for sc in result["spatial_constraints"]), result
    actions = result["required_actions"]
    names = {a["arguments"]["name"] for a in actions}
    assert "Floor" in names and "Walls" in names and "Roof" in names, names
    print("OK  scene-dependent intent references existing object")


def scenario_multi_object_goals():
    """A shop goal produces multiple dependent parts."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("build a shop", summary)
    result = output["result"]
    actions = result["required_actions"]
    assert len(actions) == 5, actions
    names = [a["arguments"]["name"] for a in actions]
    assert names == ["Floor", "Walls", "Roof", "Sign", "Counter"], names
    print("OK  multi-object goal produces five dependent parts")


def scenario_unsupported_request():
    """Unsupported capabilities are reported instead of hallucinated."""
    output = intent.decompose_intent("add particle effects to the shop", {})
    result = output["result"]
    assert result["action"] == "unsupported", result
    assert "particle" in result["unsupported_capabilities"], result
    assert result["required_actions"] == [], result
    print("OK  unsupported capabilities are rejected")


def scenario_dependency_ordering():
    """Structural steps declare sensible dependencies."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("build a house", summary)
    result = output["result"]
    actions = result["required_actions"]
    deps = result["dependencies"]
    assert len(deps) == len(actions), deps
    assert deps[0] == [], deps
    assert deps[1] == [0], deps
    assert deps[2] == [1], deps
    print("OK  dependency ordering chains structural steps")


def scenario_spatial_constraints():
    """Spatial references become explicit constraints."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("build a big garage beside the house", summary)
    result = output["result"]
    constraints = result["spatial_constraints"]
    assert any("House" in c for c in constraints), constraints
    assert any("large" in c for c in constraints), constraints
    print("OK  spatial constraints are captured")


def scenario_verification_criteria():
    """The plan includes concrete verification criteria."""
    summary = _scene_with_spawn_and_house()
    output = intent.decompose_intent("build a modern shop here", summary)
    result = output["result"]
    criteria = result["verification_criteria"]
    assert any("exists" in c for c in criteria), criteria
    assert any("SpawnLocation" in c for c in criteria), criteria
    print("OK  verification criteria are generated")


def scenario_bounded_plan_generation():
    """The intent layer never emits more than five actionable steps."""
    summary = _scene_with_spawn_and_house()
    for request in (
        "build a shop",
        "build a small modern house",
        "turn the room into a weapons shop",
        "add a garage to the house",
    ):
        output = intent.decompose_intent(request, summary)
        actions = output["result"]["required_actions"]
        assert len(actions) <= 5, (request, actions)
    print("OK  plan generation stays within five steps")


def scenario_registry_exposes_decompose_intent():
    """The tool registry exposes decompose_intent with metadata and schema."""
    registry = rbxforge.default_registry()
    tool = registry.get("decompose_intent")
    assert tool is not None
    assert isinstance(tool.description, str) and tool.description
    assert tool.input_schema["type"] == "object"
    assert set(tool.input_schema["required"]) == {"request"}
    assert tool.input_schema["properties"]["request"]["type"] == "string"
    assert tool.input_schema["properties"]["scene_summary"]["type"] == "object"

    # Execution is read-only and returns a structured plan.
    class FakeRBX:
        def __init__(self):
            self.requests = []
            self.logs = []

        def send_request(self, tool, params, timeout):
            self.requests.append((tool, params))
            return None

        def log(self, msg):
            self.logs.append(msg)

    rbx = FakeRBX()
    result = registry.execute(
        rbx,
        "decompose_intent",
        {
            "request": "build a small shop",
            "scene_summary": _scene_with_spawn_and_house(),
        },
    )
    assert result is not False, result
    plan = result.get("result") or {}
    assert plan.get("action") == "build", plan
    assert len(plan.get("required_actions") or []) <= 5
    assert rbx.requests == [], rbx.requests  # no plugin traffic
    print("OK  registry exposes decompose_intent as a read-only tool")


def scenario_ui_intent():
    """UI build requests decompose into create_ui actions."""
    output = intent.decompose_intent("create a health bar UI", {})
    result = output["result"]
    assert result["action"] == "build", result
    actions = result["required_actions"]
    assert len(actions) == 2, actions
    assert all(a["tool"] == "create_ui" for a in actions), actions
    assert actions[0]["arguments"]["type"] == "ScreenGui"
    assert actions[1]["arguments"]["type"] == "Frame"
    assert result["unsupported_capabilities"] == []
    print("OK  UI intent decomposes into create_ui steps")


def scenario_folder_and_model_intent():
    """Folder and model requests decompose into create_folder and create_model actions."""
    output_folder = intent.decompose_intent("create a folder named Props", {})
    res_folder = output_folder["result"]
    assert res_folder["action"] == "build", res_folder
    actions_folder = res_folder["required_actions"]
    assert len(actions_folder) == 1, actions_folder
    assert actions_folder[0]["tool"] == "create_folder", actions_folder
    assert actions_folder[0]["arguments"]["name"] == "Props", actions_folder

    output_model = intent.decompose_intent("create a model called CastleModel", {})
    res_model = output_model["result"]
    assert res_model["action"] == "build", res_model
    actions_model = res_model["required_actions"]
    assert len(actions_model) == 1, actions_model
    assert actions_model[0]["tool"] == "create_model", actions_model
    assert actions_model[0]["arguments"]["name"] == "CastleModel", actions_model
    assert res_folder["unsupported_capabilities"] == []
    assert res_model["unsupported_capabilities"] == []
    print("OK  folder and model intents decompose into create_folder and create_model steps")


def scenario_modify_script_intent():
    """Script modify requests decompose into modify_script actions."""
    output = intent.decompose_intent("modify script at ServerScriptService/GameManager", {})
    result = output["result"]
    assert result["action"] == "edit", result
    actions = result["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "modify_script", actions
    assert actions[0]["arguments"]["path"] == "ServerScriptService/GameManager", actions
    assert actions[0]["arguments"]["mode"] == "replace", actions
    assert result["unsupported_capabilities"] == []
    print("OK  modify script intent decomposes into modify_script step")


def scenario_create_remote_intent():
    """Remote event and function requests decompose into create_remote actions."""
    output_event = intent.decompose_intent("create a remote event named PlayerDied", {})
    res_event = output_event["result"]
    assert res_event["action"] == "build", res_event
    actions_event = res_event["required_actions"]
    assert len(actions_event) == 1, actions_event
    assert actions_event[0]["tool"] == "create_remote", actions_event
    assert actions_event[0]["arguments"]["name"] == "PlayerDied", actions_event
    assert actions_event[0]["arguments"]["type"] == "RemoteEvent", actions_event

    output_fn = intent.decompose_intent("create a remote function called GetData", {})
    res_fn = output_fn["result"]
    assert res_fn["action"] == "build", res_fn
    actions_fn = res_fn["required_actions"]
    assert len(actions_fn) == 1, actions_fn
    assert actions_fn[0]["tool"] == "create_remote", actions_fn
    assert actions_fn[0]["arguments"]["name"] == "GetData", actions_fn
    assert actions_fn[0]["arguments"]["type"] == "RemoteFunction", actions_fn
    assert res_event["unsupported_capabilities"] == []
    assert res_fn["unsupported_capabilities"] == []
    print("OK  create remote intent decomposes into create_remote step")


def scenario_run_luau_intent():
    """Luau code evaluation requests decompose into run_luau query action."""
    output = intent.decompose_intent('evaluate luau snippet code: "print(game.PlaceId)"', {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "run_luau", actions
    assert actions[0]["arguments"]["code"] == "print(game.PlaceId)", actions
    assert res["unsupported_capabilities"] == []
    print("OK  evaluate luau intent decomposes into run_luau step")


def scenario_checkpoint_intent():
    """Checkpoint save and restore requests decompose into save_checkpoint and restore_checkpoint actions."""
    output_save = intent.decompose_intent("save a checkpoint named arena_setup", {})
    res_save = output_save["result"]
    assert res_save["action"] == "build", res_save
    actions_save = res_save["required_actions"]
    assert len(actions_save) == 1, actions_save
    assert actions_save[0]["tool"] == "save_checkpoint", actions_save
    assert actions_save[0]["arguments"]["name"] == "arena_setup", actions_save
    assert res_save["unsupported_capabilities"] == []

    output_restore = intent.decompose_intent("restore checkpoint called arena_setup", {})
    res_restore = output_restore["result"]
    assert res_restore["action"] == "edit", res_restore
    actions_restore = res_restore["required_actions"]
    assert len(actions_restore) == 1, actions_restore
    assert actions_restore[0]["tool"] == "restore_checkpoint", actions_restore
    assert actions_restore[0]["arguments"]["name"] == "arena_setup", actions_restore
    assert res_restore["unsupported_capabilities"] == []
    print("OK  checkpoint save and restore intents decompose into checkpoint steps")


def scenario_asset_search_intent():
    """Creator Store asset search and recommendation requests decompose into recommend_assets actions."""
    output_verified = intent.decompose_intent("find verified assets for shop", {})
    res_verified = output_verified["result"]
    assert res_verified["action"] == "query", res_verified
    actions_verified = res_verified["required_actions"]
    assert len(actions_verified) == 1, actions_verified
    assert actions_verified[0]["tool"] == "recommend_assets", actions_verified
    assert actions_verified[0]["arguments"]["query"] == "shop", actions_verified
    assert actions_verified[0]["arguments"]["verified_only"] is True, actions_verified
    assert res_verified["unsupported_capabilities"] == []

    output_general = intent.decompose_intent("search assets for castle", {})
    res_general = output_general["result"]
    assert res_general["action"] == "query", res_general
    actions_general = res_general["required_actions"]
    assert len(actions_general) == 1, actions_general
    assert actions_general[0]["tool"] == "recommend_assets", actions_general
    assert actions_general[0]["arguments"]["query"] == "castle", actions_general
    assert actions_general[0]["arguments"]["verified_only"] is False, actions_general
    print("OK  asset search and recommendation intents decompose into recommend_assets steps")


def scenario_history_undo_redo_intent():
    """Undo, redo, and history requests decompose into history tools."""
    output_undo = intent.decompose_intent("undo the last change", {})
    res_undo = output_undo["result"]
    assert res_undo["action"] == "edit", res_undo
    actions_undo = res_undo["required_actions"]
    assert len(actions_undo) == 1, actions_undo
    assert actions_undo[0]["tool"] == "history_undo", actions_undo

    output_redo = intent.decompose_intent("redo the last action", {})
    res_redo = output_redo["result"]
    assert res_redo["action"] == "edit", res_redo
    actions_redo = res_redo["required_actions"]
    assert len(actions_redo) == 1, actions_redo
    assert actions_redo[0]["tool"] == "history_redo", actions_redo

    output_hist = intent.decompose_intent("show recent session history", {})
    res_hist = output_hist["result"]
    assert res_hist["action"] == "query", res_hist
    actions_hist = res_hist["required_actions"]
    assert len(actions_hist) == 1, actions_hist
    assert actions_hist[0]["tool"] == "history_summary", actions_hist
    print("OK  undo, redo, and history intents decompose into history steps")


def scenario_lint_project_intent():
    """Lint requests decompose into lint_project actions."""
    output = intent.decompose_intent("lint the project in Workspace/Arena", {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "lint_project", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/Arena", actions
    assert res["unsupported_capabilities"] == []
    print("OK  lint project intent decomposes into lint_project step")


def scenario_profile_scene_intent():
    """Profile requests decompose into profile_scene actions."""
    output = intent.decompose_intent("profile scene performance in Workspace/Arena", {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "profile_scene", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/Arena", actions
    assert res["unsupported_capabilities"] == []
    print("OK  profile scene intent decomposes into profile_scene step")


def scenario_profile_scene_custom_budget_intent():
    """Profile requests with custom budget parameters."""
    output = intent.decompose_intent("profile scene under Workspace.Map with budget max_triangles 50000", {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "profile_scene", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace.Map", actions
    assert actions[0]["arguments"]["budget"] == {"max_triangles": 50000}, actions
    print("OK  profile scene with custom budget constraints decomposes cleanly")


def scenario_repair_scene_intent():
    """Repair requests decompose into repair_scene actions."""
    output = intent.decompose_intent("repair scene defects in Workspace/Map", {})
    res = output["result"]
    assert res["action"] == "mutate", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "repair_scene", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/Map", actions
    assert actions[0]["arguments"]["dry_run"] is False, actions
    assert res["unsupported_capabilities"] == []
    print("OK  repair scene intent decomposes into repair_scene step")


def scenario_repair_scene_preview_intent():
    """Repair preview / dry-run requests set dry_run=True."""
    output = intent.decompose_intent("preview autofix repairs under Workspace.Arena", {})
    res = output["result"]
    assert res["action"] == "mutate", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "repair_scene", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace.Arena", actions
    assert actions[0]["arguments"]["dry_run"] is True, actions
    print("OK  repair scene dry-run preview intent decomposes cleanly")


def scenario_export_package_intent():
    """Export package requests decompose into export_package actions."""
    output = intent.decompose_intent("export package from Workspace/Arena to arena.json", {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "export_package", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/Arena", actions
    assert actions[0]["arguments"]["output_file"] == "arena.json", actions
    print("OK  export package intent decomposes into export_package step")


def scenario_import_package_intent():
    """Import package requests decompose into import_package actions."""
    output = intent.decompose_intent("import arena.json into Workspace/Map with overwrite", {})
    res = output["result"]
    assert res["action"] == "mutate", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "import_package", actions
    assert actions[0]["arguments"]["package_file"] == "arena.json", actions
    assert actions[0]["arguments"]["target_container_path"] == "Workspace/Map", actions
    assert actions[0]["arguments"]["conflict_strategy"] == "overwrite", actions
    print("OK  import package intent decomposes into import_package step")


def scenario_sync_session_intent():
    """Sync session requests decompose into sync_session actions."""
    output = intent.decompose_intent("sync state under Workspace/ZoneA", {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "sync_session", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/ZoneA", actions
    assert actions[0]["arguments"]["lock_action"] == "none", actions
    print("OK  sync session intent decomposes into sync_session step")


def scenario_sync_lock_intent():
    """Lock requests decompose into sync_session actions with lock_action."""
    output = intent.decompose_intent("lock Workspace/ZoneB for client builder-2", {})
    res = output["result"]
    assert res["action"] == "mutate", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "sync_session", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/ZoneB", actions
    assert actions[0]["arguments"]["lock_action"] == "acquire", actions
    assert actions[0]["arguments"]["client_id"] == "builder-2", actions
    print("OK  lock intent decomposes into sync_session lock acquire step")


def scenario_bundle_assets_intent():
    """Bundle assets requests decompose into bundle_assets actions."""
    output = intent.decompose_intent("bundle assets from Workspace/District to district.json named DistrictPack", {})
    res = output["result"]
    assert res["action"] == "query", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "bundle_assets", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/District", actions
    assert actions[0]["arguments"]["name"] == "DistrictPack", actions
    assert actions[0]["arguments"]["output_file"] == "district.json", actions
    print("OK  bundle assets intent decomposes into bundle_assets step")


def scenario_orchestrate_scene_intent():
    """Orchestrate scene requests decompose into orchestrate_scene actions."""
    output = intent.decompose_intent("orchestrate scene in Workspace/Courtyard to courtyard.json", {})
    res = output["result"]
    assert res["action"] == "mutate", res
    actions = res["required_actions"]
    assert len(actions) == 1, actions
    assert actions[0]["tool"] == "orchestrate_scene", actions
    assert actions[0]["arguments"]["target_path"] == "Workspace/Courtyard", actions
    assert actions[0]["arguments"]["package_output"] == "courtyard.json", actions
    print("OK  orchestrate scene intent decomposes into orchestrate_scene step")


def main():
    scenario_simple_build_intent()
    scenario_edit_intent()
    scenario_ambiguous_intent()
    scenario_scene_dependent_intent()
    scenario_multi_object_goals()
    scenario_unsupported_request()
    scenario_ui_intent()
    scenario_folder_and_model_intent()
    scenario_modify_script_intent()
    scenario_create_remote_intent()
    scenario_run_luau_intent()
    scenario_checkpoint_intent()
    scenario_asset_search_intent()
    scenario_history_undo_redo_intent()
    scenario_lint_project_intent()
    scenario_profile_scene_intent()
    scenario_profile_scene_custom_budget_intent()
    scenario_repair_scene_intent()
    scenario_repair_scene_preview_intent()
    scenario_export_package_intent()
    scenario_import_package_intent()
    scenario_sync_session_intent()
    scenario_sync_lock_intent()
    scenario_bundle_assets_intent()
    scenario_orchestrate_scene_intent()
    scenario_dependency_ordering()
    scenario_spatial_constraints()
    scenario_verification_criteria()
    scenario_bounded_plan_generation()
    scenario_registry_exposes_decompose_intent()
    print("\nAll intent-decomposition scenarios passed.")


if __name__ == "__main__":
    main()
