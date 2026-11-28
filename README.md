# RBXForge

> **Version:** 1.0.0 (General Availability)  
> **Status:** Production-Ready  
> **Architecture:** Zero external dependencies (Python 3.8+ standard library only)  
> **Protocol:** Bidirectional local WebSocket transport (`ws://127.0.0.1:7676`)

AI-powered development environment and autonomous agent for building and modifying Roblox games directly inside live Roblox Studio projects.

---

## What It Is

Run `rbxforge` to start the interactive AI session and local WebSocket bridge:

```
$ rbxforge
RBXForge > create a small medieval shop
RBXForge > make it medieval
RBXForge > add five swords
RBXForge > orchestrate Build a sci-fi outpost with defense turrets and landing pads
```

RBXForge understands your live Roblox project and modifies the currently open Roblox Studio place in real time — creating, inspecting, scripting, profiling, and verifying changes through a safe, reversible tool ecosystem.

---

## Architecture

```
User Prompt / REPL / CLI
         ↓
  RBXForge AI Agent (Ollama / Groq / Mock)
         ↓
  Tool Registry (36 tools across 10 categories)
         ↓
  Local WebSocket Server (ws://127.0.0.1:7676)
         ↓
  RBXForge Studio Plugin (ChangeHistoryService & Live Engine)
         ↓
  Roblox Studio Workspace
```

- **Zero External Dependencies:** Built entirely using Python's standard library. No `pip install` required.
- **Provider-Agnostic:** Works with local models (Ollama, `llama3.2`, `mistral`) or cloud providers (Groq, `llama-3.3-70b-versatile`).
- **Deterministic & Reversible:** Full differential undo/redo history tracking (`undo`, `redo`, `save_checkpoint`, `restore_checkpoint`).
- **Quality & Safety Enforced:** Static code/scene linter (`lint_project`), GPU/draw call profiler (`profile_scene`), and automated scene healer (`repair_scene`).

---

## Complete Toolset (36 Tools)

| Category | Tools | Capabilities |
|---|---|---|
| **Inspection & Awareness** | `inspect_hierarchy`, `find_instances`, `inspect_instance`, `analyze_scene` | Bounded Workspace scanning, query filtering, and deterministic scene summarization |
| **Scene Construction** | `create_part`, `create_folder`, `create_model`, `create_ui`, `build`, `edit_build`, `delete_instance` | Geometry, container, and UI instantiation with scene-aware editing |
| **Planning & Intent** | `plan_build`, `plan_scene`, `decompose_intent` | Multi-step task decomposition and deterministic spatial layout calculation |
| **Scripting & Logic** | `create_script`, `modify_script`, `create_remote`, `run_luau`, `modify_instance` | Luau script authoring, remote networking, property updates, and sandboxed execution |
| **Creator Store Assets** | `asset_search`, `recommend_assets`, `insert_asset` | Bounded asset discovery, explainable ranking, and verified Studio placement |
| **Quality & Optimization** | `lint_project`, `profile_scene`, `repair_scene` | Static lint checks, draw call budgeting, and automated scene auto-healing |
| **History & State** | `history_summary`, `history_undo`, `history_redo`, `save_checkpoint`, `restore_checkpoint` | Differential transaction recording, undo/redo rollback, and named hierarchy snapshots |
| **Packaging & Distribution** | `export_package`, `import_package`, `bundle_assets` | Portable JSON package manifests, SHA-256 deduplication, and topological sorting |
| **Collaboration & Sync** | `sync_session` | Hierarchical operational locks, vector clocks, and multi-agent concurrency sync |
| **Autonomous Execution** | `orchestrate_scene` | Multi-stage lifecycle pipelines with context passing and failure recovery |

---

## Installation & Quick Start

### 1. Prerequisites
- Python 3.8+ (standard library only).
- Roblox Studio (with Plugin HTTP permissions enabled).

### 2. Install the Studio Plugin
Install the plugin into your Roblox Studio Plugins directory:

```bash
# macOS default location
./scripts/install-plugin.sh

# Or specify a custom Plugins directory:
./scripts/install-plugin.sh "/path/to/Roblox/Plugins"
```

Restart Roblox Studio, open any place, and in the **Plugins** ribbon tab click **RBXForge → Connect**.

### 3. Start RBXForge

```bash
./bin/rbxforge
```

By default, RBXForge listens on `ws://127.0.0.1:7676` and launches the interactive AI REPL.

---

## CLI & Non-Interactive Usage

RBXForge supports full non-interactive execution for automation and CI:

```bash
# Verify connection
python3 cli/rbxforge.py --ping-once

# Autonomous scene orchestration
python3 cli/rbxforge.py --orchestrate-scene-once --orchestrate-goal "Build a sci-fi outpost with defense turrets"

# Static project linting
python3 cli/rbxforge.py --lint-project-once --lint-path "Workspace"

# Performance profiling
python3 cli/rbxforge.py --profile-scene-once

# Export portable package manifest
python3 cli/rbxforge.py --export-package-once --export-target "Workspace/Shop" --export-output "shop.json"
```

---

## Documentation

- [docs/RELEASE_NOTES.md](docs/RELEASE_NOTES.md) — v1.0.0 GA release notes
- [docs/ROADMAP.md](docs/ROADMAP.md) — Phased development roadmap
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — System architecture and data flow
- [docs/TOOLS.md](docs/TOOLS.md) — Full specification of all 36 tools
- [docs/PROTOCOL.md](docs/PROTOCOL.md) — Local WebSocket protocol specification
- [docs/PROJECT.md](docs/PROJECT.md) — Core project definition & principles
- [docs/DECISIONS.md](docs/DECISIONS.md) — Architecture Decision Records (ADRs)
- [docs/AI.md](docs/AI.md) — AI provider layer (Ollama, Groq)
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) — Development rules and verification criteria
