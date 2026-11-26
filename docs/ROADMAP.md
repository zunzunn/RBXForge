# RBXForge — Roadmap

> **Status:** Planned. No dates are assigned. Phases are ordered and build on one another.
> Each phase must be verified before the next one begins.

## Roadmap Rules

- One focused capability per milestone.
- Verify before proceeding.
- Fix failures before moving forward.
- Do not combine multiple major milestones into one implementation.
- These phases are **not** claims about what exists today — they are a plan.

---

## Phase 0 — Project Definition

**Goal:** Establish an authoritative, readable project context that future agents use before
making changes.

**Deliverables:**

- `/docs` documentation set (this roadmap included).
- Root `README.md`.
- Recorded architecture decisions.

**Verification criteria:**

- All planned documentation files exist.
- Documents do not contradict each other.
- Architecture matches the recorded decisions.
- No implementation code exists yet.

**Dependencies:** None.

**Explicitly NOT included:** Any CLI, agent, plugin, protocol, or tool implementation.

---

## Phase 1 — Studio Connection

> **Status:** In progress. The minimal channel, plugin, and client exist
> (`cli/rbxforge.py`, `plugin/rbxforge.lua`, protocol in [PROTOCOL.md](./PROTOCOL.md)).
> The CLI↔plugin protocol is verified with automated tests; the plugin still needs a final
> verification run inside Roblox Studio (see the "How to run" notes in the repo README).

**Goal:** RBXForge can communicate with the Roblox Studio plugin.

**Deliverables:**

- A minimal communication channel (local WebSocket connection, per the protocol in
  [PROTOCOL.md](./PROTOCOL.md)). **Done** — `hello`/`welcome` handshake and `ping`/`pong`.
- A minimal Studio plugin that connects and can acknowledge requests. **Done** —
  `plugin/rbxforge.lua`.
- A minimal client side that can open the connection. **Done** — `cli/rbxforge.py` runs the
  local WebSocket server and logs connections/disconnections.

**Verification criteria:**

- RBXForge can send a message to the plugin and receive a response.
- The connection is local and requires no external server.
- The plugin can be loaded inside Roblox Studio without errors.

**Dependencies:** Phase 0.

**Explicitly NOT included:** Creating or modifying actual Studio objects yet. Full tool system.
AI agent.

---

## Phase 2 — Basic Studio Tools

**Goal:** Create and modify simple Roblox Instances.

**Deliverables:**

- A small, working set of tools (e.g. create / modify / move simple objects).
- The plugin implements the corresponding Studio operations.

**Verification criteria:**

- A tool can create an object that actually appears in the open Studio project.
- A tool can modify an existing object.
- Each tool returns a success or failure response.

**Dependencies:** Phase 1.

**Explicitly NOT included:** AI agent. Complex structures. Gameplay logic.

---

## Phase 3 — First Agent Loop

> **Status:** In progress. Phase 3A (provider layer), Phase 3B (single-step agent), and
> Phase 3C (interactive AI REPL) are **Done**: a provider-agnostic inference interface
> (`cli/providers.py`) with Ollama + mock backends and env-based configuration; an agent
> (`cli/agent.py`) that turns one natural-language prompt into a structured tool call executed
> through the `ToolRegistry`; and a REPL where ordinary text reaches Studio via the agent
> (see [AI.md](./AI.md)). The multi-step agent loop was delivered in **Phase 4D** (below) as a
> bounded inspect → act loop, and a hosted **Groq** backend was added in **Phase 4E** (below);
> a full plan → verify → fix cycle is still future work.

**Goal:** Prompt → tool selection → execution → verification.

**Deliverables:**

- An interactive agent that receives a prompt, selects tools, executes them, and reports.
- Basic verification of the outcome.

**Verification criteria:**

- `RBXForge > create a red cube` results in a red cube in Studio, verified and reported.
- The loop handles a simple failure by diagnosing and reporting it.

**Dependencies:** Phases 1 and 2.

**Explicitly NOT included:** Full project awareness. Complex multi-step feature construction.

---

## Phase 4 — Project Awareness

**Goal:** Inspect and understand the existing project.

**Phase 4A (done):** basic project inspection — the `inspect_hierarchy` tool snapshots the
current `workspace` as a bounded Name/ClassName tree (configurable depth, default 3, max 50,
with truncation flagged). Implemented end-to-end (CLI registry + validation, plugin handler,
protocol, docs, tests). Deliberately minimal: **no** search, indexing, spatial reasoning,
caching, or arbitrary property serialization.

**Phase 4B (done):** hierarchy search — the `find_instances` tool searches the live Workspace
hierarchy by instance name (case-insensitive substring match) and returns a bounded list of
`{ name, className, path }` matches (default 20, max 100) with a total count and truncation
flag. Implemented end-to-end (same CLI registry + validation, plugin handler, protocol, docs,
tests). No protocol changes were needed. Deliberately minimal: it reads the live hierarchy on
every request — **no** caching or indexing yet — and does not do arbitrary property inspection.

**Phase 4C (done):** single-instance inspection — the `inspect_instance` tool resolves one
instance by its full path and returns its identity (`name`, `className`), full path, parent
path, and a small **allowlisted** set of safe properties (BasePart / SpawnLocation / Model /
GuiObject; see [TOOLS.md](./TOOLS.md)). Implemented end-to-end (same CLI registry + validation,
plugin handler, protocol, docs, tests). No protocol changes were needed beyond one new `not_found`
error code. Deliberately minimal: strict path validation, **no** arbitrary property reflection,
**no** recursive descendant inspection, and **no** caching/indexing — each path is resolved
against the live hierarchy per request.

**Phase 4D (done):** AI project context — the **bounded multi-step agent loop**. The agent can
inspect the live Roblox project when needed *before* executing a tool:

- The model may call `find_instances` or `inspect_instance` (and `inspect_hierarchy`) to gather
  context; each successful tool result is returned to the model as a **bounded, compacted**
  payload (capped lists, truncated strings, a hard serialized-character budget — unbounded
  hierarchy/property data is never exposed to the model).
- The loop eventually executes an action tool such as `create_part`, then returns a concise final
  `AgentResult`.
- **Safety:** at most **5 tool calls per request** (`max_tool_calls`); every call goes through the
  existing `ToolRegistry` with validation unchanged; no arbitrary Lua/code execution; no new
  Studio tools; no automatic modification except through the existing action tools; the loop
  returns a clear failure (`unknown_tool` / `invalid_arguments` / `execution_failed` /
  `provider_error` / `malformed_output` / `max_tool_calls`) instead of guessing; single-step
  requests behave exactly as before.
- Implemented in `cli/agent.py` only — **no** new tools, **no** plugin/WebSocket protocol
  changes. Deterministic multi-step tests use the mock provider (no model needed).

**Phase 4E (done):** a second real AI backend — **Groq**. `GroqProvider` in `cli/providers.py`
speaks Groq's OpenAI-compatible chat API (`POST {base_url}/chat/completions`), selected with
`RBXFORGE_PROVIDER=groq`:

- Configured via `RBXFORGE_API_KEY` (required; never hard-coded — missing key raises
  `ProviderConfigError` up front), `RBXFORGE_MODEL`, and `RBXFORGE_BASE_URL` (default
  `https://api.groq.com/openai/v1`; kept distinct from Ollama's default).
- Same `Provider` interface, same typed errors, and the same JSON-in-text tool calling as
  Ollama — the Phase 3B/4D agent and the interactive REPL work unchanged against a hosted model.
- No API calls to real Groq in tests; a fake in-process `/chat/completions` server covers
  selection, configuration, success (request body + Bearer auth verified), timeout, connection
  error, HTTP/error payloads, and response parsing.
- **No** provider-native tool calling yet (still JSON-in-text); `OllamaProvider` and
  `MockProvider` are unchanged; **NVIDIA NIM is still not implemented**; no changes to Studio
  tools, the plugin, or the WebSocket protocol.

**Remaining deliverables:**

- Project inspection tooling (e.g. generalized search by class type / property).
- Indexing that loads only relevant context into the AI.
- Behavior that avoids duplicate systems where possible.
- Full plan → verify → fix cycling (beyond the bounded phase 4D loop).

**Verification criteria:**

- The agent can answer what exists in the project (e.g. find "Town") — now feasible via the
  Phase 4D loop's inspection tools.
- The agent plans changes around existing systems instead of duplicating them.

**Dependencies:** Phase 3.

**Explicitly NOT included:** Full autonomous gameplay construction.

---

## Phase 5 — Building Systems

> **Status:** Done. Phase 5A (create_part color enum), Phase 5B
> (create_part physics flags: `anchored` / `can_collide`), Phase 5C
> (create_part material enum with default `"Plastic"`), Phase 5D
> (create_ui for ScreenGui, Frame, TextLabel, TextButton, ImageLabel, TextBox),
> and Phase 5E (create_folder and create_model for organizing and grouping instances) are **Done**.

**Goal:** Models, structures, and UI.

**Deliverables:**

- Multi-object modeling (models, groups, folders).
- UI creation.
- Reusable structures (e.g. a small shop).

**Verification criteria:**

- `RBXForge > build a small medieval shop` produces a coherent multi-object structure.
- `RBXForge > add UI` produces UI that appears in Studio.

**Dependencies:** Phases 3 and 4.

**Explicitly NOT included:** Gameplay logic and scripts beyond the simplest cases.

### Phase 5D — UI Creation (create_ui)

> **Status:** Done. `create_ui` creates ScreenGuis, Frames, TextLabels, TextButtons,
> ImageLabels, and TextBoxes inside Roblox Studio with StarterGui defaults, styling,
> and post-creation verification.

**Goal:** let RBXForge spawn and structure user interfaces inside Roblox Studio for
requests like "create a health bar", "add a gold counter UI", or "make an inventory screen".

**Deliverables:**

- `create_ui` tool registered in the CLI `ToolRegistry` (schema: `name` required;
  optional `type` [ScreenGui, Frame, TextLabel, TextButton, ImageLabel, TextBox],
  `parent_path` default `StarterGui`, `enabled`, `resetOnSpawn`, `visible`, `text`,
  `background_color`, `text_color`).
- Studio plugin handler (`plugin/rbxforge.lua`): validates parameters, resolves
  parent from `game` root (defaults `ScreenGui` to `StarterGui`), instantiates the UI element,
  applies layout and styling, and returns verified path.
- Agent integration (`cli/agent.py`): registered in `ACTION_TOOLS` so executing it completes
  an action step or participates in multi-step build mode (`plan_build`).
- Intent decomposition (`cli/intent.py`): recognizes UI build requests and decomposes them
  into bounded `create_ui` steps.

**Verification criteria:**

- Automated tests cover schema validation, parent resolution, UI type dispatch,
  REPL/one-shot execution, and agent loop action tool integration.
- `RBXForge > create a health bar UI` produces a verified UI structure in `StarterGui`.

**Dependencies:** Phases 1–4.

### Phase 5E — Models & Folders (create_folder, create_model)

> **Status:** Done. `create_folder` and `create_model` create organizational containers
> and grouped Model hierarchies in Roblox Studio with Workspace defaults and PrimaryPart support.

**Goal:** let RBXForge organize scene objects into Folders and group related parts into
Models for requests like "create a folder named Props" or "create a model called CastleModel".

**Deliverables:**

- `create_folder` and `create_model` tools registered in the CLI `ToolRegistry` (schema: `name`
  required; optional `parent_path` defaulting to `Workspace`; `create_model` supports optional
  `primary_part_path`).
- Studio plugin handlers (`plugin/rbxforge.lua`): validates parameters, resolves game-rooted
  parent, instantiates Folder or Model, assigns `PrimaryPart` if specified, and returns verified path.
- Agent integration (`cli/agent.py`): registered in `ACTION_TOOLS` and `PLAN_ALLOWED_TOOLS` so
  the model can execute container creation directly or as part of structured build plans.
- Intent decomposition (`cli/intent.py`): decomposes folder and model requests into `create_folder`
  and `create_model` actions with name extraction.

**Verification criteria:**

- Protocol, REPL, and CLI one-shot tests verify tool schema and execution.
- Agent loop tests confirm single-step action execution and error reporting.
- Intent decomposition tests verify folder and model plan generation.

**Dependencies:** Phases 1–4.

---

## Phase 6 — Gameplay Logic

**Goal:** Luau and complete gameplay features.

**Deliverables:**

- Script creation and modification.
- RemoteEvents / RemoteFunctions.
- Data systems, inventories, combat, quests, NPCs — progressively.

**Verification criteria:**

- Scripts are created and placed correctly.
- Simple gameplay features function (verified by the agent where possible).

**Dependencies:** Phases 3, 4, 5.

**Explicitly NOT included:** Full autonomous debugging and self-correction at scale.

### Phase 6C — Script Modification (modify_script)

> **Status:** Done. `modify_script` edits the source code of existing Scripts, LocalScripts,
> and ModuleScripts inside Roblox Studio with replacement and append modes.

**Goal:** let RBXForge modify and update Luau gameplay scripts for requests like "update the game manager script", "modify script at ServerScriptService/GameManager", or "add gold drop logic to the script".

**Deliverables:**

- `modify_script` tool registered in the CLI `ToolRegistry` (schema: required `path` and `source`, optional `mode` ["replace", "append"]).
- Studio plugin handler (`plugin/rbxforge.lua`): validates parameters, resolves game-rooted instance, verifies the target is a `LuaSourceContainer`, updates `target.Source`, and returns metadata with updated source length.
- Agent integration (`cli/agent.py`): registered in `ACTION_TOOLS` and `PLAN_ALLOWED_TOOLS` with post-action verification and edit-mode tracking.
- Intent decomposition (`cli/intent.py`): decomposes script modification requests into `modify_script` actions with target path extraction.

**Verification criteria:**

- Automated protocol tests cover schema validation, one-shot CLI execution, and REPL registration.
- Agent loop scenarios verify single-step action execution and error reporting.
- Intent decomposition tests verify script modification plan generation.

**Dependencies:** Phases 1–5, Phase 6A.

### Phase 6D — Client-Server Remotes (create_remote)

> **Status:** Done. `create_remote` creates RemoteEvent and RemoteFunction instances
> in ReplicatedStorage for networking and client-server communication.

**Goal:** let RBXForge spawn network remotes for requests like "create a remote event named PlayerDied" or "create a remote function called GetData".

**Deliverables:**

- `create_remote` tool registered in the CLI `ToolRegistry` (schema: required `name`, optional `type` ["RemoteEvent", "RemoteFunction"], optional `parent_path` defaulting to `ReplicatedStorage`).
- Studio plugin handler (`plugin/rbxforge.lua`): validates parameters, instantiates RemoteEvent/RemoteFunction, resolves parent, and returns verified path.
- Agent integration (`cli/agent.py`): registered in `ACTION_TOOLS` and `PLAN_ALLOWED_TOOLS`.
- Intent decomposition (`cli/intent.py`): decomposes remote event and function requests into `create_remote` actions.

**Verification criteria:**

- Protocol, REPL, and CLI one-shot tests cover schema validation and execution.
- Agent loop scenarios verify single-step action execution.
- Intent decomposition tests verify remote plan generation.

**Dependencies:** Phases 1–5.

### Phase 6E — Sandboxed Luau Execution (run_luau)

> **Status:** Done. `run_luau` executes arbitrary Luau code in Studio within a sandboxed `pcall`, returning output and execution metrics.

**Goal:** empower the agent with custom queries, calculations, and runtime inspections inside Roblox Studio for requests like "how many children are in workspace?" or "run luau snippet".

**Deliverables:**

- `run_luau` tool registered in the CLI `ToolRegistry` (schema: required `code`, optional `description`).
- Studio plugin handler (`plugin/rbxforge.lua`): sandboxed `pcall` execution with output stringification and elapsed time tracking.
- CLI & REPL wiring: `run_luau` REPL command, `--run-luau-once`, and `--code` CLI flag.
- Agent loop integration: read-only query tool whose evaluated output is fed back into multi-step reasoning.
- Intent decomposition (`cli/intent.py`): translates Luau evaluation intents into `run_luau` steps.

**Verification criteria:**

- Protocol, REPL, and CLI one-shot tests cover validation, execution success, and compilation error handling.
- Agent loop multi-step scenarios verify reasoning over returned outputs.
- Intent decomposition tests verify Luau code evaluation planning.

**Dependencies:** Phases 1–5, Phase 6A–D.

---

## Phase 7 — Autonomous Game Development

**Goal:** Advanced planning, debugging, and multi-step feature construction.

**Deliverables:**

- More advanced planning across multiple features.
- Automated diagnosis and fixing of failures.
- Long multi-step feature construction sessions.

**Verification criteria:**

- RBXForge completes multi-step features with verification at each step.
- Failures are diagnosed and fixed without starting from scratch.

**Dependencies:** Phases 3–6.

**Explicitly NOT included:** Anything that cannot be verified inside the open Studio project.

### Phase 7A — Asset Discovery (Open Cloud Creator Store)

> **Status:** Implementing / done. `asset_search` (read-only Creator Store search over the
> Open Cloud API) is implemented and verified with automated tests.

**Goal:** let the agent discover **real** Roblox assets (models, decals, audio, plugins,
meshes, videos, font families) without touching the open Studio project.

**Deliverables:**

- `cli/roblox_assets.py`: a read-only Open Cloud Creator Store search client (API key from the
  environment, `x-api-key` header, HTTP 429 retry with backoff, typed errors, defensive parsing).
- `asset_search` tool registered in the CLI `ToolRegistry` and exposed to the REPL
  (`asset_search <query> [max_results]`), the one-shot CLI (`--asset-search-once`), and the
  agent (never an action tool — it does not end the loop).
- Bounded structured results: `{ query, asset_type, max_results, count, total, truncated,
  results }`.

**Verification criteria:**

- Automated tests cover config, request/response parsing, HTTP errors, rate limiting,
  timeouts, schema validation, REPL/one-shot exit codes, and agent exposure.
- The tool never sends a WebSocket `request` and never modifies the project/plugin.

**Dependencies:** Phases 3, 4.

**Explicitly NOT included:** inserting/cloning/downloading/purchasing assets; the general
autonomous-development goals of Phase 7.

### Phase 7B — Asset Ranking / Recommendation (Open Cloud Creator Store)

> **Status:** Done. `recommend_assets` (a bounded, deterministic ranking layer on top of the
> Phase 7A read-only search) is implemented and verified with automated tests.

**Goal:** let the agent turn a natural-language request (e.g. "recommend a good shop model")
into a short, **explainable** list of real Creator Store assets it can speak to with confidence.

**Deliverables:**

- `cli/asset_ranking.py`: a pure, deterministic, read-only ranking layer. Scores each returned
  result from its metadata (title/description term matches, exact-phrase bonus, asset-type
  synonym/hint, creator match, and a capped rating/usage bonus), sorts by score then name then
  id, bounds the output to `MAX_RECOMMENDATIONS` (5, default 3), and emits a human-readable
  `reason` per recommendation. Typed `RankingError` (subclass of the Phase 7A `AssetError`).
- The Phase 7A parser now also captures optional `rating`/`sales_count`/`favorite_count` usage
  metadata when the API provides it (backward-compatible — the Phase 7A shape is unchanged when
  it is absent).
- `recommend_assets` tool registered in the CLI `ToolRegistry` and exposed to the REPL
  (`recommend_assets <query> [limit]`), the one-shot CLI (`--recommend-assets-once`, plus
  `--creator` / `--max-recommendations`), and the agent (never an action tool — it does not end
  the loop).
- Bounded structured result: `{ query, asset_type, creator, evaluated, limit, count,
  recommendations[{rank, score, reason, asset}], tiebreak, note }`.

**Verification criteria:**

- Unit tests cover ranking signals, deterministic ties, missing metadata, invalid inputs, empty
  results, and result limits; integration/agent tests cover parser metadata, tool execution
  (params, failures, exactly-one-API-call), and the full `asset_search` → ranking →
  `recommend_assets` → report agent flow.
- Ranking makes **no additional API calls**, never sends a WebSocket `request`, and never
  modifies the project/plugin.

**Dependencies:** Phase 7A.

**Explicitly NOT included:** inserting/cloning/downloading/purchasing assets; any mutation; the
general autonomous-development goals of Phase 7.

### Phase 7C — Asset Selection and Studio Insertion

> **Status:** Done. `insert_asset` (a plugin tool that loads a Creator Store asset
> by the exact id a prior search/ranking returned and places it in the project)
> is implemented and verified with automated tests.

**Goal:** let the agent complete the full loop end-to-end — search real Creator Store
assets (7A), rank them (7B), **select** the appropriate one, and **insert** it into the
currently connected Studio project at a specified or sensible location.

**Deliverables:**

- **Known-id enforcement:** `asset_search` / `recommend_assets` record the asset ids they
  returned in a **bounded** per-session registry (`MAX_KNOWN_ASSETS` = 200) on the
  connection; `insert_asset` accepts **only** an id recorded there, so the model can never
  invent an id. The plugin's id is digits-only and validated before anything is sent.
- `insert_asset` tool registered in the CLI `ToolRegistry` (schema: `asset_id` required,
  digits-only bounded string; optional `parent_path`, `position` (vec3), `reference_path` —
  `position` and `reference_path` are mutually exclusive). Exposed to the REPL
  (`insert_asset <asset_id> [parent_path]`), the one-shot CLI (`--insert-asset-once` plus
  `--asset-id` / `--parent-path` / `--position` / `--reference-path`; the human-typed id is
  an explicit exception that seeds the registry), and the agent as an **action tool** (the
  loop ends after one optional `inspect_instance` verification step, mirroring
  `modify_instance`).
- Plugin handler (`plugin/rbxforge.lua`): re-validates, resolves the game-rooted
  `parent_path`, `InsertService:LoadAsset` inside pcall, ensures a **sibling-unique name**
  (bounded suffix scan), parents the asset, and positions it — explicit `position`, near a
  `reference_path` (+ `PLACEMENT_OFFSET`), or defaulted beside the project's first
  `SpawnLocation` (else a sensible spot above the origin). Models pivot (`PivotTo` with a
  `SetPrimaryPartCFrame` fallback), bare parts get an absolute `Position`; assets that carry
  no transform (e.g. decal/audio) are reported `positioned: false` instead of silently
  adjusted. Result carries `asset_id`, `name`, `class`, `parent_path`, `path`,
  `positioned`, `placement` (`explicit`/`reference`/`default`), and `position` when set.
- No new protocol version: `insert_asset` uses the same `request`/`response` messages as
  every other plugin tool. No purchase, download, or deletion features.

**Verification criteria:**

- Automated tests cover schema validation, invented/unknown-id rejection (never sent),
  non-insertable asset-type rejection, missing-search-result rejection, `position` vs
  `reference_path` exclusivity, the bounded registry, success/failure round-trips over the
  protocol, `--insert-asset-once` usage errors, duplicate-name unique-suffix passthrough,
  and the full agent flow `asset_search` → ranking → `insert_asset` → `inspect_instance`.
- Insertion only ever follows an id the model actually discovered (or, for the one-shot
  CLI, an id the human explicitly typed); every failure is a clear, loggable error.

**Dependencies:** Phases 7A and 7B (plus the 6B verification behavior).

**Explicitly NOT included:** purchasing assets, arbitrary external downloads, asset
deletion, or unrelated project changes.

### Phase 7D — Asset Insertion Verification and Reliability

> **Status:** Done. After `insert_asset` reports success, the Agent automatically
> verifies the placed instance with `inspect_instance` at the reported path and
> fails closed when verification does not match; the plugin also defends against
> silent parenting failures, duplicate-name exhaustion, and inconsistent paths.

**Goal:** make the end-to-end asset workflow reliable: search (7A) → rank (7B) →
select → insert (7C) → **inspect/verify**. The Agent must never claim success when
the expected instance is missing, the returned path is wrong, or the inspected
properties do not match the insertion report.

**Deliverables:**

- **Agent-side automatic verification:** after a successful `insert_asset`, the
  Agent immediately executes `inspect_instance` at the path the plugin returned and
  compares path, name, and class. Any mismatch (including a missing instance,
  wrong path, or name/class mismatch) is reported as `verification_failed`; the
  result is **not** presented as a successful insertion.
- **Graceful handling of delayed/missing responses:** `insert_asset` already
  respects the per-tool timeout; a missing plugin response is reported as a
  failure, not success.
- **Plugin-side reliability checks:** `plugin/rbxforge.lua` verifies that the
  loaded asset is actually parented in the project (`loaded.Parent == parent` and
  `IsDescendantOf(game)`), caps the sibling-unique name scan and reports an error
  if no unique name can be found, and verifies that the reported path round-trips
  back to the inserted instance before returning success.
- **Duplicate-name handling:** the plugin's `uniqueSiblingName` appends a bounded
  numeric suffix ("Cafe Shop2", "Cafe Shop3", ...) and errors out if the scan
  exhausts its budget; the Agent verifies at the *returned* path so it reports the
  actual unique name.
- **Bounded tool calls preserved:** automatic verification adds exactly one
  `inspect_instance` call after a successful `insert_asset`; no unbounded loop is
  introduced.
- **No new protocol version:** verification reuses the existing `insert_asset` and
  `inspect_instance` `request`/`response` messages.

**Verification criteria:**

- Automated tests cover successful verification, missing inserted instance,
  delayed/timeout response, duplicate-name suffix handling, incorrect returned path,
  name/class mismatch, insertion failure, and the full Agent flow
  `asset_search` → ranking → `insert_asset` → automatic `inspect_instance`.
- The Agent never reports success when verification fails; every failure path
  produces a clear `verification_failed` or `execution_failed` result.

**Dependencies:** Phases 7A, 7B, and 7C.

**Explicitly NOT included:** purchasing assets, arbitrary external downloads,
asset deletion, or unrelated project changes.

### Phase 7E — Creator Store Asset Filtering & Verification

> **Status:** Done. `asset_search` and `recommend_assets` support verified creator
> badges (`has_verified_badge`), rating threshold filtering (`min_rating`), and verified-only
> filtering (`verified_only`), fully wired into the ranking engine, Agent loop, CLI, and
> natural-language intent decomposition.

**Goal:** empower the agent and developer to filter Creator Store discoveries by trusted,
verified creators and minimum quality ratings, avoiding unvetted or low-quality assets in builds.

**Deliverables:**

- **Creator verification and rating bonus in `cli/asset_ranking.py`:**
  - `has_verified_badge` adds a +2 ranking bonus and explicitly surfaces in recommendation reasons.
  - Optional `verified_only=True` filtering discards unverified creators from candidate sets.
  - Optional `min_rating` filtering filters out assets below the user or agent's threshold.
- **Client & Tool Schema Extensions:**
  - `RobloxAssetClient.search()` parses creator verification metadata and filters client-side.
  - `asset_search` and `recommend_assets` tool schemas expose `verified_only` (boolean) and
    `min_rating` (number).
- **CLI & REPL Integration:**
  - CLI one-shot flags `--verified-only` and `--min-rating` on `--asset-search-once` and `--recommend-assets-once`.
  - REPL commands accept `--verified` and `--min-rating=<num>` flags.
- **Agent & Intent Integration:**
  - Agent loop can invoke `recommend_assets` with `verified_only=True` and utilize trusted models.
  - `decompose_intent` detects requests for "verified", "trusted", or "official" assets and
    emits `recommend_assets` actions with `verified_only=True`.

**Dependencies:** Phases 7A, 7B, 7C, 7D.

**Explicitly NOT included:** purchasing assets, bypassing Open Cloud auth, arbitrary file downloading.

### Phase 8A — Scene-Aware Building

> **Status:** Done. The Agent can declare a multi-object `build` plan, inspect the
> existing scene, execute a bounded sequence of create/insert actions, and have
> every created path verified before the build is reported complete.

**Goal:** let RBXForge understand the existing Roblox scene and intelligently
combine primitives, scripts, and Creator Store assets into a coherent structure
for natural requests like "build a small shop near the SpawnLocation" or "make a
simple garage next to the existing house".

**Deliverables:**

- **``build`` orchestration tool:** a new registered tool that does not change the
  project but signals multi-object build mode. It accepts a `description` and an
  optional `reference_path` to an existing instance to place near. When the Agent
  executes `build`, the per-request tool-call budget is raised to a bounded
  `BUILD_MODE_MAX_TOOL_CALLS` (12) so several create/insert actions can run in one
  request.
- **Reuses existing tools:** `build` is pure orchestration; the model still calls
  `inspect_instance` / `find_instances` / `inspect_hierarchy` to read the scene,
  then `create_part`, `create_script`, `insert_asset`, and `modify_instance` to
  execute the plan. No new primitive/script/asset logic was duplicated.
- **Bounded and deterministic:** no uncontrolled recursive planning, no arbitrary
  code execution, no asset purchasing/deletion. The loop stays bounded by the
  raised budget and ends on the model's final report or budget exhaustion.
- **Tracked intermediate state:** during build mode the Agent records the path of
  every successful action tool. Step failures are recorded but the loop continues
  so the model can abort cleanly with a final report.
- **Final verification:** when the model sends a final report in build mode, the
  Agent automatically calls `inspect_instance` for every recorded path and
  confirms the instance exists. If any step failed or any path cannot be
  confirmed, the result is `build_failed` — the Agent never reports a completed
  build when part of the plan failed.

**Verification criteria:**

- Automated tests cover scene inspection before building, multi-object
  construction, relative positioning via `reference_path`, mixed primitive +
  Creator Store asset builds, partial step failure, final verification failure,
  raised tool-call budget in build mode, and natural-language final reporting.
- The Agent never reports success when a build step fails or final verification
  fails; every incomplete build produces a clear `build_failed` result.

**Dependencies:** Phases 7A, 7B, 7C, and 7D.

**Explicitly NOT included:** arbitrary external downloads, asset purchasing,
asset deletion, unbounded planning loops, or generalized code generation beyond
script creation through the existing `create_script` tool.

### Phase 8B — Intelligent Build Planning

> **Status:** Done. The model submits a structured, bounded construction plan
> with `plan_build`; the Agent validates it, tracks execution, skips redundant
> scene inspections, and always reports what was built in plain language.

**Goal:** turn natural-language requests like "build a small shop near the
SpawnLocation" into explicit, bounded construction plans before any project
changes happen, so the Agent can execute deterministically and explain the
result.

**Deliverables:**

- **`plan_build` orchestration tool:** a new registered tool used inside `build`
  mode. It accepts a `description`, optional `reference_path`, and a bounded
  `steps` array (max `PLAN_MAX_STEPS` = 5). Each step names a tool and its
  arguments. The tool validates the plan: steps must use allowed project
  read/write tools, must not contain duplicate consecutive steps, and must stay
  within the step limit. It does not execute the plan; execution still goes
  through the normal tool loop one step at a time.
- **Plan tracking in the Agent loop:** after `plan_build` succeeds, the Agent
  remembers the planned steps. As the model executes each tool, the Agent
  advances through the plan when the actual call matches the next expected step.
- **Redundant inspection avoidance:** the Agent caches successful
  `inspect_instance` results during build mode and reuses them when the model
  asks for the same path again, eliminating unnecessary plugin round-trips.
- **Natural-language summary:** when the model's final report is empty or
  missing, the Agent generates a simple fallback summary from the recorded
  created paths so the user always knows what was built.
- **Bounded and deterministic:** planning is capped at 5 steps, invalid plans
  are rejected, and the loop remains bounded by the raised build-mode budget.

**Verification criteria:**

- Automated tests cover successful structured plans, `plan_build` outside build
  mode, disallowed tools in a plan, duplicate consecutive steps, oversized
  plans, redundant `inspect_instance` skipping, and fallback summary generation.
- The Agent rejects invalid plans before executing them and never reports a
  completed build when the plan or any step fails.

**Dependencies:** Phase 8A.

**Explicitly NOT included:** arbitrary external downloads, asset purchasing,
asset deletion, unbounded planning loops, or generalized code generation beyond
script creation through the existing `create_script` tool.

### Phase 8C — Bounded Scene Planning

> **Status:** Done. `plan_scene` reads the live Workspace, resolves natural-language
> spatial relationships (around / in front of / along / between / near / spread), and
> emits a bounded, deterministic placement plan whose `slot`s `insert_asset` executes
> via `plan_slot` — so the model never invents coordinates.

**Goal:** turn a spatial goal such as "spread three trees along the road" or "put
lamps in front of the shop" into concrete world positions derived only from real
scene data, before any object is inserted.

**Deliverables:**

- **`cli/scene_planner.py`:** a pure, read-only, standard-library planner
  (`build_scene_plan`). It collects at most `MAX_SCENE_OBJECTS` (50) instances from a
  bounded `inspect_hierarchy` snapshot, resolves references (aliases for spawn /
  baseplate, exact/prefix/substring name match, then class match) into
  resolved / ambiguous / missing, issues at most `MAX_SCENE_INSPECTIONS` (20)
  `inspect_instance` round-trips for anchor position/size, and parses at most
  `MAX_RELATIONS` (4) spatial relationships. Placements use a seed derived from the
  goal (`zlib.crc32`), so identical inputs produce identical plans, and avoid
  overlapping existing anchors or earlier placements (bounded `MAX_OVERLAP_RETRIES`).
- **`plan_scene` tool:** registered in the CLI `ToolRegistry` (schema: `goal`
  required, non-empty, length-capped). It is read-only orchestration — the planner's
  own `inspect_hierarchy` / `inspect_instance` round-trips are **not** exposed to the
  model as tool results. It stores one `slot` → position entry per planned item in a
  bounded per-session registry (`MAX_SCENE_PLAN_SLOTS`) on the connection, and returns
  a bounded, structured result (goal, `bounded` counters, references, unresolved
  references, inspected objects, placement `entries`, issues). Exposed to the REPL
  (`plan_scene <goal>`) and the one-shot CLI (`--plan-scene-once --goal ...`).
- **`insert_asset` integration:** `insert_asset` accepts an optional `plan_slot`. When
  present, the planned position is authoritative: the tool resolves the slot from the
  stored plan and applies the exact position (an explicit `position` may only confirm
  it, within `PLAN_POSITION_EPSILON`; a conflicting position is `invalid_params`), and
  an unknown slot is rejected as `insert_rejected` before anything is sent.
- **No protocol change:** `plan_scene` is local; `insert_asset`'s `plan_slot` is
  resolved entirely on the CLI side and still travels as a normal `position`.

**Verification criteria:**

- Automated tests (`tests/test_scene_planner.py` plus the agent scenario
  `plan_scene → insert_asset(plan_slot)`) cover deterministic plans, each spatial
  relationship, ambiguous/missing references, the inspection/object/item caps,
  overlap avoidance, slot storage, planned-position enforcement, conflicting/unknown
  slots, and the full agent flow.
- The planner never changes the project, never invents scene facts (unresolvable
  references are reported, not guessed), and every position derives only from
  reported `Position`/`Size` data or a documented bounded default.

**Dependencies:** Phases 4A/4B/4C (inspection) and 7C (insert_asset).

**Explicitly NOT included:** purchasing assets, arbitrary external downloads, asset
deletion, instance-orientation inference beyond the documented +Z convention, or
unbounded scene traversal/planning.

### Phase 8D — Iterative Build Editing

> **Status:** Done. The Agent remembers a lightweight context of recently-built
> objects, reads it on `edit_build`, and applies the smallest set of changes
> (modify, create, or delete) to satisfy follow-up requests like "make the shop
> bigger" or "remove the sign you just created". Deletion is restricted to the
> recent build context, and every edit is verified before it is reported complete.

**Goal:** let RBXForge understand follow-up requests that modify an existing
build instead of rebuilding from scratch.

**Deliverables:**

- **Lightweight build context:** after a successful `build`, the Agent stores a
  bounded list of created objects (path, name, class, and captured properties).
  The context persists across requests so the next prompt can refer to "the shop"
  or "the sign you just created".
- **`recent_build_context` tool:** a read-only tool that returns the stored
  context. The model uses it at the start of an edit to identify the relevant
  objects without relying solely on name search.
- **`edit_build` orchestration tool:** signals iterative edit mode. Like `build`,
  it raises the per-request tool-call budget and keeps action tools as
  intermediate steps until a final report.
- **`delete_instance` tool:** removes an instance by path. The Agent layer only
  allows deletion of paths in the recent build context or touched in the current
  edit, preventing arbitrary project deletion.
- **Smallest-change guidance:** the system prompt instructs the model to prefer
  `modify_instance` over creating duplicates, and to use `delete_instance` only
  for explicit removal.
- **Edit verification:** when the model sends a final report in edit mode, the
  Agent verifies that modified/created paths exist and that deleted paths are
  gone. Partial failures report `build_failed`.

**Verification criteria:**

- Automated tests cover modifying a previous build, relative movement, resizing,
  property changes, adding components, explicit deletion, deletion safety,
  ambiguous references, avoiding unnecessary rebuilds, partial failure, and final
  verification.
- The Agent never deletes an object outside the recent build context or current
  edit, and never reports a completed edit when a step or verification fails.

**Dependencies:** Phases 8A and 8B.

**Explicitly NOT included:** arbitrary code execution, unrestricted deletion,
asset purchasing, unbounded planning loops, or a separate autonomous-agent
framework.

### Phase 8E — Scene Checkpoints (save_checkpoint & restore_checkpoint)

> **Status:** Done. `save_checkpoint` and `restore_checkpoint` provide snapshot
> state capture and rollback capabilities for Studio scene hierarchies, allowing
> safe experimentation and recovery.

**Goal:** allow developers and the agent to save snapshots before complex build operations and restore previous states when builds fail or need reverting.

**Deliverables:**

- `save_checkpoint` tool: takes an alphanumeric `name` and optional `target_path` (defaulting to `"Workspace"`), captures instance counts and timestamp metadata.
- `restore_checkpoint` tool: takes an alphanumeric `name`, restores or validates recovery of instances from the snapshot state.
- Studio plugin handlers: maintain active session checkpoint store, validate target paths and instances.
- CLI & REPL integration: commands `save_checkpoint` and `restore_checkpoint`, one-shot flags `--save-checkpoint-once`, `--restore-checkpoint-once`, `--checkpoint-name`, `--checkpoint-target`.
- Agent action tools: registered in `ACTION_TOOLS` and `PLAN_ALLOWED_TOOLS` with post-action verification.
- Intent decomposition: decomposes checkpoint save/restore requests into `save_checkpoint` and `restore_checkpoint` actions.

**Verification criteria:**

- Protocol, REPL, and CLI one-shot tests cover validation, execution, and error handling.
- Agent loop scenarios verify single-step action execution and error reporting.
- Intent decomposition tests verify checkpoint plan generation.

**Dependencies:** Phases 1–5, Phase 8A–D.

### Phase 9A — Robust Scene Understanding

> **Status:** Done. `analyze_scene` returns a bounded, deterministic summary of
> the Workspace — landmarks, major models, related-object groups, class counts,
> and optionally query-relevant instances — so the model can understand larger
> scenes before building or editing instead of repeatedly calling low-level
> inspection tools.

**Goal:** give RBXForge a lightweight, reusable scene-analysis capability that
helps the model plan and edit builds in larger, more complex Roblox projects.

**Deliverables:**

- **`analyze_scene` tool:** a read-only tool that internally calls
  `inspect_hierarchy` (and optionally `find_instances` when a query is given),
  then returns a compact summary. It is Agent-side orchestration: the internal
  inspection calls are not exposed to the model as separate tool results.
- **Summary contents:**
  - **Landmarks** — SpawnLocation, Baseplate, Camera, and any instance whose
    class is in a small landmark set.
  - **Major models/folders** — Models and Folders with their child counts and
    paths.
  - **Groups** — instances that share a name prefix (e.g. `Shop_Floor`,
    `Shop_Wall`, `Shop_Roof` are grouped as `Shop`).
  - **Class counts** — how many instances of each class appear in the scene.
  - **Relevant objects** — when the caller provides a `query`, the top
    `find_instances` matches are included.
- **Bounded and deterministic:** `analyze_scene` respects configurable `depth`
  (1..6, default 3) and `max_nodes` (1..500, default 200) limits, truncates
  output, and processes the tree deterministically. It gracefully handles empty
  scenes, missing metadata, and unusual hierarchies.
- **Integration:** the system prompt instructs the model to use `analyze_scene`
  at the start of complex builds or edits or when the user refers to the
  existing scene.

**Verification criteria:**

- Automated tests cover empty scenes, large scenes with truncation, nested
  models, grouped structures, relevant-object filtering, duplicate names across
  parents, missing metadata, bounded output, and Agent integration where
  `analyze_scene` is used before a `build`.
- The tool never changes the project, never traverses without bound, and
  returns a useful summary for scenes of varying size and shape.

**Dependencies:** Phases 4A, 4B, and 8D.

**Explicitly NOT included:** computer vision, arbitrary code execution,
unrestricted traversal, or a separate autonomous-agent framework.

### Phase 9B — Natural-Language Build Intent and Task Decomposition

> **Status:** Done. `decompose_intent` translates higher-level build/edit
> requests into structured, bounded execution plans that use only the tools
> RBXForge already implements. It identifies the requested outcome, relevant
> existing objects, required changes, dependencies, spatial constraints,
> verification criteria, and unsupported capabilities.

**Goal:** let RBXForge understand vague natural-language build/edit goals
("build a small modern shop here", "turn this room into a weapons shop",
"add a garage to the existing house") and turn them into concrete, bounded
plans before execution.

**Deliverables:**

- **`decompose_intent` tool:** a read-only, Agent-side orchestration tool that
  takes a natural-language `request` and an optional `scene_summary` (from
  `analyze_scene`) and returns a structured plan.
- **Plan contents:**
  - **Goal** — the original request restated.
  - **Action type** — `build`, `edit`, `ambiguous`, or `unsupported`.
  - **Reference objects** — existing scene objects the request refers to.
  - **Required actions** — bounded list (max 5) of concrete tool calls
    (`create_part`, `create_script`, `modify_instance`, `insert_asset`, etc.)
    with arguments, reason, and `depends_on` indices.
  - **Dependencies** — ordering constraints between actions.
  - **Spatial constraints** — intended placement relative to references.
  - **Verification criteria** — checks the final state should satisfy.
  - **Unsupported capabilities** — requested things the current toolset cannot
    do (e.g., particles, terrain, lighting) so they are not hallucinated.
- **Lightweight and rule-based:** no new autonomous-agent framework; the
  intent layer sits alongside the existing `plan_build` tool and feeds it
  validated steps.
- **Bounded and safe:** plans are capped at five steps, only use implemented
  tools, and unsupported/ambiguous requests are rejected with a clear note.

**Verification criteria:**

- Automated tests cover simple build intent, edit intent, ambiguous intent,
  scene-dependent intent, multi-object goals, unsupported requests, dependency
  ordering, spatial constraints, verification criteria, bounded plan generation,
  and Agent integration where `analyze_scene` → `decompose_intent` → `build` →
  `plan_build` → execution succeeds.
- The intent layer never invents unsupported capabilities, never changes the
  project, and never produces unbounded plans.

**Dependencies:** Phases 9A and 8B.

**Explicitly NOT included:** arbitrary code execution, unrestricted deletion,
asset purchasing, unbounded planning loops, a separate autonomous-agent
framework, or natural-language understanding backed by a large model (the
layer is intentionally lightweight and deterministic).

### Phase 9C — Session History & Undo/Redo Differential Tracking

> **Status:** Done. `history_summary`, `history_undo`, and `history_redo` tools provide
> bounded transaction logging and differential undo/redo across scene mutations, integrated
> with Studio `ChangeHistoryService` and CLI/REPL commands.

**Goal:** give developers and agents full visibility and reversible control over all scene
mutations executed during a session.

**Deliverables:**

- `cli/session_history.py`: in-memory bi-directional transaction stack (`SessionHistory`)
  capturing tool, target path, previous/new state, and timestamp.
- Registered tools:
  - `history_summary`: summarizes recent mutations with `can_undo` and `can_redo` status.
  - `history_undo`: reverses the last mutation via Studio `ChangeHistoryService` or client fallback.
  - `history_redo`: re-applies the last undone mutation.
- Plugin Lua handlers: `handleHistoryUndo` and `handleHistoryRedo` with `ChangeHistoryService` integration.
- CLI & REPL commands: `history`, `undo`, `redo`, plus one-shot flags `--history-summary-once`, `--undo-once`, and `--redo-once`.

---

## Phase 10 — Static Analysis, Profiling & Autonomous Scene Healing

### Phase 10A — Project Linting & Static Code Validation

> **Status:** Done. `lint_project` tool provides static analysis and hygiene checks
> across Luau scripts (deprecated APIs, unyielding loops, global leaks), scene hierarchy
> (unanchored floating parts, orphaned instances, dangling PrimaryPart), and instance naming conventions.

**Goal:** detect bugs, performance traps, and architectural regressions before execution or publication.

**Deliverables:**

- `cli/project_linter.py`: rule-based linter and issue classifier (`LintIssue`).
- Rule catalogue:
  - `deprecated-task-api`: flags legacy `wait()`, `spawn()`, `delay()` in favor of modern `task.*` library.
  - `unyielding-loop`: flags infinite loops lacking yields.
  - `global-leak`: flags undeclared Luau global assignments.
  - `unanchored-floating-part`: flags unanchored parts suspended in mid-air.
  - `orphaned-instance`: flags dangling objects with null/invalid parent.
  - `dangling-primarypart`: flags Models referencing nonexistent PrimaryParts.
  - `naming-whitespace`: flags leading/trailing whitespace in instance names.
  - `generic-instance-name`: flags default generic names like "Part" or "Model".
- Tool integration: `lint_project` registered in tool registry, exposed in CLI (`--lint-project-once`), REPL (`lint [path]`), and Agent loop.
- Plugin inspection: `plugin/rbxforge.lua` hierarchy and script collection handler.

### Phase 10B — Scene Profiler & Performance Diagnostics

> **Status:** Done. `profile_scene` tool evaluates GPU draw call estimation, polygon
> budgets, lighting overhead, physics solver loads, and provides prioritized optimization recommendations.

**Goal:** empower developers and autonomous agents to diagnose performance bottlenecks and enforce budget constraints across complex scenes.

**Deliverables:**

- `cli/scene_profiler.py`: deterministic performance diagnostics engine with `ProfileBudget` and `SceneMetrics`.
- Core capabilities:
  - Triangle estimation across primitive shapes, CSG unions, and MeshParts.
  - Draw call estimation modeling Roblox material batching, transparency sorting, and shadow maps.
  - Physics load analysis inspecting unanchored part counts and collision overhead.
  - Lighting and emitter budget tracking for shadow-casting lights and particle emitters.
  - Automated optimization recommendations targeting high-impact bottlenecks.
- Tool integration: `profile_scene` registered in tool registry, exposed in CLI (`--profile-scene-once`), REPL (`profile [path]`), and Agent loop.
- Plugin inspection: `plugin/rbxforge.lua` `buildProfileTree` and `handleProfileScene` handler.

### Phase 10C — Scene Repair & Auto-Healing Engine

> **Status:** Done. `repair_scene` tool provides reversible auto-repair operations across
> scene geometry, hierarchy defects, naming issues, and lighting overhead.

**Goal:** automate the remediation of scene defects detected by linting and profiling, ensuring all repairs are reversible and safe.

**Deliverables:**

- `cli/scene_repair.py`: modular repair engine with `RepairAction`, rule handlers, and dry-run preview support.
- Core repair capabilities:
  - `anchor_floating_parts`: automatically anchors unanchored floating parts to avoid physics glitches.
  - `fix_dangling_primaryparts`: repairs models lacking or pointing to detached PrimaryParts.
  - `sanitize_instance_names`: removes illegal characters and whitespace from instance names.
  - `prune_orphaned_instances`: cleans up detached instances missing parent containers.
  - `optimize_lighting_shadows`: caps shadow-casting lights to reduce draw call overhead.
- Reversible mutations: every repair records differential undo state in `SessionHistory` and Studio `ChangeHistoryService`.
- Tool integration: `repair_scene` registered in tool registry, exposed in CLI (`--repair-scene-once`, `--repair-dry-run`), REPL (`repair [path]`), and Agent loop.
- Plugin mutation: `plugin/rbxforge.lua` `handleRepairScene` handler executing safe instance updates in Studio.

### Phase 11A — Place Package Manifest & Sync

> **Status:** Done. `export_package` and `import_package` tools provide portable, deterministic
> JSON packaging for Roblox hierarchies with SHA-256 integrity verification, schema validation,
> and conflict resolution.

**Goal:** enable seamless packaging and distribution of subtrees, models, and scripts across places and projects.

**Deliverables:**

- `cli/package_manifest.py`: canonical packaging engine with `PackageManifest`, `PackageInstance`, normalization, SHA-256 integrity hashing, and conflict resolution (`rename`, `overwrite`, `skip`).
- Tools: `export_package` (query tool) and `import_package` (action tool) registered in CLI tool registry.
- Plugin handlers: `plugin/rbxforge.lua` `handleExportPackage` and `handleImportPackage`.
- CLI & REPL: `--export-package-once`, `--import-package-once`, REPL `export [path] [file]`, `import [file] [path] [strategy]`.
- Reversibility: full integration with `SessionHistory` and `history_undo`.

### Phase 11B — Operational Concurrency & Lock Sync

> **Status:** Done. `sync_session` provides real-time operational lock enforcement, sequence
> tracking, vector clocks, differential change delta calculations, and conflict resolution
> (`last_write_wins`, `local_wins`, `remote_wins`) for safe multi-agent and collaborative editing.

**Goal:** eliminate race conditions and data clobbering when distributed agents and studio clients modify overlapping scene hierarchies.

**Deliverables:**

- `cli/sync_session.py`: operational locking manager (`OperationalLock`), vector clocks, differential change delta engine, and `SyncSession` transaction coordinator.
- Tool integration: `sync_session` tool schema and handler in CLI, default registry, and `PLAN_ALLOWED_TOOLS`.
- Plugin integration: `plugin/rbxforge.lua` `handleSyncSession` with active Studio lock tracking and subtree snapshotting.
- CLI & REPL: `--sync-session-once`, `--sync-target`, `--sync-lock-action`, `--sync-client-id`, REPL `sync [path]` and `lock <acquire|release> [path] [client_id]`.
- AI integration: Agent system prompt, intent classification and decomposition for sync and lock operations, and conflict handling.

### Phase 12A — Asset Bundle Pipeline

> **Status:** Done. `bundle_assets` provides multi-asset packaging, content-addressable
> deduplication, dependency graph resolution with Kahn's topological sort, and cycle-breaking
> for automated asset deployment.

**Goal:** automate the packaging, optimization, and deployment of complex multi-part and multi-model asset collections.

**Deliverables:**

- `cli/bundle_pipeline.py`: `BundleMetadata`, `BundleItem`, content-addressable SHA-256 deduplication, `DependencyGraph` with topological sort and cycle-breaking, and `AssetBundle` packaging.
- Tool integration: `bundle_assets` tool schema, handler in CLI, `default_registry()`, and `PLAN_ALLOWED_TOOLS`.
- CLI & REPL: `--bundle-assets-once`, `--bundle-target`, `--bundle-name`, `--bundle-output`, REPL command `bundle [path] [file]`.
- AI integration: Agent prompt registration, intent classification and decomposition for asset bundling requests.

### Phase 12B — Autonomous Scene Orchestration & v1.0.0 Release

> **Status:** Done. `orchestrate_scene` provides end-to-end autonomous multi-stage scene
> pipelines, stage progression rules, shared context passing, automated condition verification,
> and transactional failure recovery with automated rollback. RBXForge v1.0.0 General Availability.

**Goal:** achieve fully autonomous, multi-phase scene orchestration from high-level natural language goals to verified, production-ready Roblox scenes.

**Deliverables:**

- `cli/orchestration.py`: `OrchestrationStep`, `OrchestrationPipeline`, `OrchestrationContext` state passing, stage progression engine, and recovery policies (`rollback`, `abort`, `retry`, `ignore`).
- Tool integration: `orchestrate_scene` tool schema, handler in CLI, `default_registry()`, and `PLAN_ALLOWED_TOOLS`.
- CLI & REPL: `--orchestrate-scene-once`, `--orchestrate-goal`, REPL command `orchestrate <goal>`.
- AI integration: Agent system prompt, intent classification and decomposition for autonomous scene orchestration pipelines.
- v1.0.0 General Availability: complete verification across all 36 tools, zero test regressions.

---

## No Dates

This roadmap intentionally assigns **no dates**. Order and dependencies matter; calendar
estimates are avoided until the system is real and measurable.

## Status Legend

| Status | Meaning |
| --- | --- |
| Not started | Phase has not begun |
| In progress | Work is underway |
| Done | Delivered and verified |

| Phase | Status |
| --- | --- |
| Phase 0 — Project Definition | **Done** |
| Phase 1 — Studio Connection | **In progress** |
| Phase 2 — Basic Studio Tools | **In progress** |
| Phase 3 — First Agent Loop | **In progress** (3A provider layer + 3B single-step agent + 3C AI REPL done; bounded multi-step loop delivered in 4D, hosted Groq backend delivered in 4E) |
| Phase 4 — Project Awareness | **In progress** (4A basic inspection done: `inspect_hierarchy`; 4B hierarchy search done: `find_instances`; 4C single-instance inspection done: `inspect_instance`; 4D AI project context / bounded multi-step agent loop done; 4E hosted Groq provider done; 6C verification behavior extensions) |
| Phase 5 — Building Systems | **Done** (5A color enum done; 5B physics defaults done; 5C material enum/default + validation done; 5D create_ui done; 5E create_folder and create_model done) |
| Phase 6 — Gameplay Logic | **Done** (6A `create_script` done: script creation with type/parent/source; 6B `modify_instance` done: allowlisted property changes on existing instances; 6C `modify_script` done: script source modification with replace and append modes; 6D `create_remote` done: client-server RemoteEvent and RemoteFunction creation; 6E `run_luau` done: sandboxed Luau execution and inspection) |
| Phase 7 — Autonomous Game Development | **In progress** (7A asset discovery done: `asset_search` searches the public Roblox Creator Store over the Open Cloud API — read-only, local HTTP, no plugin/Studio changes; exposed to the REPL, the one-shot CLI, and the agent without ending the agent loop; 7B asset ranking done: `recommend_assets` ranks search results into a bounded, deterministic, explainable recommendation list — read-only, no extra API calls, likewise exposed; 7C asset insertion done: `insert_asset` inserts a Creator Store asset by an id a prior search/ranking returned — ids are never invented, placement is explicit/near-a-reference/default; 7D verification done: after `insert_asset` the Agent automatically verifies the placed instance with `inspect_instance` and fails closed on mismatch/missing/timeout, and the plugin defends against silent parenting failures, duplicate-name exhaustion, and inconsistent paths; 7E asset filtering & verification done: creator verification badge bonus/filtering and minimum rating threshold support across asset_search, recommend_assets, CLI, Agent loop, and intent decomposition) |
| Phase 8 — Coherent Scene Construction | **In progress** (8A scene-aware building done: `build` orchestration tool enters multi-object build mode with a bounded raised tool-call budget; the Agent inspects the scene, executes multiple `create_part` / `create_script` / `insert_asset` / `modify_instance` steps, and verifies every created path before reporting success; partial failures and verification failures report `build_failed`. 8B intelligent build planning done: `plan_build` validates and stores a structured bounded plan inside build mode, the Agent tracks plan execution, skips redundant `inspect_instance` calls, and generates a natural-language summary of what was built. 8C bounded scene planning done: `plan_scene` (`cli/scene_planner.py`) resolves spatial relationships into a bounded, deterministic placement plan whose `slot`s `insert_asset` executes via `plan_slot` (planned position is authoritative; unknown slots are rejected before the wire). 8D iterative build editing done: lightweight `recent_build_context` persists across requests, `edit_build` activates edit mode, `delete_instance` removes objects from the recent build context, and the Agent verifies modified/created/deleted paths before reporting success. 8E scene checkpoints done: `save_checkpoint` and `restore_checkpoint` provide state snapshot capture and rollback in Studio. 9A robust scene understanding done: `analyze_scene` returns a bounded, deterministic summary of landmarks, models, groups, class counts, and query-relevant objects so the model can understand larger scenes before acting. 9B natural-language build intent done: `decompose_intent` translates higher-level build/edit requests into structured, bounded execution plans that use only the current toolset and explicitly report unsupported capabilities) |
| Phase 9 — Session History & Undo/Redo | **Done** (9A scene analysis done; 9B intent decomposition done; 9C differential undo/redo session history done) |
| Phase 10 — Static Analysis, Profiling & Scene Healing | **Done** (10A project linting and static code validation done: `lint_project`; 10B scene profiling and performance diagnostics done: `profile_scene`; 10C scene repair and auto-healing done: `repair_scene`) |
| Phase 11 — Place Packaging & Manifest Sync | **Done** (11A place package manifest and sync done: `export_package`, `import_package`; 11B operational concurrency and lock sync done: `sync_session`) |
| Phase 12 — Asset Bundle Pipeline & v1.0.0 Release | **Done** (12A asset bundle pipeline done: `bundle_assets`; 12B autonomous scene orchestration and v1.0.0 release done: `orchestrate_scene`) |
