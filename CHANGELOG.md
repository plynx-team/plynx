# Change Log
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/)
and this project adheres to [Semantic Versioning](http://semver.org/).

## [Unreleased]

### Added

- Ordered YAML stage inputs and outputs expose labeled fields and feature results in Stepper and Graph. The stage quickstart demonstrates first-stage launch, later input review and recorded results.

- Stage validators can collect typed repair inputs and retarget featured results. Run history records each applied repair, including automatic repairs and interrupted applications completed on resume.
- **`AgentOp`, `StageValidatorOp`, & Coding Harness Adapters (`FEAT-AGT-1b`)**:
  - `AgentTurnsManifest` (`nodes/<node_id>/agent_turns.json`) for 0-token replay across `checkpoint_batch()` restarts, exposed at `GET /runs/{id}/nodes/{node_id}/agent-turns` and rendered in the Web UI **"Agent Turns"** log drawer tab.
  - `AgentOp` (Choice A inherited `run()` and Choice B explicit `run()` + `self.agent_turn()`) and `StageValidatorOp` in `plynx-sdk`, discovered in `<1ms` by the static AST extractor (`ALLOW_EXTRA_INPUTS = True` by default).
  - Auto-generated JSON Schema envelope (`workdir/turn_schema.json`), universal `workdir/turn_output.json` file-out contract with stdout fallback, and automatic file output materialization (`MarkdownFile`, `JsonFile`, `TextFile`, `CsvFile`, `Path`).
  - Modular non-interactive CLI adapters (`claude`, `cursor-agent`, `codex`, `gemini`, `opencode`, `goose`, `aider`, `custom`, and offline `mock`) with `stdin=DEVNULL`, explicit `--resume <session_id>`, `agent_concurrency` semaphore, and 4-level `provider`/`model` resolution (`plynx.yaml` -> `workflow.yaml` -> CLI `--agent-provider`/`--agent-model` -> node input port / `--set`) plus `<datalist>` model suggestions.
- **Protocol enums**: `AgentTurnStatus`, `GraphEditPolicy`, `ValidatorMode`, and `AgentProvider` (`enum.StrEnum`) in `plynx_sdk.protocol`.
- **`self.warn()` / `plynx_sdk.warn()`**: non-fatal per-node warnings recorded in `outputs.json` and `result.json` (`warnings`).
- **Batch checkpoints**: `self.checkpoint_batch([...])` asks several questions (radio, checkbox, or freeform) in one pause. Supported by the REST answer endpoint (`answers`), SSE `node_checkpoint` (`questions`), CLI `--answers` / `--answer node.cp_n.question_id=value`, terminal prompts, and the Stepper / run inspector checkpoint card (**Submit Answers**).
- **Non-blocking Stepper focus dimming**: During `WAITING_FOR_USER`, waiting stage cards show an amber focus outline while sibling stages dim yet remain interactive (undimming on hover, keyboard focus, or node selection, with reduced-motion support).
- **Semantic `Url` port type**: `Url` (`Annotated[str, Media("text/uri-list")]`) in `plynx-sdk` and static AST discovery, registering as `str` with `media: "text/uri-list"`, teal `external-link` icon, and safe clickable `http://`/`https://` links (`target="_blank" rel="noopener noreferrer"`) in Stepper outputs and plain-text previews.
- **Port-type graph edges & connected-edge highlighting**: Graph edges inherit their source port's socket color (with red upstream failure overrides and dashed canceled/blocked edges in Run Inspection); selecting an operation highlights incoming/outgoing edges and dims unrelated edges (with explicit edge selection taking precedence in Editor mode).

### Changed
- SQLite schema 4 retains ordered checkpoint, stage input and approval decisions. Versions 1 through 3 upgrade in place. Run state includes recorded inputs and artifact availability.
- Identical launch, checkpoint and gate retries return the original result. Resuming a canceled request issues a new occurrence ID.
- Interactive runs review declared and required inputs before each stage. Unattended CLI runs and API launches that omit `input_review_mode` use supplied values and defaults. Existing YAML works without stage port declarations. Stage input and approval requests require the open gate's `occurrence_id`.
- Stepper and Graph share stage actions, results and read-only history. In-progress answers and uploads stay with their request while operators inspect other stages or switch views.
- `POST /runs/{id}/checkpoints/{node_id}/{checkpoint_id}/answer` accepts `{ "answer": str }` or `{ "answers": {...} }`.

### Fixed
- Guarded inline and modal output previewers against binary files, `Directory` outputs, and oversized files (>2 MiB text, >50 MiB media), and updated `GET /runs/{id}/nodes/{node_id}/outputs/{name}` to serve file blobs `inline` by default and as `attachment` when `?download=1` is set.
- Fixed Left Dock operation card `write` badge overflow by placing the badge under the operation title inside the middle `minmax(0, 1fr)` grid column.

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
