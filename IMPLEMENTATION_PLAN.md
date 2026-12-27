# PLynx implementation checklist

**Temporary. Delete this file before merging to main.** Reviewed against v2.4.0 (`23d8ca7`) on 2026-12-27. Five items are approved for implementation. None is complete on this baseline. Finish FEAT-ENG-8 before wiring the reset menu in FEAT-UI-16.

Paths below start at `ui/src/` for React and `packages/plynx/src/plynx/` for Python.

## 1. FEAT-UI-20 · Run name in the browser tab

- [ ] Share the display rule from `components/RunTitle.tsx` (`run.title?.trim() || run.id`). Set `document.title` to `<display name> · PLynx` in both `RunDetail` and `WorkflowEditor` run inspection. Only the active run owns the title.
- [ ] Test opening, renaming, clearing, receiving an SDK title update and switching runs without reload. Leaving inspection restores the destination title. Preserve `ArtifactViewerPage` titles.

## 2. DOCS-1 · README positioning

- [ ] Tighten `README.md` Highlights. Cover local files and SQLite, isolated uv packs with per-attempt process exit, hardlink-or-copy artifact storage with caching/reset/duplicate, Stepper review with typed checkpoints/galleries/HTML, and Git-friendly YAML and Python for coding agents.
- [ ] Add a six-row **When NOT to use PLynx** table. Pair integrations and triggers with n8n/Kestra, team apps with Windmill, scheduled ETL with Airflow/Prefect/Dagster, single-environment prototypes with Streamlit/Gradio/Marimo, interactive diffusion with ComfyUI, and headless scientific pipelines with Metaflow/Snakemake/DVC.
- [ ] Keep the comparison under a minute to read. Preserve Installation and Quickstart. Check claims against `docs/ARCHITECTURE.md` and `docs/PROTOCOL.md`. Avoid guarantees about GPU memory or cache freshness.

## 3. FEAT-ENG-8 · Stage resets and edit parameters

- [x] Extend `engine/reset.py`, `api_models.py`, `server/routes/runs.py` and `cli/__init__.py` together. Use one preview/apply path for multiple roots and typed overrides keyed by `node.port`. Allow edits to pending nodes alone. Preserve existing reset-only callers. Reuse CLI resume parsing for `--set` and `--input`.
- [x] Resolve ports from the accepted run graph and current registry. Allow only unconnected inputs on pending or planned-reset nodes. Prefill the last effective value before reset clears it. Use saved overrides, recorded values, snapshot presets and Python defaults as applicable. Preserve explicit null, false, zero and empty values. Show new inputs. Never import new wiring or modify source YAML.
- [x] Preview the union of affected nodes once. Include edits and relevant schema in the plan fingerprint. Recheck under the run claim. Reject busy/stale requests (409), incompatible ports, invalid values or missing write acknowledgements (422) before mutation. Allow missing required values at Save. Gate execution until supplied.
- [x] Extend `store/node_reset.py` journal and receipt. Commit resets, overrides and input sources together, sync the run manifest and leave the run idle in `PENDING`. Preserve archives, unrelated results and root cache bypass. Reopen affected consumers, validators, input reviews and approvals with saved values. Crash recovery and retry must produce one receipt.
- [x] Share a per-run, in-memory draft between Graph and Stepper in both inspection entry points. Adapt `OperationReset` and `NodeInspector`. Mark edits and planned resets separately from stored status. Recompute preview on changes. Discard or reload restores saved results and approvals.
- [x] **Save** commits without starting. On Resume with a draft, **Save & Resume** waits for successful Save, **Discard** restores the saved view, **Cancel** keeps editing. Keep the draft on failure.
- [x] Extend `tests/test_{reset_plan,node_reset,reset_interfaces,stage_inputs}.py` and `ui/e2e/reset.spec.ts`. Cover overlapping roots, stale plans, external writes, interrupted Save, new required/defaulted ports and CLI/UI parity. Run at `speed=1.0`, reset to `0.8`, save, resume, then verify the next reset shows `0.8`.

## 4. FEAT-ENG-10 · Pack-local native commands

- [x] In `engine/runner.py`, share one child environment helper across normal execution and `run-node` replay. After provisioning, prepend the absolute workspace `.plynx/tools/<pack>/bin/` to inherited PATH with `os.pathsep` only when the directory exists. Preserve uv interpreter selection, host fallback, parent PATH, other packs and built-ins.
- [x] Document in `docs/PROTOCOL.md`, `docs/guides/author_pack.md` and `docs/AGENT_GUIDE.md` (Pack and Run). Keep Python packages in uv. Prefer compatible prebuilt tools. Document publisher, platform, locks or checksum, setup and a sample command in the pack README. Users or agents expose binaries, links or launchers locally. PLynx never installs or builds tools. No SDK helper or YAML changes.
- [x] Test two ops and their subprocesses, two packs with conflicting host commands, absent directory and missing command fallback. Use `shutil.which` inside the node. Document that changing binaries can reuse stale cache and a fresh `plynx run --no-cache` bypasses lookup.
- [x] Verify CLI, UI and replay resolve the same FFmpeg/ffprobe pair. Tested with a clean source export, a fresh workspace and links to the installed FFmpeg and ffprobe 5.1.9 binaries.
- [ ] Check separately prepared Brush on compatible hardware. Verified command resolution with a disposable Brush fixture.

## 5. FEAT-UI-16 · Graph and run history menus

- [x] In Draft Graph, capture target IDs and pointer coordinates on open. Pass IDs explicitly to actions. Reuse mutation history, Properties, the operation picker, `screenToFlowPosition` and `validateConnection`. Preserve toolbar, left-click logs and selection on dismissal. No insertion into existing edges.

| Target | Actions |
|---|---|
| Draft canvas | Search and add operation here, add stage here, fit view, auto layout |
| Draft node | Rename, duplicate, move to existing/new stage, copy ID or operation name, delete |
| Draft edge | Focus source or destination, copy source reference, disconnect |
| Draft output | Copy reference or port name, pin/unpin stage output, connect to compatible new operation |
| Draft stage header | Rename, toggle approval with checkmark, move earlier/later, configure validator, delete with existing safeguards |
| Run node | Open reset preview, copy ID or operation name, copy reset preview command, preview/download available supported outputs |
| History row | Rename, duplicate, copy run ID/URL/resume command, cancel |

- [x] Cover `RunsHistoryPane` and `RunList`. Put the visible menu button outside the card link. Share toolbar eligibility, recheck the target and surface conflicts. Block busy rename/duplicate/reset. Preserve reset write acknowledgement. Copy only, never run, `plynx reset <run_id> <node_id> --preview --json` and `plynx resume <run_id>`.
- [x] In Draft Graph, provide visible access and keyboard opening, menu roles, arrows, Enter, outside dismissal and focus return. Escape closes only the menu. Keep native menus on inputs, selected text, code, logs and links. Check viewport edges in Day and Night.
- [x] Test selecting A then acting on B, undo, placement after pan/zoom, last-stage protection and populated-stage reassignment. In `video_clip_review`, copy `$review.clip` and `$extract.images`. Verify run views expose no graph edits.
- [x] Verify keyboard and pointer behavior for run node and history row menus. Duplicating B refreshes history and exposes the child while A stays open.

## Hold for decisions · Do not implement

| ID | What remains open |
|---|---|
| FEAT-UI-19 | Snapshot validation forbids node deletion. Define graph mutation rules and in-place vs new-run saves beyond ENG-8. |
| FEAT-ENG-9 | Scheduler enforces earlier stages. Decide branch joins, skipped paths, later selection and CLI gates. |
| FEAT-ENG-12 | Test FFmpeg 5 and 9 together and replay after upgrades before adding version management. |
| FEAT-AGT-8 | Widget tokens do not style standalone HTML. Choose report template delivery and sandbox theme sync. |
| FEAT-UI-21 | Choose favicon, app logo or both and accessible status cues. |
| FEAT-UI-22 | Artifact routes serve outputs. Define safe input access, changed external file handling and preview density. |
| FEAT-UI-23 | Confirm handle and hit area sizes. Current 10px handles use inline transforms that override hover scaling. |

## Before merge

- [x] Update matching docs with each change. Regenerate API types with `uv run python scripts/gen_ts_types.py` when models change. Run the checks in [AGENTS.md](AGENTS.md) and relevant browser scenarios. Record any unverified cases.
  - Reviewed sections 3–5 on Linux arm64. Native Brush and macOS `say` remain unverified. The portable fixtures passed.
- [ ] Delete `IMPLEMENTATION_PLAN.md` and verify it is absent from the diff against main.
