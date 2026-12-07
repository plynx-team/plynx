# Change Log
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/)
and this project adheres to [Semantic Versioning](http://semver.org/).

## [Unreleased]

### Added
- **2-skill split (`plynx-create-workflow` & `plynx-run-workflow`) and Claude Code mirroring**: `plynx init` now installs and refreshes both bundled thin shims in `.agents/skills/` (leaving custom user skills untouched) and mirrors them to `.claude/skills/` when `.claude/` or `CLAUDE.md` is present.
- **Section-scoped `plynx agent-guide`**: Added `--section <workflow|pack|run>` and updated `AGENT_GUIDE.md` with direct CAS output rules, `[project].description` hygiene, non-interactive `resume` gate workflows, and `[DRIFT]` graduation guidance.
- **Progressive operation discovery (`plynx ops`)**: Added `--packs`, `--pack <name>`, and positional `[OP_IDS...]` (matching `<pack>/<module>:<Name>` or unique bare `<Name>`), plus 1-line docstring summaries in plain table output.
- **Non-interactive `plynx resume` flags**: Added `--set`, `--input`, `--approve-stage`, `--approve-patch`, and `--reject-patch` to supply deferred stage inputs and resolve stage approval or validator patch gates without interactive prompts.
- **Static `plynx validate` lint warnings**: Added non-blocking warnings for raw `str` path-like output ports on custom ops, missing/placeholder/multiline/overlong `[project].description` metadata in custom packs, and stage field hygiene (`> 6` stage inputs, `> 3` stage outputs, or multiline / `> 40`-char stage labels).
- **Offline-safe cached PyPI update notifier**: Added `.plynx/update_check.json` (24h TTL, detached 1.5s PyPI refresh, `NO_UPDATE_NOTIFIER` / `CI` opt-out) with strictly scoped notices on `plynx agent-guide` (`stdout`) and interactive TTY human commands (`stderr`).
- **Resizable Web UI panes & modal ergonomics**: Added drag-resizable docked `.PropertiesBar` (`340px` default, `@container` responsive parameter columns) and bottom `LogsPanel` drawer with `localStorage` persistence and double-click reset, 1-click **Maximize / Restore** and edge/corner resize handles on `ArtifactPreviewDialog` and the `RunInputsForm` launch modal, and `pointerdown`-guarded backdrop + `Escape` dismissal with dirty-form guards across modals.
- **1-click `★` stage port pinning & collapsed graph defaults**: Added `★` pin toggles and inline stage label editing in `NodeInspector` and **Exposed Stage Fields** in `StageInspectorPanel`. Pinning exposes the node’s literal as a stage preset. Relabeling and unpinning preserve the literal. Declarations follow nodes between stages and are removed when a node is deleted or an exposed input is wired. Added collapsed `+ N default(s)` toggles on Graph `WorkflowNode` cards and 2-tier **Optional defaults** grouping in `NodeInspector`.
- The `language_tools`, `media_studio`, `pedalboard_studio` and `podcast_studio` example packs each include a checked-in `uv.lock` for isolated demo runs.

### Changed
- CLI, API and browser runs use an explicit run value, the authored stage preset, or the operation default, in that order. The stage-fields API exposes presets and run history records when a preset supplies the value.
- The document review demo exposes document text and features a Markdown review brief. The maintenance handoff exposes the sample ticket export and features the repaired draft notice. The stage example labels Message first, and Foo or Woo features the selected answer.
- The interactive wizard collects category and role in one checkpoint and uses the approved summary as the onboarding report body.
- The podcast demo exposes script text and voice, uses one script file for narration and the transcript, and features the mixed WAV and Markdown show notes.
- The groove demo exposes chord progression, drum pattern, BPM and bars. Its sequencer takes BPM and bar count from the chord score. The Bach demo exposes source MIDI and tempo. Both feature the piano roll and mastered WAV. The art demo exposes palette, zoom and title and features the filtered Mandelbrot poster.
- `plynx runs --json` emits a run list with drift alerts, including in an empty workspace.
- Resume validates input overrides, records partial values and their sources, and checks ownership and the workflow snapshot before accepting an approval.
- **Compact `stage_context.json` & versioned registry cache**: `stage_context.json` now includes pack summaries (`packs`) and compact `registered_ops` schemas; `.plynx/registry_cache.json` records `plynx_version` (schema v7) so cached AST metadata refreshes automatically on upgrades.
- **Stepper density, frontier auto-open & bounded inline previews**: Stepper runs now auto-open only the active frontier stage and stages needing attention (preserving manual toggles and showing ready output counts on collapsed headers), render recessed boxes for multi-line/file outputs alongside inline short scalars and compact `22px` actions, use a single-row drag-target file picker and collapsible **Optional inputs (N)** in stage forms, and cap `NodeInspector` inline output previews to `2 KiB` (`Range` fetch) / `8` lines / `400` chars with a **Preview full output** modal trigger.

### Fixed
- The data bundle demo exposes the sample CSV as a preset and features the generated directory and a Markdown audit with the bundle’s actual file count.

### Removed
- The interactive wizard replaces `examples/workflows/staged.yaml` as the public stage approval demo.

## [2.1.0] - 2026-12-04

### Added
- **Agent operations (`AgentOp`) & CLI coding harness adapters**: Author coding-agent nodes via `AgentOp` (`run()` or `self.agent_turn()` / `self.run_agent()`) with automatic JSON Schema generation, file output materialization (`MarkdownFile`, `JsonFile`, `TextFile`, `CsvFile`, `Path`), `agent_turns.json` zero-token replay across checkpoint restarts (`GET /runs/{id}/nodes/{node_id}/agent-turns` and Web UI **Agent Turns** tab), `agent_concurrency` limits, provider/model precedence (`plynx.yaml` -> `workflow.yaml` -> `--agent-provider`/`--agent-model` -> node port), and non-interactive adapters for `claude`, `cursor-agent`, `codex`, `gemini` (with `agy` fallback), `opencode`, `goose`, `aider`, `custom`, and offline `mock`.
- **Stage validators & bounded dynamic graph patching**: Attach `StageValidatorOp` validators to `stages.<id>.validator` (`mode: on_failure | on_anomaly | always`, `allow_graph_edits: forbidden | confirm | auto`, `max_injected_nodes` / `--max-injected-nodes`) to inspect stage outcomes, collect typed repair inputs, propose validated round-trip snapshot patches (`graph_patch.json`), and retarget featured results (`retarget_stage_outputs`). Includes `ADDED BY AGENT` provenance badges, recorded repair history, and interactive patch approval/rejection in Stepper and Graph.
- **Side-effect classification & guardrails**: Added `SideEffect` (`NONE`, `READ`, `WRITE`) metadata on `Op` / `@op`. `plynx validate` warns on unguarded `WRITE` ops without a preceding `require_approval: true` gate, `plynx run-node` blocks `WRITE` ops unless `--allow-side-effects` is passed, `allow_graph_edits: auto` downgrades to `confirm` for `WRITE` splices, and the Web UI displays `write` badges across palette, nodes, and inspector.
- **Stage-first inputs & featured outputs**: Ordered YAML `stages.<id>.inputs` and `outputs` declarations expose labeled fields and feature results in Stepper and Graph, backed by `GET /workflows/{path}/stage-fields` and `POST /workflows/stage-fields`.
- **Built-in `standard_io` expansion (13 to 21 ops)**: Added `AgentPrompt`, `AgentText`, `AgentJson`, `AgentBool`, and `StageSupervisor` (`Core / Agents`), `HttpGetJson` and `HttpPostJson` (`Core / Network`), and `AskQuestions` (`Core / Interactive`).
- **Batch checkpoints & non-fatal warnings**: `self.checkpoint_batch([...])` supports multi-question radio, checkbox, and freeform prompts across REST (`answers`), SSE (`questions`), CLI (`--answers` / `--answer node.cp_n.question_id=value`), terminal prompts, and Web UI checkpoint cards. `self.warn()` / `plynx_sdk.warn()` records non-fatal per-node warnings in `outputs.json` and `result.json`.
- **Baseline drift detection & execution telemetry**: Added `GET /runs/stats`, `drift_alerts` in `GET /runs`, `plynx runs --stats`, and Web UI drift banners.
- **Semantic `Url` port type**: Added `Url` (`Annotated[str, Media("text/uri-list")]`) with static AST discovery, teal link icon, and safe clickable `http://`/`https://` links in Stepper outputs and plain-text previews.
- **Web UI ergonomics**: Added non-blocking Stepper focus dimming for stages awaiting user input, port-type colored graph edges with connected-edge highlighting, and `<datalist>` model suggestions from `plynx.yaml`.
- **Bundled authoring skill, guide, & showcase workflows**: `plynx init` now installs `.agents/skills/plynx-create-workflow/SKILL.md`. Added [Guide: Setting Up Agentic Workflows](docs/guides/agentic_workflows.md), `examples/custom_packs/language_tools`, and `stage_example.yaml`, `adaptive_doc_review.yaml`, and `maintenance_handoff.yaml` workflows.
- **Protocol enums**: Added `AgentTurnStatus`, `GraphEditPolicy`, `ValidatorMode`, `AgentProvider`, and `SideEffect` (`enum.StrEnum`) in `plynx_sdk.protocol`.

### Changed
- **SQLite schema v4 & decision history**: Upgrades schemas v1–v3 in place; retains ordered checkpoint, stage input, approval, and repair decisions plus recorded ports and artifact availability in `RunState`.
- **Idempotent retries & occurrence-scoped gates**: Retrying identical launch, checkpoint, or gate submissions returns the original result; resuming a canceled request issues a new `occurrence_id`, and stage input/approval endpoints require the active `occurrence_id`.
- **Interactive stage input review**: Interactive CLI and browser runs review declared and required inputs before each stage, while unattended CLI runs and API launches omitting `input_review_mode` use supplied values and defaults. Existing YAML workflows remain compatible without stage port declarations.
- **Unified Stepper & Graph stage experience**: Stepper and Graph share stage actions, featured results, and read-only history while preserving in-progress drafts and uploads across stage or view switches.
- **Checkpoint answer & output serving APIs**: `POST /runs/{id}/checkpoints/{node_id}/{checkpoint_id}/answer` accepts `{ "answer": str }` or `{ "answers": {...} }`; `GET /runs/{id}/nodes/{node_id}/outputs/{name}` serves files `inline` by default and as `attachment` when `?download=1` is set.

### Fixed
- Guarded inline and modal output previewers against binary files, `Directory` outputs, and oversized files (>2 MiB text, >50 MiB media).
- Fixed list column collapse on `/workflows` and `/runs`.
- Fixed Left Dock operation card `write` badge overflow.

## [2.0.0] - 2026-11-22

Complete ground-up rewrite as a local-first, code-first workflow engine. Legacy PLynx v1 (`v1.12.1`) is preserved on the `legacy/v1` branch.

### Added
- **Zero-dependency SDK (`plynx-sdk`)**: Define operations as plain Python `Op` subclasses or `@op`-decorated functions with typed ports (`Path`, `Directory`, `Literal`, `Range`, `Media`), `ALLOW_EXTRA_INPUTS`, and interactive `checkpoint()` calls.
- **YAML Workflows & Static Validation**: Human-readable, Git-friendly YAML DAGs with named stages, deferred stage inputs, stage approval gates (`require_approval: true`), and static AST-based validation (`plynx validate`).
- **Local-First Engine & Content-Addressed Storage**: `graphlib` + `asyncio` scheduler backed by SQLite (WAL), append-only `events.jsonl`, and content-addressed blob storage in `.plynx/` with automatic early cutoff and `plynx clean` GC.
- **Isolated `uv` Environments**: Custom Node Packs execute in per-pack isolated `uv` virtual environments with cross-process lockfiles; built-in `standard_io` ops run directly with stdlib only.
- **Built-in `standard_io` Pack**: 13 cross-platform, stdlib-only operations covering text, data, files, and interactive prompts.
- **CLI**: `plynx init`, `validate`, `run`, `resume`, `run-node` (isolated scratch debugging), `runs`, `ops`, `clean`, `ui`, and `agent-guide`.
- **Web UI**: React + TypeScript + Vite application bundled in the `plynx` wheel featuring Stepper view, editable React Flow DAG canvas, live SSE logs, unified run snapshot inspector, and artifact previewers.

### Removed
- MongoDB, Flask, Docker/Kubernetes runtime stack, user accounts/OAuth, cloud storage backends, and distributed worker servers.

### Legacy v1 releases

## [1.9.8] - 2022-12-24

- Parse file extensions in upload dialog to determine the right type.
- Fix redirection logic.

## [1.9.7] - 2022-12-23

- Add ability to upload a file in Workflow editor.

## [1.9.4] - 2022-12-22

- Using Oauth2 to sign-up / log-in.
- Isolate workers from using database directly.

## [1.9.3] - 2022-12-11

- Fix a bug: do not restart a failed Operation without explicit action.
- Indicate running Operations using styles.

## [1.9.2] - 2022-12-10

- Some of the Operations have auto-run disabled.
- Auto-run can be specified on Operations level.
- Improved sync with a running job: it is not restarted with minor changes.

## [1.9.1] - 2022-11-26

- UI fixes.
- MongoDB: allow using disk in aggregation.

## [1.9.0] - 2022-11-25

- Updated react version to 17.
- Using reactFlow as the workflow engine.
- Added interactive Operation lookup.

## [1.8.1] - 2022-10-19

- Using single threaded python DAG by default.
- UI bug fixes.

## [1.8.0] - 2022-10-17

- Auto-sync and auto-run flags for interactive DAGs.
- Interactive DAG editor: subnode status is updated in the edit mode.
- UI: using only kind-title in the nodes.

## [1.7.9] - 2022-04-19

- Local DAG executor now supports Operations defined in the DB.

## [1.7.8] - 2022-04-18

- Refactoring: DB structure relies on python type annotation.
- Using python linters.
- Updated documentation and cleaned up the code.

## [1.7.5] - 2022-02-13

- New python API to create operations from the code.
- Improved Static List Hub with the support of Python API.
- Support of folders in the hubs.
- New local DAG executor.
