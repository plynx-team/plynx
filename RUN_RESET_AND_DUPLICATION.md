# Run reset and duplication

Implementation handoff for `FEAT-ENG-5` and `FEAT-ENG-7`, based on PLynx `main` at `dcb1a11` (2026-12-11). Ship checkpoints 1–6 as phase 1. Checkpoints 7–8 are a separate follow-up. Read [AGENTS.md](AGENTS.md) for repository checks and [PROTOCOL.md](docs/PROTOCOL.md) for the current CLI, API, and disk formats.

The table gives suggested coding models, reasoning settings, and relative engineering effort. Small means a localized change, medium spans a few components, and large involves durable state or recovery. Check a box once its **Pass** condition is demonstrated.

| Checkpoint | Engineering effort | Suggested model | Reasoning |
|---|---|---|---|
| 1. Compute the reset plan | Medium | `gpt-6.2-sol` | High |
| 2. Claim and release a run | Large | `gpt-6.2-astra` | High |
| 3. Archive and commit reset | Large | `gpt-6.2-astra` | Extra high (`xhigh`) |
| 4. Resume and retain artifacts | Large | `gpt-6.2-astra` | High |
| 5. Expose CLI, API and UI | Medium | `gpt-6.2-sol` | Medium |
| 6. Verify and ship reset | Medium | `gpt-6.2-astra` | High |
| 7. Create an independent copy | Large | `gpt-6.2-astra` | Extra high (`xhigh`) |
| 8. Verify and ship duplication | Medium | `gpt-6.2-sol` | High |

## Phase 1 · Reset nodes in the existing run

### 1. Compute the reset plan

- [x] Build a read-only planner shared by the CLI and API. Resolve one or more selected node IDs against the run’s accepted snapshot. Inspect the active graph, including injected nodes and excluding superseded nodes. Reject empty selections and unknown or superseded IDs. Deduplicate overlapping roots.
- For ordinary nodes, use [compute_ancestors](packages/plynx/src/plynx/workflow/mutation.py). Include a node if it is selected or any selected root is its data ancestor. Reconsider runtime validators for affected stages and validators with explicit inputs from affected outputs. Their scheduling edges to later stages do not establish data consumption.
- Return selected roots, downstream nodes, validators, affected stage input fields and approvals, and affected operations declaring `SideEffect.WRITE`. Use a stable order. Bind confirmation to the observed run state and plan so stale previews can be detected.

**Pass** — Reset a producer with two consumers across a stage boundary. Both consumers and the affected validator appear once. An independent completed write in a later stage stays outside the plan. A write that actually consumes the producer appears in the write list.

### 2. Claim and release a run

- [x] Accept `WAITING_FOR_USER`, `FAILED`, `CANCELED`, and `SUCCESS` once the run is idle. Check ownership and active work, including environment builds and unrelated operations. A waiting scheduler must stop dispatching and release its claim before reset. Preserve unrelated pending requests during this handoff.
- Give reset, CLI resume, API resume, and automatic resume one atomic per-run claim. Use a distinct owner per operation, even inside one server PID. Pass the acquired claim from a route into its scheduler and release only that claim. Reuse SQLite transaction and dead-owner recovery patterns in [RunStore](packages/plynx/src/plynx/store/run_store.py).
- Revalidate the confirmed plan under the claim. Reject changed plans or busy runs with HTTP 409 and a corresponding CLI error. Keep the claim through recovery or commit. Coordinate checkpoint and stage submissions so an old form cannot write into the new occurrence.

**Pass** — Race reset against resume from two tasks in one server and from separate CLI/server processes. Only one overlapping operation acquires the claim. Reset also refuses a run with an unrelated active node. Releasing a live waiting scheduler preserves its unanswered forms.

### 3. Archive and commit reset

- [x] Follow the existing validator patch journal in `store/run_store.py`. Assign a durable reset ID. Journal the affected nodes and archive destinations before moving files. Under each node, preserve the prior attempt’s manifests, outputs, agent turns, work folder and any repair cursor or pending patch. Keep older archives intact. Use the reset ID to distinguish successive resets even if an attempt counter repeats.
- In one SQLite commit, mark affected nodes `PENDING`, invalidate their current outputs and recorded ports, and persist the selected roots’ cache bypass. Supersede old checkpoint occurrences and retain their answers in decision history. Remove their active replay values. A re-asked checkpoint keeps its SDK key and receives a fresh occurrence ID. Reject submissions to the old occurrence.
- Reopen approvals in affected stages. For input gates, persist the affected field set, clear those effective values and their provenance, and keep unaffected values. Previously answered fields feeding affected nodes must be offered again, including fields with defaults. Preserve unrelated open requests and their fields.
- Append one typed `node_reset` decision for the reset ID. Leave the run idle and explicitly resumable under the same ID, including after `SUCCESS`. Clear obsolete terminal and cancel state. Reconcile an interrupted reset before exposing mixed state or starting execution.

**Pass** — Interrupt after the first archive move, after all moves, and after SQLite commit. Restart and retry the same operation. Each prior attempt has one archive, the reset has one decision, and no active result or agent session points into the archived attempt.

### 4. Resume and retain artifacts

- [x] In the [scheduler](packages/plynx/src/plynx/engine/scheduler.py), honor the durable bypass for a selected root’s next execution, including checkpoint interruptions within that execution. Keep downstream cache lookup and early cutoff. Restore stage gates from current occurrences. Deduplicate notifications by occurrence so the UI receives the second answer or approval.
- Reset agents begin with clean work files and fresh provider sessions. An unaffected completed branch keeps its result. For affected stage validators, apply their configured trigger mode to the new results. Prevent old repair state from suppressing validation or reapplying a patch.
- Extend the manifest reader shared by [cleanup](packages/plynx/src/plynx/cas/clean.py) and [budget eviction](packages/plynx/src/plynx/cas/budget.py) to mark input and result hashes in retained attempt archives. Keep file and directory-entry blobs reachable throughout the archive move. Manifests can share a hash across attempts and runs.

**Pass** — Reset a successful agent with a prior checkpoint and a warm cache. Resume explicitly, observe a fresh question and provider session, and verify an unchanged consumer gets a cache hit. With the archive as the sole reference, read the old output bytes after cleanup and after forced budget eviction. Remove the last reference and verify cleanup can reclaim the blob.

### 5. Expose CLI, API and UI

- [x] Expose `plynx reset <run> <node>...`, with preview and apply operations under `/runs/{id}/reset`. Have the CLI call the same engine service as the API. Carry the observed plan identifier from preview to apply. Return the reset receipt and resulting run state. Keep resume a separate action.
- In the run inspector, select a node and click **Reset Operation** in the top toolbar. Display the affected nodes and confirm reset. If the plan contains external writes, show a separate confirmation listing those operations and explaining that rerunning can repeat the write. Require that acknowledgement on the server too. Canceling either prompt must leave files and decisions intact.
- Display the reset decision and refresh node, gate and output state. A stale preview or a busy run should leave the user able to refresh and preview again. Regenerate [UI API types](ui/src/api/types.gen.ts) after the API models change.

**Pass** — Exercise preview, decline, confirm, and explicit resume through both CLI and UI. A direct API caller cannot bypass write acknowledgement. An already-open inspector sees the reset and rejects an obsolete checkpoint submission.

### 6. Verify and ship reset

- [x] Extend the relevant [tests](tests/) for resume, checkpoints, stage gates, agents, cache hits, cleanup, budget eviction, server and UI. Exercise all four eligible run statuses, multiple roots, an old run created before the change, stale confirmations and the crash points above.
- Update [architecture](docs/ARCHITECTURE.md), protocol and [agent guide](docs/AGENT_GUIDE.md) for the reset exception to within-run immutability, archive layout, decision history and interfaces. Verify SQLite migration from the current schema. Run the backend and UI checks in `AGENTS.md`.

**Pass** — Demonstrate the same run ID before and after reset, a changed answer, a readable prior output, an independent branch preserved, and exactly one reset decision. Phase 1 can ship here.

The CLI at `dcb1a11` created schema 4 run `20261212_041958_06cca7`. After migration to schema 6, resetting `pick write` produced decision 2. Explicit resume changed the answer from `amber` to `indigo`. The archived file still contained `amber` after cleanup and budget eviction. The independent `keep` node retained its result and execution times. Repeat the CLI acceptance case with `uv run pytest tests/test_resume.py::test_cli_reset_changes_answer_and_reuses_unchanged_consumer`. The browser cases run from `ui/` with `npm run test:e2e -- reset.spec.ts` against the built UI.

## Phase 2 · Duplicate an idle run

### 7. Create an independent copy

- [x] Acquire a consistent idle source using the phase 1 claim. Create a new run with nullable `parent_run_id` lineage. Copy the effective snapshot, accepted patches, layout, effective inputs and provenance, completed results, and the state required to resume at the source pause. Migrate existing runs with empty lineage. Stage the copy and publish it only when its files and database records agree.
- Give child checkpoint and gate occurrences fresh IDs. Remap their active records, preserve effective answers, start a fresh event log and make “duplicated from” the first child decision. Leave completed work folders with the parent. Child manifests independently reference shared blobs by hash.
- Preserve the pending agent question and the replay context needed to consume its answer. Strip provider session IDs from replayable child state, including prior turns read by the SDK. The first live child turn starts a fresh provider session. Provider-native conversation forking is deferred.
- Keep inherited patches visible and preserve the engine’s patch-budget rules. The child contributes zero inherited drift at creation. [Drift telemetry](packages/plynx/src/plynx/store/telemetry.py) currently derives signatures from snapshots. Distinguish inherited signatures from new child edits when computing alerts. Completed writes are inherited results. Duplication executes no operations.

**Pass** — Duplicate a paused, patched run with a completed write and an agent awaiting input. Verify fresh child occurrences, an independent event log, zero inherited drift and readable completed output. An interrupted copy leaves either one complete child or no visible child. The parent remains resumable.

Run `uv run pytest tests/test_run_duplication.py` to reproduce checkpoint 7. The patched source appends one external write and pauses on its second agent question. Both copies retain the first answer and the receipt blob. Duplication executes zero operations. Child and parent resume with different second answers. Process exits after staging or directory rename leave no child after recovery. An exit after SQLite commit leaves one complete child.

### 8. Verify and ship duplication

- [x] Expose `plynx duplicate <run>` and a **Duplicate run** action in the top toolbar. Print the child ID in the CLI and open the child in the inspector. Reuse phase 1 reset inside the child when the user wants to change earlier answers.
- Test the full fork workflow with the checkpoint 7 fixture. Answer differently in the child, inspect both histories, and assert a fake provider never receives the parent session ID from the child. Remove the source in a disposable fixture and verify the child’s shared outputs survive cleanup.
- Update the protocol, CLI and user documentation, regenerate changed API types, and run the repository checks.

**Pass** — Both runs resume independently. The child records its parent and its own decisions. The parent retains its original answers and results, and duplication leaves the external write count unchanged.

Run `uv run pytest tests/test_run_duplication.py::test_cli_duplicate_reset_resume_and_clean` to reproduce the CLI acceptance case. The child resets `ask` and finishes with `blue small`. The parent keeps its earlier `red` answer and finishes with `red large`. The provider log shows separate sessions, the external write count stays at one, and the child’s receipt survives source removal during cleanup. Run the browser acceptance cases with `npm run test:e2e -- duplicate.spec.ts` from `ui/` against the built UI.
