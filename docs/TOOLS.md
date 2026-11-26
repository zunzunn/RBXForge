# RBXForge — Tool System

> **Status:** Thirty-six tools implemented (create_part in Phase 2B, inspect_hierarchy in Phase 4A,
> find_instances in Phase 4B, inspect_instance in Phase 4C, create_ui in Phase 5D, create_folder and create_model in Phase 5E, create_script in Phase 6A, modify_script in Phase 6C, create_remote in Phase 6D, run_luau in Phase 6E,
> modify_instance in Phase 6B, asset_search in Phase 7A, recommend_assets in Phase 7B,
> insert_asset in Phase 7C, build in Phase 8A, plan_build in Phase 8B, plan_scene in Phase 8C,
> edit_build / recent_build_context / delete_instance in Phase 8D, save_checkpoint / restore_checkpoint in Phase 8E, analyze_scene in Phase 9A,
> decompose_intent in Phase 9B, history_summary / history_undo / history_redo in Phase 9C,
> lint_project in Phase 10A, profile_scene in Phase 10B, repair_scene in Phase 10C,
> export_package and import_package in Phase 11A, sync_session in Phase 11B, bundle_assets in Phase 12A, and orchestrate_scene in Phase 12B); the rest is conceptual. The **Phase 4D bounded multi-step
> agent loop** (`cli/agent.py`) builds AI project context on top of these tools; Phase 8A adds
> the `build` orchestration tool for multi-object scene-aware construction, Phase 8B adds the
> `plan_build` structured planning tool, Phase 8D adds `edit_build`, `recent_build_context`, and
> `delete_instance` for iterative refinement, Phase 9A adds `analyze_scene` for bounded,
> deterministic scene summaries, Phase 9B adds `decompose_intent` for natural-language
> build/edit intent decomposition, Phase 9C adds `history_summary`, `history_undo`, and
> `history_redo` for differential transaction tracking and rollback, Phase 10A adds
> `lint_project` for static project validation, Phase 10B adds `profile_scene` for
> performance diagnostics and budget verification, Phase 10C adds `repair_scene`
> for automated, reversible scene defect healing, Phase 11A adds `export_package`
> and `import_package` for portable manifest packaging and cross-place sync,
> Phase 11B adds `sync_session` for real-time operational locking and concurrent state synchronization,
> Phase 12A adds `bundle_assets` for multi-asset dependency graph packaging and content deduplication, and
> Phase 12B adds `orchestrate_scene` for end-to-end autonomous scene orchestration, staged execution pipelines, and automated failure recovery.
>
> - **Implemented (Phase 2B):** `create_part` is the first **formal RBXForge tool**. It is
>   registered in a tool registry on the CLI side (`cli/rbxforge.py`) with metadata — **name,
>   description, input schema** — and arguments are **validated against that schema before any
>   request is sent**. The Studio plugin (`plugin/rbxforge.lua`) dispatches incoming `request`
>   messages through its own tool-handler registry. See [PROTOCOL.md](./PROTOCOL.md) for the wire
>   format.
> - **Implemented (Phase 4A):** `inspect_hierarchy` snapshots the Workspace instance tree
>   (Name + ClassName per node), bounded by a configurable depth. It uses the same registry,
>   validation, and request/response flow as `create_part`.
> - **Implemented (Phase 4B):** `find_instances` searches the live Workspace hierarchy by
>   instance name (case-insensitive substring match) and returns each match's Name, ClassName,
>   and full Instance path, bounded by `max_results`. Same registry/validation/protocol flow.
> - **Implemented (Phase 4C):** `inspect_instance` inspects one live instance by its full
>   path and returns its identity plus a small **allowlisted** set of safe properties. Same
>   registry/validation/protocol flow.
> - **Implemented (Phase 6A):** `create_script` creates a Script/LocalScript/ModuleScript with
>   an optional Luau source. Same registry/validation/protocol flow.
> - **Implemented (Phase 6B):** `modify_instance` changes a small **allowlisted** set of
>   properties on one live instance, identified by its full path. Same registry/validation/protocol
>   flow.
> - **Implemented (Phase 7A):** `asset_search` searches the public Roblox **Creator Store** via
>   the official Open Cloud **Creator Store** API and returns a **bounded** candidate list (id,
>   name, type, creator, description, thumbnail). It is the first tool that does **not** go over
>   the WebSocket/plugin path: it runs as a **local HTTP call** from this process (read-only —
>   nothing is inserted, cloned, downloaded, or purchased) and needs an Open Cloud API key in the
>   environment. Same registry, but no plugin `request` (see [PROTOCOL.md](./PROTOCOL.md)).
> - **Implemented (Phase 7B):** `recommend_assets` wraps `asset_search` with a **bounded,
>   deterministic ranking layer** (`cli/asset_ranking.py`) that turns the returned metadata into
>   an ordered, **explainable** recommendation list (each entry has a score and a reason:
>   title/description terms, asset type, creator, rating/usage). It is likewise read-only and
>   local — ranking makes **no extra API calls** and never downloads/inserts/purchases anything.
>   Exposed to the REPL (`recommend_assets <query> [limit]`), the one-shot CLI
>   (`--recommend-assets-once`), and the agent (never an action tool — it does not end the loop).
> - **Implemented (Phase 7C):** `insert_asset` completes the loop the other two asset tools open
>   up: it **inserts a Creator Store asset into the Studio project at a specified or sensible
>   location**. It only accepts an `asset_id` that a prior `asset_search` / `recommend_assets`
>   call returned in this session — recorded in a **bounded** per-session registry, so ids are
>   never invented — and the plugin validates, loads, names uniquely, parents, and positions the
>   asset (explicit `position`, near a `reference_path`, or beside the first `SpawnLocation`).
>   Unlike search/ranking it **is** an action tool: the agent loop ends after one optional
>   `inspect_instance` verification step. Exposed to the REPL (`insert_asset <asset_id>
>   [parent_path]`) and the one-shot CLI (`--insert-asset-once`, whose `--asset-id` is the one
>   explicit human exception to the search-sourced-id rule).
> - **Implemented (Phase 8A):** `build` is an **orchestration tool** for scene-aware multi-object
>   construction. It activates build mode so the model can combine `create_part`, `create_script`,
>   `insert_asset`, and `modify_instance` into a coherent structure (e.g. a shop near the
>   SpawnLocation), with a bounded raised tool-call budget and automatic final verification of
>   every created path. It does not change the project itself.
> - **Implemented (Phase 8B):** `plan_build` is the **structured planning tool** used inside build
>   mode. The model submits a bounded list of explicit steps (max 5) before executing them; the
>   tool validates the plan and the Agent tracks progress, skips redundant scene inspections, and
>   reports what was built in plain language. It does not change the project itself.
> - **Implemented (Phase 8D):** `edit_build` is an **orchestration tool** for iterative edits to an
>   existing build. It activates edit mode, raises the bounded tool-call budget, and lets the model
>   apply the smallest set of changes to satisfy a follow-up request.
> - **Implemented (Phase 8D):** `recent_build_context` is a **read-only context tool** that returns
>   the objects created by the most recent successful build (path, name, class, and captured
>   properties). The model uses it to resolve references like "the sign you just created" without
>   relying only on name search.
> - **Implemented (Phase 8D):** `delete_instance` removes an instance by full path. It is restricted
>   by the Agent layer to recent build context paths or objects touched in the current edit, so it
>   cannot be used to delete arbitrary project objects.
> - **Implemented (Phase 9A):** `analyze_scene` is a **read-only scene-summary tool**. It internally
>   calls `inspect_hierarchy` (and optionally `find_instances` when a query is given), then returns
>   a bounded, deterministic summary of the Workspace — landmarks, major models/folders, grouped
>   instances, class counts, and query-relevant objects. It is Agent-side orchestration: the model
>   sees only the compact summary, not the individual inspection calls. It does not change the
>   project.
> - **Implemented (Phase 9B):** `decompose_intent` is a **read-only intent-decomposition tool**. It
>   takes a natural-language build/edit request and an optional `scene_summary`, then returns a
>   structured, bounded plan containing only actions the current toolset can perform. The plan
>   includes the goal, action type, reference objects, required actions (with `tool`, `arguments`,
>   `reason`, and `depends_on`), dependencies, spatial constraints, verification criteria, and any
>   unsupported capabilities. It feeds the existing `plan_build` tool and never changes the project.
> - **Implemented (Phase 4D):** the inspection tools power the agent's **multi-step loop** — the
>   model calls them for live project context, receives **bounded** results back, and then acts
>   (e.g. `create_part`). No new tool was added; the loop uses the existing registry unchanged
>   (see [AI.md](./AI.md)).
> - **Planned:** everything else below is conceptual only. **No other tools are implemented.**
>   Final APIs are deliberately **not invented yet.**

## Purpose

The tool system is the interface between the RBXForge agent and Roblox Studio. The AI does
**not** manipulate Roblox arbitrarily. Instead, it selects and calls RBXForge tools. The tool
system constrains what the agent can do, makes operations verifiable, and is the foundation of
RBXForge (see decision D-011 in [DECISIONS.md](./DECISIONS.md)).

```
AI Model
   ↓
Agent  ── calls ──►  RBXForge Tool System  ──►  Studio Plugin  ──►  Roblox Studio
```

## Implemented Tools

### create_part

- **Purpose:** Create a Part in the current project's `workspace`.
- **Inputs (schema, validated by the CLI before sending):**
  - `name` — string, at least one character
  - `position` — object with numeric `x`, `y`, `z`
  - `size` — object with numeric `x`, `y`, `z`
  - `color` — string, one of `"red"`, `"blue"`, `"green"`, `"yellow"`, `"white"`,
    `"black"`, `"gray"`
  - `anchored` — optional boolean, default `true`
  - `can_collide` — optional boolean, default `true`
  - `material` — optional string, default `"Plastic"`, one of:
    `"Plastic"`, `"SmoothPlastic"`, `"Neon"`, `"Wood"`, `"WoodPlanks"`, `"Metal"`,
    `"DiamondPlate"`, `"Concrete"`, `"Brick"`, `"Glass"`, `"Granite"`, `"Marble"`,
    `"Slate"`, `"Sand"`, `"Fabric"`, `"Grass"`, `"Ice"`
- **Expected output:** `ok: true` with the created part's `{ name, position, size, color,
  material, anchored, can_collide }`, or `ok: false` with `error.code` / `error.message`.
- **Why the agent might use it:** "create a red cube" (prototype for the future, general
  `create_instance` tool). "Anchored"/"CanCollide" control physics: parts are created
  anchored and collidable by default, matching existing behavior. Unsupported/case-mismatched
  materials are rejected with `invalid_params` before execution.

The CLI exposes one command, `create_part`, which runs this tool with its fixed test defaults.
The tool layer is generic: any argument set that passes the input schema can be executed via the
registry (`ToolRegistry.execute`).

### inspect_hierarchy (Phase 4A)

- **Purpose:** Snapshot the current `workspace` instance tree so the agent can see what exists
  before acting. This is the first **inspection** (read-only) tool; everything before it modified
  the project.
- **Inputs (schema, validated by the CLI before sending):**
  - `depth` — optional whole number (`1..50`, default `3`). Bound on how many levels of
    children are serialized.
- **Expected output:** `ok: true` with a `result` containing:
  - `root` — `"Workspace"`
  - `depth` — the depth actually used (default filled in when omitted)
  - `count` — total number of instance nodes serialized (bounded)
  - `truncated` — `true` if any node had children that were omitted by the depth limit
  - `tree` — array with one node: `{ name, className, children: [ ... ] }`
  Each node carries only **Name and ClassName** (deliberately minimal; property serialization is
  out of scope). Leaf nodes have `children: []`; when the limit is hit, the omitted children are
  not serialized and `truncated` is set instead.
- **Why the agent might use it:** orienting before creating/moving objects; checking whether an
  expected instance exists (the future `search_instances` / `get_instance` tools build on this).

The CLI exposes `inspect_hierarchy [depth]` as a REPL command and
`--inspect-hierarchy-once [--depth N]` as a one-shot flag. Depth is validated to be a whole
number in `1..50`; anything else is rejected before a request is sent.

### find_instances (Phase 4B)

- **Purpose:** Search the live Workspace hierarchy by instance name and return the matching
  instances with their full Instance paths. This is the first real **search** tool (the
  Phase 4A snapshot plus this query together form the practical start of Project Awareness);
  it reads the hierarchy on every request — no caching or indexing yet.
- **Inputs (schema, validated by the CLI before sending):**
  - `query` — required string, at least one character. Matched against instance **Name**
    case-insensitively (substring match: "baseplate", "BasePlate", and "plate" all find
    `Baseplate`).
  - `max_results` — optional whole number (`1..100`, default `20`). Bounds how many matches
    are returned so the response stays bounded on large projects.
- **Expected output:** `ok: true` with a `result` containing:
  - `query` — the query as sent
  - `max_results` — the result cap actually used (default filled in when omitted)
  - `total` — total number of matches found in the live hierarchy
  - `count` — number of matches returned (`min(total, max_results)`)
  - `truncated` — `true` when more matches exist than were returned (`total > count`)
  - `matches` — array of `{ name, className, path }`. `path` is the full Instance path from
    Workspace down, e.g. `"Workspace/Shop/Door"`. Deliberately minimal (Name, ClassName, path
    only — no arbitrary property inspection).
- **Why the agent might use it:** locating "Town", an existing shop, or a folder to extend
  before acting; answering "what exists in the project" (Phase 4 goal). The Phase 4D multi-step
  loop calls this tool for live context before deciding what to do, and feeds the bounded match
  list back to the model.

The CLI exposes `find_instances <query> [max_results]` as a REPL command (a trailing integer
token is parsed as `max_results`) and `--find-instances-once --query <text> [--max-results N]`
as a one-shot flag. The query must be a non-empty string and `max_results` a whole number in
`1..100`; anything else is rejected before a request is sent.

### inspect_instance (Phase 4C)

- **Purpose:** Inspect one live instance by its full path and return its identity plus a small,
  **allowlisted** set of safe properties. This is the complement to `find_instances`: search
  locates candidates, inspect reads the details of one of them (the practical start of
  `get_instance` in the conceptual list).
- **Inputs (schema, validated by the CLI before sending):**
  - `path` — required non-empty string, the full path from Workspace down, e.g.
    `"Workspace.SpawnLocation"`, `"Workspace/Shop/Door"`. Dot (`.`) or slash (`/`) segment
    separators; must name an instance **inside** Workspace (at least two segments), must start
    with the `Workspace` root, and must not contain empty segments (e.g. `"Workspace..Part"` or
    a trailing separator).
- **Expected output:** `ok: true` with a `result` containing:
  - `name` — the instance's Name
  - `className` — the instance's ClassName
  - `path` — the full path from Workspace (normalized to `/` separators)
  - `parent_path` — the parent's full path (e.g. `"Workspace"` for a direct child)
  - `properties` — a serialized object of safe properties (empty for unlisted classes)
- **Property allowlist (deliberately minimal — no arbitrary property reflection):**
  - `BasePart` (and subclasses, e.g. `Part`, `WedgePart`): `Position`, `Size`, `Anchored`,
    `CanCollide`, `Transparency`
  - `SpawnLocation` (a `BasePart` subclass): the five above plus `Enabled`, `Duration`,
    `Neutral`, `TeamColor`
  - `Model`: `PrimaryPart`
  - `GuiObject` (and subclasses): `Position`, `Size`, `Visible`
  - Any other class → `properties: {}` (identity/path only)
- **Serialized property types:** string, number, boolean pass through; `Vector3` → `{x,y,z}`;
  `Color3` → `{r,g,b}`; `EnumItem` → `{name, value}`; `UDim2` → `{x:{scale,offset},
  y:{scale,offset}}` (GuiObject Position/Size); `BrickColor` → `{name, number}` (TeamColor);
  `Instance` → its full path (Model PrimaryPart). Anything else is omitted.
- **Why the agent might use it:** reading the actual state of a found instance (a part's
  Anchored/flags, a SpawnLocation's settings) before deciding whether/how to modify it. In the
  Phase 4D multi-step loop this is the "details of a candidate" step after `find_instances`.
- **Non-goals:** no reading of arbitrary/sensitive properties, no recursive descendant
  inspection, no caching/indexing (the hierarchy is traversed live per request).

> **Phase 4D note (agent context, not a new tool):** `find_instances`, `inspect_hierarchy`, and
> `inspect_instance` are the only tools the agent is allowed to use for *gathering context* in
> the multi-step loop. Their results are run through a bounded compactor before being shown to
> the model (lists capped, strings truncated, a fixed character budget), so the model never sees
> unbounded hierarchy/property data. `create_part`, `create_script`, and `modify_instance` are the
> current *action* tools; after one of them reports success the loop stops (see [AI.md](./AI.md)).
> `asset_search` (Phase 7A) is exposed to the model like any other tool but is **not** an action
> tool — a successful search never ends the loop, and it never issues a plugin request.

The CLI exposes `inspect_instance <path>` as a REPL command and
`--inspect-instance-once --path <path>` as a one-shot flag. The path must be a non-empty string;
format and existence are checked by the plugin, which returns a `not_found` error for paths that
don't resolve.

### asset_search (Phase 7A)

- **Purpose:** Search the **public Roblox Creator Store** for assets (models, decals, audio,
  plugins, meshes, videos, font families) matching a query, and return a **bounded** list of
  candidates the agent can act on. It is a read-only **discovery** tool — the first RBXForge tool
  that does not target the open project in Studio at all. Nothing is inserted, cloned, downloaded,
  or purchased.
- **Execution model (deliberately different):** this tool does **not** send a plugin `request`
  over the WebSocket. It makes a **local HTTP `POST`** to the official Open Cloud Creator Store
  API, `https://apis.roblox.com/toolbox-service/v2/assets:search` (BETA), authenticated with an
  Open Cloud **API key** carried in the `x-api-key` header (scope `creator-store-product:read`).
  It still lives in the same `ToolRegistry` and validates arguments through the same schema.
- **Configuration (environment, never hard-coded):**
  - `RBXFORGE_OPEN_CLOUD_API_KEY` (primary) — falls back to `ROBLOX_OPEN_CLOUD_API_KEY`.
  - `RBXFORGE_OPEN_CLOUD_BASE_URL` — optional override (tests point it at a fake server).
  - `RBXFORGE_OPEN_CLOUD_TIMEOUT` — optional override (default 30s).
- **Inputs (schema, validated by the CLI before calling):**
  - `query` — required non-empty string, length-capped (`200` chars).
  - `asset_type` — optional, one of the official `searchCategoryType` values: `"Audio"`,
    `"Model"`, `"Decal"`, `"Plugin"`, `"MeshPart"`, `"Video"`, `"FontFamily"`.
  - `max_results` — optional whole number (`1..20`, default `5`). The request always sends its
    own `maxPageSize`.
  - `verified_only` — optional boolean (Phase 7E). When true, restricts results to verified creators.
  - `min_rating` — optional number (Phase 7E, `0.0..5.0`). Minimum asset rating threshold.
- **Expected output (the tool's structured result, bounded):**
  - `query`, `asset_type`, `max_results`, `verified_only`, `min_rating` — echoed inputs
  - `count` — number of parsed results; `total` — the API's `totalResults`
  - `truncated` — `true` when more matches exist than were returned
  - `results` — array of `{ asset_id, name, asset_type, creator, creator_id, description,
    thumbnail_url, has_verified_badge, rating, sales_count, favorite_count }`
- **Failure modes (all logged as `asset_search FAILED: ...` and returned as `False`):** missing or
  invalid configuration (`AssetConfigError`), HTTP errors (`AssetResponseError`), persistent rate
  limiting (`AssetRateLimitError`), unreachable endpoint (`AssetConnectionError`), timeout
  (`AssetTimeoutError`). HTTP `429` is retried with exponential backoff up to a bounded number of
  attempts.
- **Why the agent might use it:** the prompt asks for real Roblox assets by name/keyword
  ("find me a good sword model").
- **Non-goals:** no insertion/cloning/downloading/purchasing; no catalog/avatar/Marketplace API;
  no arbitrary URL/HTTP input.

The CLI exposes `asset_search <query> [max_results]` as a REPL command (supports `--verified`
and `--min-rating=<num>`) and `--asset-search-once --query <text> [--asset-type TYPE]
[--max-results N] [--verified-only] [--min-rating N]` as a one-shot flag. One-shot execution is local HTTP, so it does **not** wait
for the plugin: exit `0` on success, `2` when `--query` is missing, `4` on search failure.

### recommend_assets (Phase 7B / 7E)

- **Purpose:** Rank candidate assets returned by Creator Store search into an ordered,
  explainable recommendation list for the agent or developer.
- **Execution model:** local execution over `asset_search` results; makes no extra network or
  WebSocket calls.
- **Inputs (schema):**
  - `query` — required non-empty search query string.
  - `asset_type` — optional asset category filter (`"Model"`, `"Audio"`, etc.).
  - `creator` — optional preferred creator username (adds ranking boost).
  - `max_results` — optional candidate fetch limit (`1..20`, default `5`).
  - `max_recommendations` — optional output list cap (`1..5`, default `3`).
  - `verified_only` — optional boolean (Phase 7E). Restricts recommendations to verified creators.
  - `min_rating` — optional number (Phase 7E, `0.0..5.0`). Filters out assets below rating.
- **Expected output:** `{ query, asset_type, count, recommendations: [ { asset_id, name, score, reason, creator, has_verified_badge, rating, ... } ] }`.
- **CLI & REPL:** REPL command `recommend_assets <query> [--verified] [--min-rating=N]` and
  one-shot `--recommend-assets-once --query <text> [--verified-only] [--min-rating N]`.

### insert_asset (Phase 7C / 7D)

- **Purpose:** Insert a **Creator Store** asset into the currently connected Studio project at
  a specified or sensible location. This is the **action counterpart** to `asset_search` (7A) and
  `recommend_assets` (7B): it completes the loop those two tools open up, but it only accepts an
  `asset_id` that a prior search/ranking call returned in the same session — the model never
  invents an id.
- **Execution model:** this tool **does** go over the WebSocket to the plugin, like `create_part`
  and `modify_instance`. The CLI validates first; the plugin re-validates, loads, parents, and
  positions. Phase 7D adds automatic Agent verification and plugin-side reliability checks.
- **Inputs (schema, validated before sending):**
  - `asset_id` — required, digits-only string (`^[0-9]+$`, max 16 chars). Must be the exact id of
    an asset returned by a prior `asset_search` / `recommend_assets` call; the connection tracks
    known ids in a bounded registry (`MAX_KNOWN_ASSETS = 200`).
  - `parent_path` — optional game-rooted path (e.g. `"Workspace"`). Default: `Workspace`.
  - `position` — optional vec3 `{"x", "y", "z"}` absolute placement. **Mutually exclusive**
    with `reference_path`.
  - `reference_path` — optional full path of an existing instance to place the asset near (e.g.
    `"Workspace.SpawnLocation"`). The plugin offsets from it by `PLACEMENT_OFFSET` (5 studs).
- **Placement logic (plugin):** explicit `position` first, then near `reference_path` (+ offset),
  then beside the first `SpawnLocation` descendant, then a sensible default above the origin.
  Models pivot via `PivotTo`; bare parts get a `Position` assignment; assets that carry no
  transform (e.g. decal/audio) are reported `positioned: false` instead of silently adjusted.
  Sibling names are kept unique by appending a bounded numeric suffix; if no unique name can be
  found the plugin reports an error rather than shadowing an existing instance.
- **Expected output (success):** `{ asset_id, name, class, parent_path, path, positioned,
  placement, position? }` where `placement` is one of `"explicit"`, `"reference"`, or
  `"default"`.
- **Agent behavior (action tool):** unlike search/ranking, `insert_asset` is an **action tool**.
  Phase 7D makes verification **automatic and mandatory**: after a successful `insert_asset`, the
  Agent immediately calls `inspect_instance` at the reported path and confirms path, name, and
  class. If verification fails (missing instance, wrong path, or name/class mismatch) the result
  is `verification_failed`, **not** success. The model should not call `inspect_instance` itself
  after `insert_asset`; it should report as soon as `insert_asset` succeeds. The id must be
  search-sourced for the agent path; the `--insert-asset-once` CLI is the explicit human exception
  that seeds the registry directly.
- **Plugin reliability (Phase 7D):** the plugin verifies the asset was actually parented
  (`loaded.Parent == parent` and `IsDescendantOf(game)`), verifies the reported path round-trips
  back to the inserted instance, and errors out if the unique-name scan exhausts its budget.
- **Non-goals:** no purchasing, no arbitrary external downloads, no asset deletion, no unrelated
  changes.

The CLI exposes `insert_asset <asset_id> [parent_path]` as a REPL command and
`--insert-asset-once --asset-id ID [--parent-path PATH] [--position JSON] [--reference-path PATH]`
as a one-shot flag. The one-shot CLI seeds the id as known before execution. Exit `0` on success,
`2` on usage error, `4` on insertion failure.

### build (Phase 8A)

- **Purpose:** Orchestrate a **scene-aware multi-object build**. Use `build` when the user asks for
  a structure that requires several objects working together (e.g. "build a small shop near the
  SpawnLocation" or "make a garage next to the house"). It does **not** create anything itself; it
  activates build mode so the Agent can execute multiple existing action tools in one bounded
  request.
- **Execution model:** this tool is **local orchestration only** — no WebSocket message is sent.
  Calling it raises the per-request tool-call budget from the default 5 to a bounded
  `BUILD_MODE_MAX_TOOL_CALLS` (12) and tells the Agent to track every created instance path for a
  final verification pass.
- **Inputs (schema, validated before sending):**
  - `description` — required, non-empty string (max 500 chars). A clear statement of what the model
    intends to build.
  - `reference_path` — optional non-empty string. A full path to an existing instance the build
    should be placed near (e.g. `"Workspace.SpawnLocation"` or `"Workspace.House"`). The model
    should inspect this instance first when positioning depends on it.
- **Agent behavior:** after `build`, the model should inspect the scene if needed, then call
  `create_part`, `create_script`, `insert_asset`, and/or `modify_instance` for each piece. Action
  tools do **not** end the loop in build mode. When the model sends a final report, the Agent
  automatically verifies every recorded path with `inspect_instance`. If any step failed or any
  path is missing, the result is `build_failed`.
- **Bounded guarantees:** no uncontrolled recursive planning, no arbitrary code execution, no asset
  purchasing/deletion. The loop ends on the final report or budget exhaustion. The final
  verification pass is bounded by the number of paths the build actually created.
- **Non-goals:** `build` is not a code generator, planner solver, or deletion tool; it only enables
  the Agent to reuse the existing tool set for multi-object requests.

`build` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### plan_build (Phase 8B)

- **Purpose:** Submit a **structured, bounded construction plan** inside build mode. Use it after
  `build` when the model wants to lay out the exact steps it intends to execute before changing the
  project. It does **not** create anything itself; it validates the plan and lets the Agent track
  progress.
- **Execution model:** this tool is **local orchestration only** — no WebSocket message is sent.
  It is only valid after `build` has activated build mode; outside build mode it is rejected with
  `invalid_plan`.
- **Inputs (schema, validated before sending):**
  - `description` — required, non-empty string (max 500 chars). Mirrors the `build` description.
  - `reference_path` — optional non-empty string. Mirrors the `build` reference path.
  - `steps` — required array with `1..PLAN_MAX_STEPS` entries (default max 5). Each entry is an
    object with:
    - `tool` — non-empty string naming the tool to call.
    - `arguments` — object containing the tool arguments.
- **Plan validation:** the tool rejects plans that:
  - are empty or exceed `PLAN_MAX_STEPS`,
  - use tools outside the allowed set (`create_part`, `create_script`, `insert_asset`,
    `modify_instance`, `inspect_instance`, `find_instances`, `inspect_hierarchy`),
  - contain two identical consecutive steps.
- **Agent behavior:** after a valid `plan_build`, the Agent stores the steps and advances its plan
  index when the model's actual tool call matches the next expected step. Successful
  `inspect_instance` results are cached during build mode, so a redundant read of the same path is
  skipped without another plugin round-trip. When the model sends a final report, the Agent verifies
  every created path as usual. If the final report is empty, the Agent generates a simple summary
  from the recorded paths (e.g. "Built small shop near the SpawnLocation: ShopFloor and ShopWall.").
- **Bounded guarantees:** planning is capped at `PLAN_MAX_STEPS`, invalid plans are rejected before
  execution, and the loop remains bounded by the raised build-mode budget.
- **Non-goals:** `plan_build` is not a solver or code generator; it only makes the existing build
  process explicit and verifiable.

`plan_build` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### plan_scene (Phase 8C)

- **Purpose:** Turn a **spatial goal** ("spread three trees along the road", "put two
  lamps in front of the shop") into concrete world positions derived only from the real
  scene, so the model never invents coordinates. It is **read-only** and does not create
  anything; the plan's `slot`s are later executed by `insert_asset` (`plan_slot`).
- **Execution model:** **Agent/CLI-side orchestration** (`cli/scene_planner.py`). It reads
  a bounded `inspect_hierarchy` snapshot and issues a bounded number of
  `inspect_instance` round-trips for anchor `Position`/`Size`; those internal reads are
  **not** exposed to the model as tool results. The resulting plan is stored on the
  connection in a bounded per-session registry (`MAX_SCENE_PLAN_SLOTS`).
- **Inputs (schema, validated before calling):**
  - `goal` — required non-empty string (length-capped). The natural-language placement
    goal.
- **Output (bounded, structured):** `{ goal, bounded{...}, references[], unresolved_references[],
  inspected_objects[], entries[], issues[] }`. Each `entries` item has a `slot`
  (`item_1`, `item_2`, ...), the resolved `reference`/`reference_name`, the `relation`,
  the planned `position` (`{x,y,z}`), and a human note. `bounded` reports the
  object/inspection/item caps and whether anything was truncated.
- **Planning guarantees:** strictly bounded (`MAX_SCENE_OBJECTS` 50,
  `MAX_SCENE_INSPECTIONS` 20, `MAX_PLAN_ITEMS` 10, `MAX_RELATIONS` 4); deterministic
  (seed derived from the goal, so identical inputs give identical plans); references that
  do not resolve to exactly one instance are reported as missing/ambiguous rather than
  guessed. Instance orientation is not available, so "in front of" uses the documented
  +Z convention.
- **Non-goals:** no project changes, no asset purchasing/deletion, no unbounded traversal,
  no orientation inference beyond the documented convention.

The CLI exposes `plan_scene <goal>` as a REPL command and `--plan-scene-once --goal ...`
as a one-shot flag. The plan's slots are applied by `insert_asset` via `plan_slot`.

### edit_build (Phase 8D)

- **Purpose:** Orchestrate an **iterative edit to an existing build**. Use `edit_build` when the user
  refers to a structure that was already built (e.g. "make the shop bigger", "move the counter to
  the left", "change the roof to red", "add two windows", "remove the sign you just created").
- **Execution model:** this tool is **local orchestration only** — no WebSocket message is sent. It
  activates edit mode, raising the per-request tool-call budget to a bounded `BUILD_MODE_MAX_TOOL_CALLS`
  (12) so multiple read/modify/create/delete steps can run in one request.
- **Inputs (schema, validated before sending):**
  - `description` — required, non-empty string (max 500 chars). A clear statement of the change.
  - `reference_path` — optional non-empty string. A full path to an existing instance the edit
    concerns.
- **Agent behavior:** after `edit_build`, the model should call `recent_build_context` to see the
  objects from the last build, inspect the scene if needed, then apply the smallest set of changes.
  Prefer `modify_instance` to resize, recolor, or reposition an existing object; use `create_part`,
  `create_script`, or `insert_asset` only for genuinely new components; use `delete_instance` only
  when the user explicitly asks to remove an object and the path is in the recent build context.
  Action tools do **not** end the loop in edit mode. When the model sends a final report, the Agent
  verifies every modified, added, and removed path and reports `build_failed` if any step failed or
  any path is in the wrong state.
- **Bounded guarantees:** no uncontrolled planning, no arbitrary code execution, no asset
  purchasing. Deletion is restricted to the recent build context or objects touched in the current
  edit. The loop ends on the final report or budget exhaustion.
- **Non-goals:** `edit_build` is not a code generator or autonomous planner; it only enables the
  Agent to reuse the existing tool set for follow-up modifications.

`edit_build` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### recent_build_context (Phase 8D)

- **Purpose:** Provide a **lightweight, read-only context** of objects created by the most recent
  successful build so the model can refer to them naturally on follow-up requests.
- **Execution model:** this tool is **local orchestration only** — no WebSocket message is sent. It
  reads the context stored on the Agent/RBXForge connection.
- **Inputs:** none.
- **Output:** an object with a `context` array. Each entry contains at least `path`, `name`, and
  `class`; entries from creation responses may also contain `position`, `size`, `color`, `material`,
  etc.
- **Agent behavior:** the model should call this at the start of an `edit_build` request to identify
  the relevant objects. If the context is empty, fall back to `find_instances` / `inspect_instance`.
- **Bounded guarantees:** the context is capped at `MAX_RECENT_BUILD_CONTEXT` (50) objects and only
  contains paths from the most recent successful build.

`recent_build_context` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### delete_instance (Phase 8D)

- **Purpose:** Remove an existing instance by full path. Use this **only** when the user explicitly
  asks to remove an object from the recent build (e.g. "remove the sign you just created").
- **Execution model:** this tool sends a WebSocket `request` to the plugin. The plugin resolves the
  path live, confirms the instance exists, destroys it, and returns the deleted instance's identity.
- **Inputs (schema, validated before sending):**
  - `path` — required non-empty string. Full path to the instance (e.g. `"Workspace/ShopSign"`).
- **Agent behavior:** the Agent layer rejects `delete_instance` calls for paths that are not in the
  recent build context or touched in the current edit. This prevents arbitrary project deletion.
  When rejected, the step fails with `invalid_deletion` and the edit reports `build_failed`.
- **Bounded guarantees:** deletion is scoped to recently-built or currently-edited objects only.
- **Non-goals:** `delete_instance` is not a bulk cleanup tool; it only removes one explicitly named
  instance at a time.

`delete_instance` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### analyze_scene (Phase 9A)

- **Purpose:** Return a compact, bounded summary of the Workspace so the model can understand the
  existing scene before building or editing instead of issuing many low-level inspection calls.
- **Execution model:** this tool is **Agent-side orchestration**. It calls `inspect_hierarchy`
  (and optionally `find_instances` when a `query` is supplied) directly on the underlying
  connection, then compiles a deterministic summary. The individual inspection calls are not
  exposed to the model as separate tool results.
- **Inputs (schema, validated before sending):**
  - `depth` — optional integer, 1..6, default 3. How many levels of the hierarchy to traverse.
  - `max_nodes` — optional integer, 1..500, default 200. Hard cap on the number of nodes to inspect
    before truncation.
  - `query` — optional non-empty string. When supplied, top matches from `find_instances` are
    included as "relevant objects".
- **Summary contents:**
  - **landmarks** — SpawnLocation, Baseplate, Camera, and any landmark class instances, with paths
    and key properties.
  - **major_models** — Models and Folders with child counts and full paths.
  - **groups** — instances that share a common name prefix, grouped together with counts.
  - **class_counts** — how many instances of each class appear in the inspected tree.
  - **relevant_objects** — when a query is provided, up to 10 matching instances by name.
  - **truncated** — true when the scene exceeded `max_nodes`.
- **Bounded guarantees:** traversal depth and node count are strictly limited; output is compact;
  the tool is read-only and never modifies the project.
- **Non-goals:** `analyze_scene` is not a full dump, does not run arbitrary code, and does not use
  computer vision.

`analyze_scene` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### decompose_intent (Phase 9B)

- **Purpose:** Translate a natural-language build/edit request into a structured, bounded
  execution plan that uses only tools RBXForge already implements.
- **Execution model:** this tool is **Agent-side orchestration**. It is a pure local function that
  inspects the request (and an optional `scene_summary` from `analyze_scene`) and returns a plan
  dict. No WebSocket `request` is produced.
- **Inputs (schema, validated before sending):**
  - `request` — required non-empty string (max 500 chars). The user's natural-language goal.
  - `scene_summary` — optional object. The `result` dict from a prior `analyze_scene` call; used to
    resolve references like "the house" or "this room".
- **Plan contents:**
  - **goal** — the original request restated.
  - **action** — `build`, `edit`, `ambiguous`, or `unsupported`.
  - **reference_objects** — existing scene objects the request refers to.
  - **required_actions** — bounded list of concrete actions (max 5). Each entry has `tool`,
    `arguments`, `reason`, and `depends_on`.
  - **dependencies** — ordering constraints (list of prior-step indices per action).
  - **spatial_constraints** — intended placement relative to references (e.g. "build near
    SpawnLocation", "garage adjacent to House").
  - **verification_criteria** — checks the final state should satisfy.
  - **unsupported_capabilities** — requested capabilities the current toolset cannot perform
    (e.g., particles, terrain, lighting).
- **Bounded guarantees:** plans never exceed 5 steps, only reference implemented tools, and
  unsupported/ambiguous requests are rejected with a clear note instead of being hallucinated.
- **Non-goals:** `decompose_intent` is not a general planner, does not execute actions, does not
  change the project, and does not use a large language model.

`decompose_intent` is exposed to the Agent only; there is no separate REPL or one-shot CLI flag.

### history_summary, history_undo, history_redo (Phase 9C)

- **Purpose:** Provide transaction logging, audit trails, and differential undo/redo
  across all scene mutations executed during a session.
- **Tools:**
  - `history_summary`: returns recent mutations, total records, and `can_undo` / `can_redo` status.
  - `history_undo`: reverses the last mutation using Studio `ChangeHistoryService` or client fallback.
  - `history_redo`: re-applies the most recent undone mutation.
- **Inputs:**
  - `history_summary`: optional `limit` (`1..50`, default 10).
  - `history_undo`, `history_redo`: empty parameter objects.
- **CLI & REPL:** REPL commands `history [limit]`, `undo`, `redo`, plus one-shot flags
  `--history-summary-once`, `--undo-once`, and `--redo-once`.

### lint_project (Phase 10A)

- **Purpose:** Run static analysis and lint checks across the project hierarchy and Luau scripts.
- **Rule catalogue:**
  - `deprecated-task-api` (warning): detects global `wait()`, `spawn()`, `delay()`; suggests `task.*`.
  - `unyielding-loop` (error): detects `while true do` loops lacking yielding calls.
  - `global-leak` (warning): detects accidental undeclared global variable assignments.
  - `unanchored-floating-part` (warning): detects unanchored parts at height Y > 2.0.
  - `orphaned-instance` (error): detects instances referencing non-existent parent paths.
  - `dangling-primarypart` (error): detects Models referencing missing PrimaryParts.
  - `naming-whitespace` (warning): detects leading/trailing whitespace in instance names.
  - `generic-instance-name` (info): detects default container names in complex models.
- **Inputs:**
  - `target_path` — optional string (default `"Workspace"`).
  - `rules` — optional array of rule IDs to run.
- **CLI & REPL:** REPL command `lint [path]` and one-shot `--lint-project-once [--lint-target PATH]`.

### profile_scene (Phase 10B)

- **Purpose:** Perform comprehensive performance profiling, GPU draw call estimation,
  polygon budgeting, physics solver load analysis, and automated optimization recommendations.
- **Diagnostics & Metrics:**
  - `total_instances`, `part_count`, `mesh_part_count`, `model_count`, `folder_count`, `script_count`.
  - `light_count` and `shadow_casting_lights`.
  - `particle_emitter_count` (particles, beams, trails).
  - `unanchored_parts`, `collidable_parts`, and unanchored part ratio.
  - `estimated_triangles` calculated per instance shape and mesh metadata.
  - `estimated_draw_calls` factoring in material batching, transparency passes, and shadow maps.
  - `budget_violations` against configurable resource limits.
  - `recommendations` providing actionable guidance on physics anchoring, shadow reduction, and batching.
- **Inputs:**
  - `target_path` — optional string (default `"Workspace"`).
  - `depth` — optional integer recursion depth (1..10, default 5).
  - `budget` — optional dictionary of resource limits (`max_instances`, `max_parts`, `max_triangles`, `max_draw_calls`, `max_unanchored_parts`, `max_lights`, `max_particle_emitters`, `max_scripts`).
- **CLI & REPL:** REPL command `profile [path]` and one-shot `--profile-scene-once [--profile-target PATH] [--profile-depth DEPTH]`.

### repair_scene (Phase 10C)

- **Purpose:** Perform automated, reversible repairs on scene hierarchy, geometry, naming defects,
  and lighting overhead.
- **Auto-Repair Rules:**
  - `anchor_floating_parts`: automatically anchors unanchored BaseParts floating above ground level to prevent physics simulation destabilization.
  - `fix_dangling_primaryparts`: repairs Models referencing missing or detached PrimaryParts by assigning the first valid child BasePart.
  - `sanitize_instance_names`: strips invalid characters and whitespace from instance names to ensure proper path resolution.
  - `prune_orphaned_instances`: safely removes dangling instances referencing non-existent parent containers.
  - `optimize_lighting_shadows`: disables CastShadow on secondary PointLights and SpotLights exceeding performance thresholds.
- **Inputs:**
  - `target_path` — optional string (default `"Workspace"`).
  - `rules` — optional array of rule strings to run.
  - `dry_run` — optional boolean (default `false`). When `true`, returns proposed repair actions without mutating the scene.
- **Reversibility & History:** All mutations are recorded in `SessionHistory` and Studio `ChangeHistoryService` for differential undo/redo via `history_undo`.
- **CLI & REPL:** REPL command `repair [path]` and one-shot `--repair-scene-once [--repair-target PATH] [--repair-dry-run]`.

### export_package (Phase 11A)

- **Purpose:** Serializes an instance subtree into a portable canonical JSON PackageManifest with
  SHA-256 integrity verification.
- **Payload:** Extracts instance trees, normalizes properties (filtering transient IDs and paths),
  extracts Luau script sources, and computes a deterministic SHA-256 payload digest.
- **Inputs:**
  - `target_path` — optional string (default `"Workspace"`).
  - `name` — optional package name string (default `"Package"`).
  - `description` — optional description string.
  - `author` — optional author string (default `"RBXForge"`).
  - `output_file` — optional filesystem path to write the JSON manifest.
- **CLI & REPL:** REPL command `export [path] [file]` and one-shot `--export-package-once [--export-target PATH] [--export-output FILE]`.

### import_package (Phase 11A)

- **Purpose:** Deserializes, validates, and instantiates a PackageManifest into Studio with
  deterministic conflict resolution.
- **Conflict Strategies:**
  - `rename` (default): appends numerical suffix (`_1`, `_2`) to prevent naming collisions without data loss.
  - `overwrite`: replaces existing instances with identical names in target container.
  - `skip`: ignores colliding instances, keeping existing Studio objects intact.
- **Reversibility & History:** All imported instances record differential transactions into `SessionHistory` and Studio `ChangeHistoryService` for rollback.
- **Inputs:**
  - `manifest` — optional dictionary containing a canonical PackageManifest.
  - `package_file` — optional filesystem path to a PackageManifest JSON file.
  - `target_container_path` — optional string destination path (default `"Workspace"`).
  - `conflict_strategy` — optional enum (`"rename"`, `"overwrite"`, `"skip"`, default `"rename"`).
- **CLI & REPL:** REPL command `import [file] [path] [strategy]` and one-shot `--import-package-once [--package-file FILE] [--import-target PATH] [--import-strategy STRATEGY]`.

### sync_session (Phase 11B)

- **Purpose:** Synchronizes scene state, enforces operational locks, and detects concurrent mutations across clients and autonomous agents.
- **Operational Locks:**
  - Lock hierarchy paths to prevent concurrent race conditions and collisions.
  - Granular lock acquisition and release with client identity tracking.
  - Reentrant locks with automatic lease refreshes.
- **Concurrency & Delta Resolution:**
  - Sequence numbers and vector clocks for partial ordering across distributed agents.
  - Computes differential change deltas across instance trees.
  - Merge strategies: `last_write_wins` (default), `local_wins`, `remote_wins`.
- **Inputs:**
  - `client_id` — optional client identifier string (default `"agent-1"`).
  - `target_path` — optional target container path (default `"Workspace"`).
  - `lock_action` — optional enum (`"acquire"`, `"release"`, `"none"`, default `"none"`).
  - `conflict_strategy` — optional enum (`"last_write_wins"`, `"local_wins"`, `"remote_wins"`, default `"last_write_wins"`).
  - `remote_deltas` — optional array of remote change delta objects.
- **CLI & REPL:** REPL commands `sync [path]` and `lock <acquire|release> [path] [client_id]`; one-shot `--sync-session-once [--sync-target PATH] [--sync-lock-action ACTION] [--sync-client-id CLIENT]`.

### bundle_assets (Phase 12A)

- **Purpose:** Packages multi-model scene hierarchies into deduplicated, dependency-ordered asset bundles with content hashing and integrity validation.
- **Dependency Graph Resolution:**
  - Constructs DAG of all bundled instances and dependencies.
  - Deterministic Kahn's topological sort for safe deployment ordering.
  - Cycle detection via DFS with automatic back-edge cycle breaking for robust packaging.
- **Content Deduplication:**
  - Content-addressable SHA-256 hashing across properties and code.
  - Merges duplicate models and parts, automatically remapping dependency references.
- **Inputs:**
  - `target_path` — optional target container path (default `"Workspace"`).
  - `name` — optional bundle name (default `"AssetBundle"`).
  - `version` — optional bundle semantic version (default `"1.0.0"`).
  - `output_file` — optional file path to save bundle JSON.
  - `deduplicate` — optional boolean (default `true`).
- **CLI & REPL:** REPL command `bundle [path] [file]` and one-shot `--bundle-assets-once [--bundle-target PATH] [--bundle-name NAME] [--bundle-output FILE]`.

### orchestrate_scene (Phase 12B)

- **Purpose:** Executes autonomous multi-stage scene pipelines with end-to-end stage progression, shared context passing, automated condition verification, and transactional failure recovery rollback.
- **Pipeline Architecture:**
  - `OrchestrationStep` and `OrchestrationPipeline` define discrete lifecycle stages (e.g. analysis, planning, construction, scripting, inspection, verification, profiling).
  - `OrchestrationContext` enables cross-stage state propagation, dynamic variable interpolation, and milestone tracking.
  - Granular stage progression rules with pre-conditions and post-conditions.
- **Failure Recovery & Rollbacks:**
  - Configurable recovery policies: `rollback` (default, reverts modifications via `history_undo` / checkpoints), `retry`, `abort`, or `ignore`.
  - Captures snapshot states prior to critical lifecycle transitions.
- **Inputs:**
  - `goal` — required string describing the target scene objective (e.g. `"Build an interactive medieval arena with torches and collision gates"`).
  - `stages` — optional array of stage names (defaults to `["analyze", "plan", "build", "script", "verify"]`).
  - `target_path` — optional target container path (default `"Workspace"`).
  - `recovery_policy` — optional enum (`"rollback"`, `"abort"`, `"retry"`, `"ignore"`, default `"rollback"`).
  - `max_retries` — optional integer (0..5, default 2).
- **CLI & REPL:** REPL command `orchestrate <goal>` and one-shot `--orchestrate-scene-once [--orchestrate-goal GOAL]`.

## Conceptual Tool List

This is a starting list, not a final API. Tools will be added, removed, and refined during
implementation.

| Tool | Category | Purpose (conceptual) |
| --- | --- | --- |
| `inspect_project` | Project awareness | Get an overview of the project structure |
| `search_instances` | Project awareness | Find instances by name, type, or property |
| `get_instance` | Project awareness | Read details of a specific instance |
| `create_instance` | Modify | Create a new instance (part, model, folder, script, etc.) |
| `modify_instance` | Modify | Change properties of an existing instance |
| `delete_instance` | Modify | Remove an instance |
| `move_instance` | Modify | Change position / parent |
| `rotate_instance` | Modify | Change orientation |
| `scale_instance` | Modify | Change size / scale |
| `create_script` | Gameplay logic | Create a Luau script |
| `modify_script` | Gameplay logic | Edit a Luau script's source |
| `create_ui` | UI | Create UI elements |
| `run_luau` | Execution | Run a Luau snippet in the project context |
| `verify` | Verification | Confirm a change exists and matches intent |

These names match the conceptual set in the product vision. Some vision examples were worded as
`create_part`, `create_model`, `create_folder`; here they are grouped under `create_instance`
with a `type` parameter. The exact granularity is **not decided** and is an open design question.
`create_part` is implemented (Phase 2B) as the first concrete tool and serves as the template for
the future `create_instance`.

## Tool Anatomy

Each tool is described conceptually by:

- **Purpose:** What the tool is for.
- **Inputs (conceptual):** The kind of arguments the tool needs, described functionally rather
  than as a final schema.
- **Expected output:** What the agent can expect back (success/failure, plus data).
- **Why the agent might use it:** Typical situations where the tool is the right choice.

> **Implemented tool anatomy (Phase 2B/4A/4B/4C/6A/6B/7A):** every registered tool carries machine-readable
> metadata — `name`, `description`, and an `input_schema` — and the CLI validates arguments
> against that schema before sending a `request`. `create_part` (Phase 2B), `inspect_hierarchy`
> (Phase 4A), `find_instances` (Phase 4B), `inspect_instance` (Phase 4C), and `create_script`
> (Phase 6A) are plugin tools; `modify_instance` (Phase 6B) also runs over the plugin protocol;
> `asset_search` (Phase 7A) is the first **local-HTTP** tool (same registry, no plugin `request`).
> The Phase 4D agent loop calls exactly these tools and the conceptual entries below are still
> being designed.

---

### inspect_project

- **Purpose:** Get a structural overview of the currently open Roblox project so the agent
  understands what exists before acting.
- **Inputs (conceptual):** Optional filter/scope (e.g. top-level only, a subtree).
- **Expected output:** A tree or summary of instances, folders, and scripts.
- **Why the agent might use it:** Starting a task that touches an unknown project; choosing where
  to place a new object.

### search_instances

> **Note:** the name-search subset of this idea is now **implemented as `find_instances`
> (Phase 4B)**. This entry remains conceptual for the full version (search by class type /
> property value, parent scope).

- **Purpose:** Find specific instances by name, class type, or property value.
- **Inputs (conceptual):** Search query (name/type/property), optional parent scope.
- **Expected output:** Matching instances (or "none found").
- **Why the agent might use it:** Locating "Town", an existing shop, or a folder to extend.

### get_instance

> **Note:** a minimal, allowlisted single-instance read is now **implemented as
> `inspect_instance` (Phase 4C)** — identity, full path, and a small safe-property set. This
> entry remains conceptual for the full version (arbitrary/requested properties).

- **Purpose:** Read full details of a single instance.
- **Inputs (conceptual):** Reference to the instance.
- **Expected output:** The instance's properties, children, and location in the tree.
- **Why the agent might use it:** Inspecting a specific object before modifying it.

### create_instance

- **Purpose:** Create a new instance (Part, Model, Folder, etc.) in the project.
- **Inputs (conceptual):** Class type, name, parent, initial properties.
- **Expected output:** Success/failure plus the created instance's reference.
- **Why the agent might use it:** "create a red cube", "create a folder", "create a model".

### modify_instance

- **Purpose:** Change properties of an existing instance.
- **Inputs (conceptual):** Instance reference, property/value pairs to set.
- **Expected output:** Success/failure plus confirmation of the new property values.
- **Why the agent might use it:** "make the cube red", "rename the model".
- **Implemented (Phase 6B):** `path` (required non-empty string, full path from Workspace, e.g.
  `"Workspace.SpawnLocation"` or `"Workspace/SpawnLocation"`) and `properties` (required non-empty
  object of at least one **allowlisted** property). Result:
  `{ path, className, changed }`. `properties` keys use the tool's Model 1 names, not Luau property
  names. BasePart keys: `position`/`size` (object with numeric `x`, `y`, `z`), `anchored`/
  `can_collide` (boolean), `transparency` (number in `0..1`), `color` (one of `"red"`, `"blue"`,
  `"green"`, `"yellow"`, `"white"`, `"black"`, `"gray"`), `material` (same fixed list as
  `create_part`). SpawnLocation keys: `enabled`/`neutral` (boolean), `duration` (number `>= 0`),
  `team_color` (one of `"Really red"`, `"Bright blue"`, `"Bright green"`, `"Bright yellow"`,
  `"White"`, `"Black"`, `"Medium stone grey"`). The CLI validates the whole request first and the
  plugin re-validates as defense in depth; unknown keys, wrong types, empty `properties`, and
  out-of-range values return `invalid_params` (nothing is applied). A path that does not resolve to
  an instance returns `not_found`. Only the requested keys are written and echoed back in
  `changed`; every other property is left untouched.

### delete_instance

- **Purpose:** Remove an instance from the project.
- **Inputs (conceptual):** Instance reference.
- **Expected output:** Success/failure.
- **Why the agent might use it:** Removing objects the user asked to remove.
- **Safety note:** Destructive; safe-deletion/undo semantics are an open decision (U-001).

### move_instance

- **Purpose:** Change an instance's position and/or parent.
- **Inputs (conceptual):** Instance reference, target position, optional new parent.
- **Expected output:** Success/failure plus the new position/parent.
- **Why the agent might use it:** "move the cube forward", "put the shop near the town".

### rotate_instance

- **Purpose:** Change an instance's orientation.
- **Inputs (conceptual):** Instance reference, rotation/angles.
- **Expected output:** Success/failure plus the new orientation.
- **Why the agent might use it:** Angling a sign, wall, or door.

### scale_instance

- **Purpose:** Change an instance's size/scale.
- **Inputs (conceptual):** Instance reference, size/scale values.
- **Expected output:** Success/failure plus the new size.
- **Why the agent might use it:** "make the cube bigger".

### create_script

- **Purpose:** Create a Luau script (Script, LocalScript, ModuleScript) in the project.
- **Inputs (conceptual):** Script type, name, parent, source content.
- **Expected output:** Success/failure plus the script's reference.
- **Why the agent might use it:** Adding gameplay logic (Phase 6).
- **Implemented (Phase 6A):** `name` (required non-empty string), `type` (optional, one of
  `"Script"`, `"LocalScript"`, `"ModuleScript"`, default `"Script"`), `parent_path` (optional
  game-rooted path, e.g. `"ServerScriptService.Scripts"`; when omitted the plugin uses the
  per-type default container: `ServerScriptService` for Script, `StarterPlayer.StarterPlayerScripts`
  for LocalScript, `ReplicatedStorage` for ModuleScript), and `source` (optional Luau source,
  default empty). Result: `{ name, type, parent_path, path, source_length }`. The CLI validates
  `name`/`type`/`source` first and the plugin re-validates and resolves the parent; an unresolvable
  `parent_path` returns `not_found`.

### modify_script

- **Purpose:** Edit an existing Luau script's source.
- **Inputs (conceptual):** Script reference, new source (or a patch).
- **Expected output:** Success/failure.
- **Why the agent might use it:** Fixing or extending gameplay logic.
- **Implemented (Phase 6C):** `path` (required game-rooted path to the script, e.g.
  `"ServerScriptService/GameManager"`), `source` (required string of Luau source code),
  and `mode` (optional string, `"replace"` or `"append"`, default `"replace"`).
  Result: `{ name, class, path, source_length, mode }`. The CLI validates schema,
  and the plugin resolves the instance, confirms it is a `LuaSourceContainer`, updates
  `target.Source`, and reports the outcome.

### create_ui

- **Purpose:** Create UI elements (ScreenGui, Frames, TextLabels, etc.).
- **Inputs (conceptual):** UI hierarchy and properties.
- **Expected output:** Success/failure plus the created UI's reference.
- **Why the agent might use it:** "add UI to show the player's gold", "create a health bar".
- **Implemented (Phase 5D):** `name` (required non-empty string), `type` (optional, one of
  `"ScreenGui"`, `"Frame"`, `"TextLabel"`, `"TextButton"`, `"ImageLabel"`, `"TextBox"`, default `"ScreenGui"`),
  `parent_path` (optional game-rooted path, e.g. `"StarterGui"`, `"StarterGui/HUD"`; when omitted
  `ScreenGui` defaults to `StarterGui`), `enabled` (boolean, default true for ScreenGui),
  `resetOnSpawn` (boolean, default false for ScreenGui), `visible` (boolean, default true for GuiObjects),
  `text` (optional string for text-bearing elements), `background_color` (optional color name from the
  standard palette), `text_color` (optional color name). Result: `{ name, type, class, parent_path, path, ... }`.
  The CLI validates schema, and the plugin instantiates and parents the element in Roblox Studio.

### create_folder

- **Purpose:** Create a Folder in the project for organizing instances.
- **Inputs (conceptual):** Folder name and optional parent path.
- **Expected output:** Success/failure plus the created folder's path and metadata.
- **Why the agent might use it:** "create a folder named Props", organizing parts and models into clean hierarchies.
- **Implemented (Phase 5E):** `name` (required non-empty string), `parent_path` (optional game-rooted
  path, e.g. `"Workspace"`, `"ReplicatedStorage"`; defaults to `"Workspace"`). Result: `{ name, class: "Folder", parent_path, path }`.
  The CLI validates schema, and the plugin instantiates and parents the Folder in Studio.

### create_model

- **Purpose:** Create a Model in the project for grouping parts.
- **Inputs (conceptual):** Model name, optional parent path, and optional PrimaryPart path.
- **Expected output:** Success/failure plus the created model's path and metadata.
- **Why the agent might use it:** "create a model called CastleModel", grouping building components.
- **Implemented (Phase 5E):** `name` (required non-empty string), `parent_path` (optional game-rooted
  path, e.g. `"Workspace"`; defaults to `"Workspace"`), `primary_part_path` (optional path to a BasePart
  within the model hierarchy to assign as `PrimaryPart`). Result: `{ name, class: "Model", parent_path, path, primary_part }`.
  The CLI validates schema, and the plugin instantiates the Model, resolves the optional PrimaryPart, and parents it in Studio.

### create_remote

- **Purpose:** Create RemoteEvents and RemoteFunctions for networking.
- **Inputs (conceptual):** Remote name, type (RemoteEvent or RemoteFunction), and parent path.
- **Expected output:** Success/failure plus the created remote's path and metadata.
- **Why the agent might use it:** "create a remote event named PlayerDied", establishing communication between client scripts and server scripts.
- **Implemented (Phase 6D):** `name` (required non-empty string), `type` (optional, `"RemoteEvent"` or
  `"RemoteFunction"`, default `"RemoteEvent"`), `parent_path` (optional game-rooted path, defaults to
  `"ReplicatedStorage"`). Result: `{ name, type, class, parent_path, path }`. The CLI validates schema,
  and the plugin instantiates and parents the remote object in Studio.

### run_luau

- **Purpose:** Run a Luau snippet in the project context (in Studio, via the plugin).
- **Inputs (conceptual):** Luau source, optional execution scope.
- **Expected output:** Results/return values, or errors.
- **Why the agent might use it:** Computations, queries, and advanced verification that the
  structured tools do not cover.
- **Implemented (Phase 6E):** `code` (required non-empty string), `description` (optional string).
  Result: `{ output, execution_time_ms }`. The CLI validates schema, and the Studio plugin executes
  the code within a sandboxed `pcall` returning evaluated/printed output or safe error messages.

### save_checkpoint

- **Purpose:** Snapshot scene hierarchy state under a target path for state tracking and recovery.
- **Inputs (conceptual):** Checkpoint name and target container path.
- **Expected output:** Checkpoint name, target path, instance count, timestamp.
- **Why the agent might use it:** "save checkpoint before building", establishing a safe snapshot before risky multi-step alterations.
- **Implemented (Phase 8E):** `name` (required alphanumeric string), `target_path` (optional, defaults to `"Workspace"`).
  Result: `{ name, target_path, instance_count, timestamp }`.

### restore_checkpoint

- **Purpose:** Restore scene state from a named checkpoint.
- **Inputs (conceptual):** Checkpoint name.
- **Expected output:** Checkpoint name, target path, instance count, restored boolean flag.
- **Why the agent might use it:** "restore checkpoint called before_arena", recovering from failed build experiments.
- **Implemented (Phase 8E):** `name` (required alphanumeric string). Result: `{ name, target_path, instance_count, restored }`.

### verify

- **Purpose:** Confirm that a change actually exists and matches intent.
- **Inputs (conceptual):** What to check (instance exists, property value, script runs).
- **Expected output:** Pass/fail with details.
- **Why the agent might use it:** Every executed change should be verified (see
  [AGENT.md](./AGENT.md)). What "verified" means per tool is an open decision (U-005).

## Design Notes

- The list above is **conceptual**. Exact names, arguments, and schemas are open questions.
- **Implemented registry (Phase 2B/4A/4B/4C/6A):** the CLI keeps a `ToolRegistry` keyed by tool name;
  each `Tool` carries `name`, `description`, and `input_schema` and knows how to turn validated
  arguments into a protocol request/response exchange. Adding a tool later means registering one
  more `Tool` — no protocol changes required. `inspect_hierarchy` (Phase 4A), `find_instances`
  (Phase 4B), `inspect_instance` (Phase 4C), and `create_script` (Phase 6A) demonstrate this: each
  shipped with no protocol changes, only a new client-side `Tool` and a matching plugin-side handler.
  The Phase 4D multi-step agent loop shipped with **no** registry/protocol changes at all — it
  reuses the existing tools. `asset_search` (Phase 7A) extended the pattern one step further: no
  plugin-side handler at all, because its execution is a local HTTP call (see
  [PROTOCOL.md](./PROTOCOL.md)).
- Some tools overlap with what the plugin natively does; the tool layer adds agent-facing
  semantics on top.
- Verification should not necessarily be a separate tool call — it may be folded into tool
  results. This is an open design question.
- The tool set will grow with the roadmap (e.g. gameplay-specific tools in Phase 6).
