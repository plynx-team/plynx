# Stage inputs, results and decision history

Implementation plan · 2026-11-28 · Baseline `9ded3b2`. Complete phases in order. Each phase includes its tests and matching documentation in the same change.

A user should be able to run a workflow, answer questions, review a repair and find an earlier result entirely in Stepper. Graph provides the same run actions and decisions in its properties bar. Workflow YAML owns the declarations, Python owns port types and defaults, and the selected run owns actual values and history.

## Phase 1 — Stage declarations and validation

```yaml
version: 1
name: stage_example
stages:
  compose:
    title: Compose message
    inputs:
      - ref: $join.b
        label: Suffix
    outputs:
      - ref: $join.text
        label: Message
nodes:
  join:
    op: standard_io/text:Concat
    stage: compose
```

- [x] Add ordered, optional `inputs` and `outputs` lists to `Stage` in `workflow/models.py`. Each entry has `ref: $node.port` and optional `label` (fallback to the port name). The enclosing list determines direction. Keep node input wiring syntax intact. Preserve entries through stage normalization, YAML round-trip editing, REST serialization and snapshots.
- [x] In `workflow/validator.py`, reject missing nodes/ports, wrong direction or stage, duplicate refs within a list and editable inputs already fixed or wired in YAML. Report stage, list and offending ref. Checks apply in CLI, API launch and candidate repair validation. Featured declarations add no execution edges or cache-key components. Preserve existing explicit CLI overrides.
- [x] Build one server-side stage field description from the Op registry. Emit authored fields first, then unlisted, unbound required fields in node declaration and Python signature order. Expose optional fields when listed. Carry types, defaults, choices, ranges, file/media types and source. Preserve support for required validator inputs.
- [x] **Verify:** the example shows **Suffix** with its Python default, required `join.a` exactly once, and result **Message**. Test both directions with identically named ports, invalid refs, label-only cache reuse, old YAML, and Graph save/reload. Update generated TypeScript and `docs/PROTOCOL.md`.

`GET /api/v1/workflows/{path}/stage-fields` returned **Suffix** with a one-space default, required `join.a` once, and **Message** for `join.text`. A run with `join.a` set to `hi` produced `"hi "`. Backend coverage includes both port directions, required validator inputs, CLI overrides, cache reuse after label changes, and snapshot round-trips. Chromium coverage includes Graph save/reload and a validation error when an edit fixes an exposed input. [Protocol](../docs/PROTOCOL.md#2-workflowyaml) · [Backend tests](../tests/test_stage_declarations.py) · [Browser tests](../ui/e2e/smoke.spec.ts)

Ruff lint and format, mypy, generated-type verification, 399 Python tests, UI lint and typecheck, 182 UI tests, nine Chromium smoke tests, and the UI build passed. Verification ran on macOS. Linux, Windows, and other browsers remain unverified.

## Phase 2 — Stage start, API and CLI

- [x] Share the stage descriptor across launch and waiting-gate APIs. Persist an explicit input-review mode on the run. Browser and interactive CLI review exposed fields immediately before each stage. Unattended CLI/API use supplied values and Python defaults. Default omitted API mode to the existing missing-input behavior. Preserve explicit approvals, checkpoints and CLI exit 2 for genuine waits.
- [x] Present all editable fields together. One submission starts the first stage and run; preserve launch options and unsaved-draft handling. Later stages use **Start stage**. An eligible stage with no editable fields starts automatically. Review optional-only forms in interactive mode. Keep normal file/directory inputs supported.
- [x] Validate and commit the whole submission against the current run, stage, gate kind and occurrence before dispatch. Return field errors and preserve the draft on failure. Distinguish omission, allowed null, empty text, zero and false. Reject unknown or wired fields on the stage form. Record effective values and sources, including defaults, files and CLI overrides.
- [x] **Verify:** first vs later stages, invalid field plus valid upload, supplied/default-only values in both modes, zero/false, no fields, cancellation and resume. A duplicate submission starts work once. An input submission cannot approve an end-of-stage gate. Extend `test_stage_inputs.py`, `test_stage_gates.py`, CLI and server tests.

The browser creates an occurrence ID for the first stage form. The server issues subsequent gate IDs. SQLite commits the answer and the effective values together. Phase 3 can reuse this ID for decision history and retry receipts. [API contract](../docs/PROTOCOL.md#7-sqlite-plynxplynxdb)

| Acceptance criterion | Verification |
|---|---|
| Launch and waiting gates share fields and preserve review mode | Compared saved-workflow, draft and open-gate descriptors. CLI and REST tests covered supplied values, Python defaults, optional-only review and omitted API mode. [API tests](../tests/test_server.py) · [CLI tests](../tests/test_cli_interaction.py) |
| First and later stages start at the right time | Chromium launched from the first form, inspected the later form in Stepper and started it in Graph. Component and engine tests covered unsaved drafts, launch options and automatic starts when no fields are editable. [Browser tests](../ui/e2e/smoke.spec.ts) · [Launch form tests](../ui/src/components/RunInputsForm.test.tsx) |
| Whole-form validation preserves draft and provenance | Exercised real files and directories, an invalid field beside a valid upload, unknown and wired keys, omission, null, empty text, zero and false. Checked persisted sources and retried without uploading again. [Stage input tests](../tests/test_stage_inputs.py) · [Launch form tests](../ui/src/components/RunInputsForm.test.tsx) |
| Duplicate, stale and canceled answers cannot dispatch work | Raced first-stage submissions and later-stage submissions. Verified one run, one node attempt and a 409 for each duplicate. Replayed an input answer at an approval gate, canceled a waiting run, resumed it and rejected its old occurrence. CLI exit 2 and checkpoint replay remain covered. [Gate tests](../tests/test_stage_gates.py) · [Input and approval regression](../tests/test_r1_core_correctness.py) |

Ruff lint and format, mypy, generated TypeScript verification, 406 Python tests (including wheel smoke tests), UI lint and typecheck, 183 UI tests, the UI production build and 10 Chromium smoke tests passed on macOS. Linux, Windows, Firefox and WebKit were not exercised.

## Phase 3 — Durable decisions and safe retries

- [x] Extend the SQLite store and run-state API to retain each request occurrence, including both input and approval gates. Reuse checkpoint replay IDs. Persist a stable occurrence ID, per-run sequence, owning stage/Op, question or decision label, answer or artifact ref, source when known, timestamps and outcome. Preserve individual answers within a batch.
- [x] Commit the answer and resolution together. First valid answer wins. An identical retry returns the recorded result; conflicting, superseded or canceled submissions cannot overwrite it. SSE notifies clients to reconcile against stored state. On reconnect or resume, restore resolved history and open requests without duplicating either.
- [x] Read old runs using available checkpoint/gate data. Mark missing historical detail unavailable. Use recorded inputs and artifacts for historical views, including cache hits. Distinguish submitted, consumed, never produced and cleaned-up artifacts. Keep environment secrets out of history.
- [x] **Verify:** migrate an existing DB; answer parallel prompts in reverse order; submit a batch; race Graph, Stepper and CLI answers; cancel with a draft open; reload after editing workflow labels or Python defaults. Extend store, checkpoint, server and UI reducer tests.

| Acceptance criterion | Verification |
|---|---|
| Ordered, durable occurrences | Answered parallel checkpoints in reverse order and resumed the run. Checked stable IDs, sequence, owners, timestamps and each answer in a batch. Verified that both gate kinds survive on the same stage. [Checkpoint tests](../tests/test_checkpoints_engine.py) · [Batch tests](../tests/test_batch_checkpoints.py) · [Store tests](../tests/test_store.py) |
| Safe retries, cancellation and reconnect | Raced live Graph, Stepper and terminal submissions. Checked one stored answer and the downstream value. Retried launches and stage submissions, canceled an open browser draft, resumed and rejected the old occurrence. Replayed stale SSE events and reconciled overlapping snapshot reads. [Chromium tests](../ui/e2e/smoke.spec.ts) · [Stage input tests](../tests/test_stage_inputs.py) · [Reducer tests](../ui/src/api/reducer.test.ts) |
| Old runs and historical values | Migrated v1, v2 and v3 fixtures and reopened the v3 database twice. Edited a workflow label and an Op default after a cache hit, then reloaded the original run. Checked submitted and consumed values, never-produced outputs, missing CAS content and exclusion of a workspace environment secret. [Store tests](../tests/test_store.py) · [Reload test](../tests/test_batch_checkpoints.py) · [Inspector tests](../ui/src/graph/NodeInspector.test.tsx) |

## Phase 4 — Validator repairs and featured results

- [x] Reuse `StageValidatorOp`’s **ask → resume → propose** flow. Bind a literal or compatible completed output when available. For a missing human value, ask inside the validator’s stage before proposing the patch. Validate scalar/choice answers against destination port types; ask again with the field error when invalid. First release supports existing artifact references. If a repair requires a fresh file/directory upload, explain the limitation before approval.
- [x] Extend SDK `GraphPatchPayload`, provider turn schemas/prompts, engine mutation validation, API and live diff rendering together. Add an optional ordered `retarget_stage_outputs` list with `stage`, `from` and `to` refs. Match the old featured declaration exactly; require an active, compatible same-stage destination and preserve label/order. Reject dangling or superseded producers and unsatisfied required inputs on injected work in the active stage. Future stages still collect their inputs at their gates.
- [x] Show reason, input sources, additions, rewiring and output retargeting in the live approval. Apply the validated change only to the run snapshot, preserving existing mutation, lineage and side-effect guards. Persist approval/rejection independently of application. Use a durable application receipt and reconcile on resume so **DAG changed** appears exactly once per applied patch, including automatic repairs.
- [x] **Verify:** mock validator asks, resumes, combines the answer and a prior output, and adds a fallback. Reject missing bindings and invalid retargets. On approval the featured result resolves to the fallback, completed outputs stay inspectable, and later stages wait for validation. Exercise rejection, application failure, two repairs from one validator and interruption during apply. Historical views show the decisions and applied-change markers; historical graph diffs are deferred.

| Acceptance criterion | Verification |
|---|---|
| Ask, validate and resume | A mock validator asked for an integer choice. The CLI resumed twice with invalid answers and received field errors. The accepted answer and the original output fed the fallback. Missing file and directory bindings produced the upload limitation before approval. [Engine tests](../tests/test_engine_stage_validator.py) |
| Retarget featured outputs | The protocol fixture round-trips through the SDK. Mutation tests cover exact matching, stage, direction, type, active producers, missing recorded outputs, lineage and preservation of explicit and implicit labels. The run API returned the fallback in declaration order and retained the original recorded output. [Protocol](../docs/PROTOCOL.md#5-ipc-between-engine-and-child) · [Fixture](../tests/fixtures/graph_patch.json) |
| Apply and recover | Tests cover rejection, automatic repairs, write-side-effect confirmation, two proposals from one validator, failure before journaling, failure before snapshot replacement, an owner process exiting between snapshot writes and interruption after the receipt commit. Resume retained one receipt per applied patch and one execution of the repaired work. A future stage opened its gate for a newly injected required input after validation. [Recovery and gate tests](../tests/test_engine_stage_validator.py) |
| Inspect live and historical repairs | Component tests check the live reason, input sources, additions, rewiring and output retargets. Chromium approved a repair using an existing file artifact, reloaded Stepper and Graph, and found the approval plus one **DAG changed** marker in each. [Component tests](../ui/src/graph/StageValidator.test.tsx) · [Browser test](../ui/e2e/smoke.spec.ts) |

Ruff lint and formatting, mypy, generated TypeScript verification, 429 Python tests including wheel smoke tests, UI lint and typecheck, 186 UI tests, 13 Chromium tests, the production UI build and both wheel builds passed on macOS. Live provider accounts, Linux, Windows, Firefox and WebKit were not exercised.

## Phase 5 — Shared Graph and Stepper experience

- [x] Reuse `PortInput`, checkpoint and approval controls in one stage form/action implementation. Stepper embeds it in the owning card; Graph uses the properties bar for the selected stage or Op. Provide stage selection for implicit `main` without drawing its frame. Remove duplicate actionable overlays and top-level checkpoints.
- [x] Give each stage a compact header with its title, status, blocker and parallel progress. Expand the stage needing attention. Keep operations/logs under technical details with a direct failure link. Show ready actions in durable arrival order; allow independent answers in any order. Keep batches together. Reports enter activity and link to any decision they trigger.
- [x] Allow multiple cards open. Preserve unsubmitted answers/uploads while inspecting previous stages or switching views. Use **Needs your attention**, **Results**, **Inputs used** and read-only **History** as applicable. Show featured previews/downloads and **View outputs** for everything else. Mark the same ports in Graph. Use run-snapshot values during inspection and keep the run ID visible when switching views.
- [x] **Verify:** extend components and Playwright smoke coverage. While stage 2 waits, inspect stage 1’s inputs/output, switch to Graph, return and submit the intact draft. Reopen the completed run in both views and compare decisions. Cover implicit `main`, no featured outputs, missing artifacts, keyboard operation and status labels readable without color.

| Acceptance criterion | Verification |
|---|---|
| Shared actions and implicit stage selection | Chromium found the checkpoint in the selected stage and Op properties, checked that the selected Op had one actionable copy, and submitted from Graph. It selected implicit `main` without a frame and listed its unfeatured output. [Browser tests](../ui/e2e/smoke.spec.ts) |
| Stage status, progress, failures and activity | Component tests checked auto-expansion, multiple open cards, parallel progress, durable request order and reverse-order answers with one batch submission. Chromium used the direct failure link and followed a repair report to the live approval and the recorded decision. [Stepper tests](../ui/src/stepper/StepperView.test.tsx) · [Run inspector tests](../ui/src/components/RunInspector.test.tsx) · [Browser tests](../ui/e2e/smoke.spec.ts) |
| Drafts, recorded values and history | Chromium opened stage 1 with the keyboard, checked its consumed input, previewed and downloaded its featured file, and checked the same port labels in Graph. It returned to Stepper and submitted the stage 2 text and upload, then reopened the run and compared read-only history in both views. Component and browser tests covered a cleaned-up artifact with preview and download controls absent. [Browser tests](../ui/e2e/smoke.spec.ts) · [Run inspector tests](../ui/src/components/RunInspector.test.tsx) |

Ruff lint and format, mypy, generated TypeScript verification, 429 Python tests including wheel smoke tests, UI lint and typecheck, 188 UI tests, the production UI build and 16 Chromium smoke tests passed on macOS. Linux, Windows, Firefox and WebKit were not exercised.

## Phase 6 — Documentation, agent guidance and release checks

- [x] Update `README.md`, `CHANGELOG.md`, `docs/PROTOCOL.md`, `docs/ARCHITECTURE.md`, `docs/UI_STYLE.md`, and the create-workflow, agentic-workflows and debugging guides alongside the relevant phases. Include the YAML example, CLI/API modes, migration behavior, patch schema, history semantics and first-release repair input limits.
- [x] Update `docs/AGENT_GUIDE.md`, the bundled `packages/plynx/src/plynx/skills/plynx-create-workflow/SKILL.md`, and affected repo `AGENTS.md` rules. Teach agents to label exposed ports, feature meaningful results, reuse upstream outputs, ask before proposing a repair and retarget explicitly. Verify `plynx agent-guide` and the skill installed by `plynx init` from the built wheel.
- [x] Add or adapt a runnable example under `examples/workflows/`. Exercise an unannotated legacy workflow and the staged example through the normal CLI/API/UI entry points. Keep mock providers and failure fixtures in tests. Validate docs snippets and generated types.
- [x] Run repo checks from root: `uv run ruff check`, `uv run ruff format --check`, `uv run mypy`, `uv run pytest`. Regenerate with `uv run python scripts/gen_ts_types.py` and verify `--check`. From `ui/` run `npm run lint`, `npm run typecheck`, `npm test`, `npm run test:e2e` and `npm run build`. Build the wheel with `uv run python scripts/build.py` and run `uv run pytest tests/test_wheel.py`.

| Acceptance criterion | Verification |
|---|---|
| User and release documentation | Updated the quickstart, changelog, protocol, architecture, UI style and operator guides. The snippet tests validate YAML and Python against the registry and round-trip the documented patch through the SDK. The Python suite covers database migration, recorded history and repair input limits. [Snippet tests](../tests/test_docs_snippets.py) |
| Agent guidance and wheel install | Updated the agent guide, bundled skill and repository rules. An isolated wheel install printed the current guide with `plynx agent-guide` and installed the matching skill with `plynx init`. [Wheel tests](../tests/test_wheel.py) |
| Staged and unannotated workflows | Ran the README commands and interactive prompts for the staged example. REST tests exercised default and review mode. Chromium showed the draft in Stepper, started the next stage in Graph and showed the final result. The unannotated checkpoint example ran from the CLI and browser using the normal API. Chromium also rejected an invalid Graph draft before launch. [Example](../examples/workflows/stage_example.yaml) · [REST tests](../tests/test_server.py) · [Browser tests](../ui/e2e/smoke.spec.ts) |
| Release checks | Ruff lint and format, mypy, all 431 Python tests, TypeScript regeneration and drift check, UI lint and typecheck, 188 UI tests, 16 Chromium smoke tests, the UI build, both wheel builds and the separate four-test wheel suite passed. |

Verification ran on macOS with Chromium. Linux, Windows, Firefox, WebKit and live provider accounts were outside this verification.

**Deferred:** historical per-proposal diff replay, Graph controls for authoring featured declarations, a cross-stage decision timeline, fresh uploads inside repair checkpoints, and restarting from an earlier stage. Graph edits that break a declaration must surface validation errors before launch.
