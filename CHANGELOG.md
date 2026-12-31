# Change Log
All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](http://keepachangelog.com/)
and this project adheres to [Semantic Versioning](http://semver.org/).

## [Unreleased]

### Added

- Report the progress of long loops with `plynx_sdk.progress`, which copies the shape of tqdm. It writes a log line at the start, at most every 30 seconds and at the end. The engine keeps the latest state in `progress.json`, and the server returns it on each node and streams it as `node_progress` events. Graph cards and Stepper operation rows show it live, and keep the last count of a failed or canceled operation.

- Keep finished items of a batch operation with `plynx_sdk.saved_items`. After a failure or cancel, resume processes only the missing items, as JSON values or files. The items belong to a hash of the operation's code, inputs and own provider and model. Checkpoint answers and an inherited provider or model do not change it. Resetting the operation, or a new `plynx run --no-cache`, starts over.
- Show **Retry** on failed and canceled runs. **Resume Run** stays for paused runs. A failed or canceled operation with saved items shows their count, such as "100 of 400 done", when it has no progress bar. The server returns it as `saved_items` on each node. `plynx agent-guide --section pack` and the pack guide say when to save items.

- Delete saved items after the operation succeeds, and after 14 days without use at the end of any run or in `plynx clean`. A partial result keeps them. `cache.max_size` counts them, with hardlinked data counted once, and removes unused blobs first. `plynx clean` and `POST /clean` report the number of item folders.

### Changed

- Agent turns recorded by earlier versions are not replayed because they have no request fingerprint. Unfinished agent runs repeat those calls once.
- A stage validator asks its agent again when a stage result, status, error or the workflow changed.
- A reset keeps every saved input. Resume asks again only for stage fields without a usable value.
- `plynx validate` checks the format of `FileUri` and `DirectoryUri` literals. A malformed literal, or an empty one on an input that no stage lists and no launch value replaces, is now an error. An empty one on a stage input is a warning.

### Fixed

- Report the space that `plynx clean` really frees. It includes run directories, and leaves out blobs that another hardlink still uses.
- Keep cached blobs and outputs read-only when a run or another hardlink to the same file is deleted on Linux or macOS.
- Replay a recorded agent turn only when it matches the request, so adding, removing or reordering items before a resume no longer returns an answer recorded for another item.
- Call the provider again after a `failed` agent turn instead of replaying the failure.
- Keep later agent turns working when an operation catches a provider error.
- Start a new agent session when the provider changed since the previous turn.
- Reset an operation when a later stage has an empty `FileUri` or `DirectoryUri` preset.
- Do not report a `FileUri` or `DirectoryUri` stage input without a preset as an unbound run input.
- Ask for an empty URI preset at its stage in runs that ask only for missing inputs, instead of rejecting the launch.
- Clear the error of the last attempt from the graph card when a node starts again.

## [2.5.0] - 2026-12-28

### Added

- Edit unconnected inputs when resetting operations in an idle run, or edit pending operations without selecting reset roots. Graph and Stepper share a draft that you can save before resuming. The CLI accepts `--set` and `--input` on `plynx reset`, and the reset API accepts typed overrides.
- Use pack-local native commands from `.plynx/tools/<pack>/bin/`. CLI runs, UI runs, and `plynx run-node` search that directory before the inherited `PATH`.
- Open action menus by right-clicking, using the action button, or pressing a keyboard shortcut. Draft Graph menus support editing operations, connections, outputs, and stages. Run operation menus offer reset previews and artifact actions, and run history menus offer rename, duplicate, cancel, and copy actions.
- Explore an illustrated [example gallery](examples/README.md) and a release notes workflow that pauses for approval before export.

### Changed

- Browser tabs show the inspected run’s display name or ID.
- Graph input and output pins are 50% larger.
- Subtle dividers group the **Move to** actions in the Draft Graph operation menu.
- Action menus open without an item focused so keyboard users can choose where to start with the arrow keys.
- The cancel API returns HTTP `409` (`run_not_cancelable`) for finished runs and when cancellation conflicts with a reset, duplicate, rename, or ownership handoff.

### Fixed

- Reset previews show affected operations as pending and hide their old results in Graph and Stepper.
- Graph distinguishes stage inputs from approvals and opens the corresponding form when you click the badge.
- Allow a reset to clear a saved stage file input after the file has been removed.
- Prevent pack widgets from missing the first message from their frame during startup.
- Prevent temporary filename collisions during concurrent artifact writes on Windows.

### Upgrading

- Use `uv tool upgrade plynx` for a uv tool install or `python -m pip install --upgrade plynx` for a pip install. `plynx` 2.5.0 requires `plynx-sdk>=2.5.0,<3.0.0` in the engine environment.

## [2.4.0] - 2026-12-21

### Added

- Grant typed checkpoint widgets read-only access to declared `FileUri` sources. The video clip review example previews and trims the original video, with a still of the clip start in the mini selector.
- Pick chords by bar in MIDI Groove Studio, or paste Roman numerals and chord symbols in the full editor. The widget stores an ordered chord list and key in YAML.
- Edit MIDI Groove Studio's on/off drum grid inline or in full view. Open the bass piano roll in full view to edit one through four octaves, with two by default. Pack widgets can declare static renderer context for catalogs and other metadata.
- Draw held notes in the bass piano roll, move them between pitches and replace overlapping notes. Existing boolean patterns still play separate one-step notes. Drum and bass editors share their grid renderer and use aligned one-pixel borders.
- Size widget frames to their content within shared height limits, with shared padding so short widgets fit their controls. Keep the Run Workflow header and launch controls visible while its inputs scroll.
- Resolve declared typed-review artifact handles to renewable, read-only media grants with byte-range streaming across open and archived occurrences, and add a video clip review workflow and selector widget in `media_studio`.
- Theme pack widgets with a versioned base stylesheet and public CSS tokens. Day/Night changes update the mounted frame in place.
- Mount sandboxed `mini` and `full` pack widgets across workflow inputs, stage forms, typed checkpoints, output previews, and decision history, sharing one host draft with schema fallbacks.
- Review named JSON records in headless checkpoints. CLI and HTTP submissions validate against the frozen request, and a pack revision change starts a fresh review with the earlier attempt retained in history.
- Add built-in Import File and Import Directory operations for sharing one selected input across downstream nodes.
- Browse for a local file or directory when filling workflow inputs, without uploading its contents.
- Use `FileUri` and `DirectoryUri` ports to reference a file or directory in place. Browse server paths or explicitly upload a file or a nested folder from the browser device.
- Browse and search nested directory outputs from Graph and Stepper. Preview matching files in a keyboard-navigable gallery and download individual files independently of the ZIP size limit.
- Preview self-contained HTML reports in an isolated frame with source and download actions.
- Open supported artifacts in a new tab, including interactive HTML reports, CSV tables, and browser-playable video. The new tab can open HTML and media files above the dialog's size limits.

### Changed

- The full clip selector keeps edits local until you choose **Accept**. **Cancel** discards edits, and closing with unsaved changes asks for confirmation.
- Bare `plynx agent-guide` prints a short task index. Use `--all` for the complete reference, or choose `--section workflow|pack|run|cache|widgets`. The widget section includes a runnable RGB checkpoint review with a reference image.
- `StepSequencer.pattern` stores boolean drum cells in YAML and headless runs, preserving step count, track order, and deletions. `StepSequencer.bass_pattern` stores MIDI pitch rows with boolean cells for rests and one-step notes. Held notes store their length at the starting cell. For workflows saved with the earlier mixed grid, convert drum rests to `false` and hits, accents, and ghost hits to `true`. Move bass notes into the piano roll record.
- The artifact output endpoint serves HTML as plain text and applies a sandbox policy to SVG. Downloads preserve the original file bytes.

### Upgrading

- Use `uv tool upgrade plynx` for a uv tool install or `python -m pip install --upgrade plynx` for a pip install. `plynx` 2.4.0 requires `plynx-sdk>=2.4.0,<3.0.0` in the engine environment. Existing SQLite run databases (v1–v8) migrate in place on startup.

## [2.3.0] - 2026-12-13

### Added

- Toggle between Day and Night in the header. New sessions follow live OS color-scheme changes until toggled, and the choice persists across reloads. Day uses soft neutral grays for cards, panels, header and canvas. The Graph shows a subtle plus grid in both themes and highlights selected edges during run inspection.
- Reset selected operations and their downstream consumers in an idle run via `plynx reset <run_id> <node>...` (supporting `--preview`, `--plan-id`, `--acknowledge-write`, `--non-interactive`, and `--json`), `POST /runs/{id}/reset/{preview,apply}`, or **Reset Operation** in the inspector toolbar. Prior attempts are archived per node with CAS retention, reset roots bypass cache until completion, and external writes require separate acknowledgement.
- Set display titles at launch in the CLI or web UI. Rename idle runs in either run inspector, with `plynx runs <run_id> --title` or through `PATCH /runs/{id}`. Operations can set titles through `set_run_title()`, including on checkpoint pauses and cache replay.
- Duplicate idle runs via `plynx duplicate <run_id>`, `POST /runs/{id}/duplicate`, or **Duplicate run** in the inspector toolbar. Copies record `parent_run_id` lineage, receive fresh request occurrences and provider sessions, share completed CAS outputs, and discount inherited splices in drift detection.
- Preview `Directory` outputs as a bounded 200-row sorted file list (with path filtering above 10 entries) and stream on-demand uncompressed `<port>.zip` archives via `GET /runs/{id}/nodes/{node_id}/outputs/{name}?download=true` (200 MiB cap returning HTTP 413). Inline summaries show `<N> file(s) · <size>` with **Preview** and **Download .zip**.
- Ordered `All` node logs by default across live execution, SSE reconnects, reset retries, and duplication via append-only `logs/<node_id>.combined.jsonl`, `PLYNX_LOG_MUX=1` stdio/agent framing, and `GET /runs/{id}/nodes/{node_id}/logs/all` (with `ordered: false` fallback for legacy runs). `LogsPanel` opens every node (including failed nodes) on **All** with Day/Night source badges (`stdout`, `stderr`, `Agent`, and attempt dividers) and click-to-open **Agent Turns**.
- The `language_tools`, `media_studio`, `pedalboard_studio` and `podcast_studio` example packs each include a checked-in `uv.lock` for isolated demo runs.

### Changed

- Cache keys now hash transitive intra-pack static imports, ancestor package initializers, bundled non-Python package data, and `pyproject.toml` alongside `uv.lock`, so edits to helper modules or pack dependencies invalidate stale cache entries.
- Graph patch confirmation now offers **Approve Patch**, **Ignore** (`--ignore-patch <stage_id>`, continues without applying the patch), and **Reject** (`--reject-patch <stage_id>`, fails the validator and run).
- In Graph run inspection, selecting an operation or stage validator scopes the properties dock to that node's own properties and open checkpoints instead of wrapping them under the stage panel and **Technical details**. Deselecting returns to the active stage, while Stepper view is unchanged.
- Run Inspection renders the `Inspecting Run #<id>` bar as an in-flow header spanning the center workspace up to the Properties pane instead of floating over the graph canvas.
- CLI, API and browser runs use an explicit run value, the authored stage preset, or the operation default, in that order. The stage-fields API exposes presets and run history records when a preset supplies the value. Relabeling or unpinning an exposed input in Graph preserves the node's literal.
- The document review demo exposes document text and features a Markdown review brief. The maintenance handoff exposes the sample ticket export and features the repaired draft notice. The stage example labels Message first, and Foo or Woo features the selected answer.
- The interactive wizard collects category and role in one checkpoint and uses the approved summary as the onboarding report body.
- The podcast demo exposes script text and voice, uses one script file for narration and the transcript, and features the mixed WAV and Markdown show notes.
- The groove demo exposes chord progression, drum pattern, BPM and bars. Its sequencer takes BPM and bar count from the chord score. The Bach demo exposes source MIDI and tempo. Both feature the piano roll and mastered WAV. The art demo exposes palette, zoom and title and features the filtered Mandelbrot poster.
- The data bundle demo exposes the sample CSV as a preset and features the generated directory and a Markdown audit with the bundle’s actual file count.

### Fixed

- Preserved multiline text and line breaks across run views (checkpoint questions, stage inputs, submitted inputs, node inspector values, and stage excerpts).
- Fixed a terminal run ownership release race so follow-up actions (`reset`, `duplicate`, `resume`, rename) cannot observe a finished run still held by an exited owner.
- Fixed a race between node status event persistence and stage gate opening by writing SQLite and `events.jsonl` before updating in-memory node status.
- Podcast narration and show notes preserve leading spaces and trailing newlines in the shared script file.

### Removed

- The interactive wizard replaces `examples/workflows/staged.yaml` as the public stage approval demo.

### Upgrading

- Use `uv tool upgrade plynx` for a uv tool install or `python -m pip install --upgrade plynx` for a pip install. `plynx` 2.3.0 requires `plynx-sdk>=2.3.0,<3.0.0` in the engine environment. Existing SQLite run databases (v1–v7) migrate in place on startup.

## [2.2.0] - 2026-12-06

PLynx 2.2 adds unattended stage approvals and repair decisions, improves operation discovery for pack authors and agents, and makes large workflows easier to inspect in the browser.

### Added

- Resume a waiting run in automation. Use `--set` or `--input` to supply deferred values, `--approve-stage` to approve a stage, and `--approve-patch` or `--reject-patch` to resolve a validator's repair proposal. [Resume flags and exit codes](docs/PROTOCOL.md#11-cli)
- Browse packs with `plynx ops --packs`, filter operations with `--pack <name>`, or look up an operation by full ID or unique name. The table includes docstring summaries, and `--json` returns pack summaries or full operation schemas.
- `plynx init` installs or refreshes separate workflow authoring and run skills. It also mirrors them into Claude Code workspaces. Use `plynx agent-guide --section workflow`, `--section pack`, or `--section run` for a focused reference. [Agent guide](docs/AGENT_GUIDE.md)
- `plynx validate` warns about path-like custom outputs declared as `str`, missing or poorly formatted pack descriptions, and unusually large stage forms or long labels. Warnings are advisory. [Validation rules](docs/PROTOCOL.md)
- PLynx checks PyPI for updates in the background and caches the result for 24 hours. Set `NO_UPDATE_NOTIFIER=1` to disable it.
- Resize the browser properties panel and logs drawer, and resize or maximize the run launch and artifact preview dialogs. The browser remembers the sizes. In the graph, use the star beside a port to expose a stage input or feature an output, then edit its label in the inspector.

### Changed

- `plynx runs --json` returns an object with `runs` and `drift_alerts`, including when the workspace has no runs.
- Resume validates overrides against the run snapshot. It records partial input submissions and keeps the gate open until required inputs are supplied. Stage and repair decisions apply to the specific pending request after the engine claims the run and validates the snapshot.
- Stage validators receive pack summaries and compact operation schemas in `stage_context.json`. The `plynx-sdk` agent prompt now points to `plynx ops <op_id> --json` for full metadata, including defaults. The SDK's operation authoring API is unchanged.
- Stepper opens the next active stage and stages needing attention, preserves manual toggles, and shows ready result counts on collapsed stages. Stage forms support drag-and-drop file uploads and collapse long optional input lists. Graph cards collapse untouched defaults, and the node inspector shows short output excerpts with a full preview action.

### Fixed

- Graph edits keep stage fields in sync when moving a node, wiring an exposed input, or deleting a node. Dialogs ignore drag gestures that end on the backdrop and keep unsaved forms open on Escape or backdrop clicks.
- Upgrading PLynx refreshes cached operation metadata so discovery picks up changes to the extractor.
- Release builds verify the newly built wheel before placing artifacts in `dist/`, even when older wheels are already present.

### Upgrading

- Use `uv tool upgrade plynx` for a uv tool install or `python -m pip install --upgrade plynx` for a pip install. `plynx` 2.2.0 requires `plynx-sdk>=2.2.0,<3.0.0` in the engine environment. To refresh bundled agent skills in an existing workspace, run `plynx init` from its root.
- If a custom stage validator reads `stage_context.json` directly, use `plynx ops <op_id> --json` for metadata omitted from compact `registered_ops` entries. Scripts that parsed the text from `plynx runs --json` should read the `runs` and `drift_alerts` fields. [Protocol reference](docs/PROTOCOL.md)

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
