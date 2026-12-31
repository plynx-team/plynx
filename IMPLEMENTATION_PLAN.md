# PLynx implementation plan

Work order and instructions for the `todo` tickets as of 2026-12-30. Written for agents that have not seen the earlier discussion. Checked against PLynx `v2.5.0` (`fa932e8`) and `plynx-workspace` branch `trip_triage` (`bdbe9a6`).

The tickets are copied at the end of this file. A ticket says **what** to build and holds the acceptance criteria. The stages say **in what order**, **where in the code**, and **what goes wrong**. If they disagree, stop and ask.

Tick a box only after you verified it. This file is temporary. The owner removes it before the branch is merged.

## Order

| Stage | Ticket | Work | Repository | Needs |
|---|---|---|---|---|
| 0 | [IRE-1](#ticket-ire-1) | Verify the finished pack | `plynx-workspace` | - |
| 1 | [BUG-ENG-2](#ticket-bug-eng-2) | Match agent turns by request | `plynx` | - |
| 2 | [BUG-ENG-3](#ticket-bug-eng-3) | Reset keeps inputs, empty URI presets | `plynx` | - |
| 3 | [FEAT-ENG-14](#ticket-feat-eng-14) | Progress: SDK, engine, server, docs | `plynx` | - |
| 4 | FEAT-ENG-14 | Progress: UI | `plynx` | 3 |
| 5 | [FEAT-ENG-15](#ticket-feat-eng-15) | Saved items: hash, SDK, engine | `plynx` | 1, 3, decision D1 |
| 6 | FEAT-ENG-15 | Saved items: cleanup and size | `plynx` | 5 |
| 7 | FEAT-ENG-15 | Saved items: Retry, count, docs | `plynx` | 4, 6 |
| 8 | 14, 15 | Prove it in a scratch pack | `plynx` | 1-7 |
| 9 | all | Independent review, then the full test suite | `plynx` | 8 |

`plynx-workspace` gets no changes. See [Later](#later-not-in-this-plan).

Run the stages in order. They share one checkout.

`FEAT-ENG-14` comes before `FEAT-ENG-15`. It is smaller, and 15 reuses its per-node file and UI slot.

## Decisions

| ID | Question | Answer |
|---|---|---|
| D1 | The ticket does not define the Python functions pack authors call to save items. Is the proposal in Stage 5 right? | Yes, approved (Ivan Khomyakov, 2026-12-30) |
| D2 | Does a changed stage context make a validator ask the agent again? | Yes (Ivan Khomyakov, 2026-12-30) |
| D3 | Does a reset change inputs? | No (Ivan Khomyakov, 2026-12-30). See `BUG-ENG-3` |
| D4 | Does this plan change `trip_triage`? | No (Ivan Khomyakov, 2026-12-30). A newer version is on another computer and is debugged separately |
| D5 | When does the full test suite run? | Once, in Stage 9. Earlier stages run the tests that their change can break (Ivan Khomyakov, 2026-12-30) |

Saving a draft in the UI already fails on any validation error. The new URI errors follow the same rule.

## Rules for every stage

1. Read this section, your stage, its ticket below, and `AGENTS.md` in the target repository if it has one. Skip the other stages.
2. In `plynx`, all stages use the branch `plan/todo-tickets`, one after another. Make one local commit per stage, after its checks pass. Tick your boxes in this file in the same commit. **Do not push, merge, tag, switch branches or open a PR.** Never stage `.bb/`.
3. Find code by symbol name. Line numbers move.
4. Write the failing test first, then the fix.
5. Do only your stage. Note other problems in your report.
6. **Stop and ask** if a step contradicts the code, needs a new dependency, changes a cache key, or needs a decision not written down.
7. `plynx-sdk` uses the standard library only. Support Linux, macOS and Windows.
8. Update `docs/PROTOCOL.md`, the other matching docs and `CHANGELOG.md` (`## [Unreleased]`) in the same commit.
9. Never touch real media, a real Obsidian vault or paid AI providers. Use `tmp_path` and the `mock` provider.
10. Do not delete folders you did not create.
11. Do not change anything in `~/workspace/plynx-workspace`.

### Checks

**Stages 2-8 do not run the full suite. Stage 9 runs it once.** This replaces "Verification (Before Every Commit)" in `AGENTS.md` for this branch (D5). It does not allow skipping a test that your change can break.

| When | Run |
|---|---|
| While you work | Only the tests you are working on |
| Once before the commit, stages 2-8 | Static checks, the **quick set**, and the **related tests** |
| Stage changed `ui/` or `types.gen.ts` | Also the UI checks |
| Stage changed packaging or `builtin_packs/` | Also `tests/test_wheel.py` |
| Stage 9 | Everything |

**Related tests** are the files listed in your stage, plus every test file that uses something you changed. Find them with `grep -lE 'name1|name2' tests/test_*.py tests/e2e/test_*.py`. Search for changed functions, CLI commands, API routes, event names and file names. If you change behavior that users see, also search for the old behavior. If you are not sure about a file, run it.

If a test fails, fix it and run **that test**, then its file. Do not repeat the whole set. Do not repeat a check that passed if nothing it covers has changed since.

**Time limits.** Always start tests with `run_tests`. It stops a group that hangs and prints where it hung. Read each group's log as soon as that group ends. Do not wait for the others. After a timeout, look for the cause. Do not just start it again.

**Keep test files outside `/tmp`.** `/tmp/.plynx` exists on this machine. PLynx finds it and uses `/tmp` as the workspace, which breaks 24 tests that are fine. `run_tests` handles this. The commands are for `bash`.

```bash
cd ~/workspace/plynx
run_tests() {  # run_tests LIMIT FILE...   three groups at once, each stopped after LIMIT
  local limit=$1 i=0 f; shift
  local A=() B=() C=()
  mkdir -p ~/.cache/plynx-tests; OUT=$(mktemp -d ~/.cache/plynx-tests/XXXX); echo "Logs: $OUT"
  for f in "$@"; do
    case $f in tests/test_server.py|tests/test_wheel.py) A+=("$f"); continue;; esac  # keep together
    case $((i%5)) in 0|3) B+=("$f");; 1|4) C+=("$f");; 2) A+=("$f");; esac; i=$((i+1))
  done
  group() {
    local n=$1; shift; [ $# -gt 0 ] || return 0
    timeout -k 10 "$limit" uv run pytest -q -p no:cacheprovider -o faulthandler_timeout=240 \
      --durations=5 --basetemp="$OUT/t$n" "$@" > "$OUT/$n.log" 2>&1
    echo "$n exit $? (124 = time limit)"; grep -E '^(FAILED|ERROR)|(passed|failed).* in ' "$OUT/$n.log"
  }
  group A "${A[@]}" & group B "${B[@]}" & group C "${C[@]}" & wait
}

# Stages 2-8, once before the commit. The quick set takes about 1 minute.
QUICK="tests/e2e/test_skeleton.py tests/test_docs_snippets.py tests/test_scheduler.py tests/test_protocol.py
  tests/test_stage_declarations.py tests/test_models.py tests/test_gen_ts_types.py tests/test_cache_key.py
  tests/test_cache_hits.py"
RELATED="tests/test_x.py tests/test_y.py"        # your list
run_tests 9m $(printf '%s\n' $QUICK $RELATED | awk '!seen[$0]++')

# Stage 9 only. About 8 minutes on the 4-core Raspberry Pi, so run it in the background.
run_tests 15m tests/e2e/test_*.py $(ls -S tests/test_*.py)

# Static checks, every stage, about 1 minute
uv run ruff check && uv run ruff format --check && uv run mypy
uv run python scripts/gen_ts_types.py --check

# UI checks, after the Python tests, not beside them
(cd ui && npm run lint && npm run typecheck && timeout 10m npm test)
```

Two UI tests (`GraphView`, `WorkflowEditor`) time out when the machine is busy. Re-run a failed test alone before you call it broken. A sandbox that blocks writes also causes `unable to open database file` and `EROFS`.

### Report

End with: branch and commit, each acceptance criterion with the test that proves it, check results, the related test files you chose, anything skipped, and open questions. Do not mark a criterion done without a test or an observed result.

---

## Stage 0: Verify IRE-1

Repository: `~/workspace/plynx-workspace`. Stay on `trip_triage`. **Change no code.**

All checklist items in `plynx-workspace/plynx_trip_triage_spec.md` are ticked and every stage is committed, but the ticket is still open. On 2026-12-30 `plynx validate` reported no warnings and all 49 pack tests passed.

- [x] Run `.venv/bin/plynx validate workflows/trip_media_triage.yaml`. Expect `OK` and no warnings.
- [x] In `custom_packs/trip_triage`, run `.venv/bin/pytest -q -p no:cacheprovider --basetemp="$(mktemp -d ~/.cache/plynx-tests/XXXX)"` (create the parent folder first).
- [x] For each acceptance criterion in the ticket, name the test that proves it: no source file changes, no raw media in `.plynx/cache/blobs/`, and card positions kept on re-export.
- [x] Report any criterion without a test. Do not write one.

Verified on 2026-12-30 at `bdbe9a6`: validate `OK` without warnings, 49 tests passed. Gaps (no test):

- No test compares the source folder before and after a run.
- No test checks that raw media stay out of `.plynx/cache/blobs/`. A one-off hash check of the end-to-end test's temporary workspace found none of its 5 source files among 18 blobs.

**Done when** each criterion has evidence or is listed as a gap. Ivan then decides whether to close it. The Ireland footage itself is `IRE-2`.

---

## Stage 1: BUG-ENG-2, match agent turns by request

**Files:** `packages/plynx-sdk/src/plynx_sdk/agent.py` (`agent_turn`, `run_agent`), `protocol.py` (`AgentTurnRecord`), `packages/plynx/src/plynx/api_models.py` (`AgentTurnModel`), `cas/materialize.py`, `engine/executor.py`, `engine/scheduler.py`, `engine/runner.py`. **Tests:** `tests/test_sdk_agent_op.py`, `tests/test_engine_agent_op.py`, `tests/test_engine_stage_validator.py`, `tests/test_run_duplication.py`.

### Steps

- [x] **Record.** Add optional `fingerprint: str | None = None` to `AgentTurnRecord` and `AgentTurnModel`. Omit it from JSON when it is `None`. Both reject unknown keys, so update `from_dict`, `to_dict` and `validate`. Regenerate the TypeScript types.
- [x] **Fingerprint.** SHA-256 of canonical JSON with: prompt text (including `prompt_file` content), task inputs, generated output schema, provider and model set on the operation itself, and the earlier questions and answers of this conversation. Compute it before looking up a turn.
- [x] **Paths.** Before hashing, replace the absolute node directory with a fixed marker in the prompt, in `Path` values and in nested strings. For a `Path` to an input file, hash its content too.
- [x] **Stage context (validators only).** Add a hash of the stable parts of `stage_context.json`: `mode`, `allow_graph_edits`, `completed_output_refs`, `workflow_snapshot_yaml`, and for each node its `op`, `status`, `error`, `warnings` and `outputs`. Leave out `run_id`, `attempt`, `cache_hit`, log tails, `packs` and `registered_ops`. Replace absolute run paths, as above.
- [x] **Own provider and model.** The SDK cannot see where a value came from, because `materialize_inputs` overwrites `provider` and `model` with the resolved values. In the engine, take the node's own binding or its `--set` value, ignoring `default` and empty strings. Pass it to the child as an environment variable, `PLYNX_AGENT_OWN_CONFIG`, holding JSON. Add a field to `ExecutionRequest` for this. Do not add it to `inputs.json`: older SDKs reject unknown keys there. If the variable is missing, use the resolved provider and model. Also include a provider or model that the operation's code passes itself, when it differs from its input.
- [x] **Lookup.** Search recorded turns from the start index given to `agent_context`. Skip turns that are `failed`, have no fingerprint, or were already used in this attempt. Prefer the turn at the current position, then the first match.
- [x] **Append.** If there is no match, call the provider and append with `turn_index = len(manifest.turns)`. Never remove or reorder turns. The manifest requires `turn_index` to equal the position.
- [x] **Counter.** Remove the "Cannot execute agent turn N" error. An error before recording must not affect later turns.
- [x] **Conversation.** `run_agent` saves answers at `manifest.turns[turn_idx]`. Use `turn.turn_index` of the returned record instead. Build "Prior questions and answers" from the turns of this conversation, not from the end of the list.
- [x] **Session.** Pass `resume_session_id` only when the earlier turn used the same provider.

### Traps

- **Repair loop.** After a graph patch, the engine sets `next_turn = len(turns)` in `repair_replay.json`, so the validator asks again. If the lookup goes below that start index, it replays the old patch forever.
- **Same request twice.** An operation may ask the same thing twice to get two answers. The "already used" rule keeps them separate.
- **Duplicated runs** have another run ID and path, and `session_id` is cleared. They must still match.
- Do not change the node cache key.

### Tests to add

One per acceptance criterion, plus: a validator that patches, runs again and makes a new call; the same prompt twice in one attempt; a validator retried with the same and with a changed stage result; a provider changed in `plynx.yaml` (replays) and on the operation's input (calls again).

**Done when** all criteria in the ticket pass and `docs/PROTOCOL.md` (`agent_turns.json`) describes the new rules.

---

## Stage 2: BUG-ENG-3, reset keeps inputs, empty URI presets

**Files:** `engine/reset.py` (`_reset_inputs`, `plan_reset`), `store/node_reset.py` (`commit_state`), `workflow/validator.py`, `local_uri.py`, `server/routes/runs.py`, all under `packages/plynx/src/plynx/`. **Tests:** `tests/test_reset_plan.py`, `tests/test_node_reset.py`, `tests/test_run_reset.py`, `tests/test_reset_interfaces.py`, `tests/test_validator.py`, `tests/test_local_uri_inputs.py`, `tests/test_stage_inputs.py`.

### Steps: reset

- [x] **Keep values.** In `commit_state`, stop removing keys from `run_inputs_json` and `input_sources_json`. Edits still overwrite their own keys. Keep `cleared_inputs` in the receipt so old runs load. New resets leave it empty.
- [x] **Plan.** In `plan_reset`, `cleared` is no longer needed. For each field in a stage's authored `inputs`, use the saved value. If it is valid, keep it. If it is invalid, add the field to `stage_input_fields` and do not fail.
- [x] **No saved value.** Skip `field_error` on the YAML preset of an authored stage field. Do not queue a stage that was never reached: it asks as usual.
- [x] **Still reject** an invalid preset or saved value on a field that no stage lists, and an invalid edit.
- [x] **Gates.** Retire an approved input gate only if the stage has queued fields. Leave the others approved, so resume does not ask. Approval gates and checkpoints behave as before.

### Steps: validator

- [x] **Format check.** Add a function in `local_uri.py` that checks only the text: not empty, scheme is `file` or absent, a valid `file://` address, no relative drive path, no network share. Call it from `resolve_local_uri` so the rules exist once. It must not touch the disk or expand `~`.
- [x] **Validator.** Apply the ticket's table to `FileUri` and `DirectoryUri` ports (`port.uri_kind`), for nodes and for stage validators. `null` on a nullable port stays valid.
- [x] **Warning.** In `_check_unbound_inputs`, skip URI ports that a stage lists.
- [x] **API launch.** In `runs.py`, pass `run_inputs=body.inputs` to `validate_workflow`. The CLI already does.

### Traps

- **Existing tests expect the old behavior**, for example `cleared_inputs == {...}` in `test_node_reset.py` and `test_reset_interfaces.py`. Change only the tests that describe clearing or asking again, and list each one in the report.
- `tests/test_video_review.py::test_scoped_renewable_grants_byte_ranges_expiry_and_retention` also expects it: it resets `prepare`, then gives `prepare.video=clip_b.webm` on resume. Give the new video as an edit in the reset instead. Keep the rest of the test.
- `v2.5.0` lets a reset continue after a saved stage file was deleted. This must still work, now by asking for that one field.
- The stage may be waiting on an open input form during the reset. Keep the form and its frozen fields.
- An interrupted reset is finished later from its journal. Test recovery with the new rule.
- `resolve_local_uri` fails when the path does not exist. Do not use it in the validator.
- `trip_media_triage.yaml` in `plynx-workspace` has two empty presets on listed fields. A workflow like it must still launch, now with two warnings. Test this with a small workflow of your own.
- `docs/PROTOCOL.md` and `docs/ARCHITECTURE.md` describe the clearing under "Node reset" and "Reset recovery". Update both.

### Tests to add

One per criterion and one per table row. Cover a later stage that finished and one that was never reached, `review` and `missing` modes, resets with and without edits, and an existing run whose snapshot is not edited.

**Done when** all criteria pass, and this works: finish a two-stage run with an empty folder preset, reset a Stage 1 operation, resume, and Stage 2 uses the same folder without asking.

---

## Stage 3: FEAT-ENG-14, progress in SDK, engine and server

**Files:** new `plynx_sdk/progress.py`, `plynx_sdk/log_mux.py`, `protocol.py`, `__init__.py`; `engine/runner.py`, `store/duplication.py`, `api_models.py`, `server/routes/runs.py`. **Tests:** new `tests/test_progress.py`, plus `tests/test_harness.py`, `tests/test_local_executor.py`, `tests/test_server.py`, `tests/test_run_duplication.py`, `tests/test_node_reset.py`.

### Steps

- [x] **SDK.** Implement `progress` with the parameters in the ticket. Keep one shared state behind a lock. The outermost open bar is the one reported. Do not use a `ContextVar`.
- [x] **Rate.** At most 2 frames per second. Send the first one at once. If updates are waiting, a daemon thread or timer sends the latest count, so it appears even when the next item is slow. Check the clock cheaply on each update.
- [x] **Log lines.** Plain lines on **stdout** at the start, at most every 30 seconds, and at the end. Do not use stderr: the engine reads the failure message from the end of `stderr.log`.
- [x] **Support flag.** Add `PLYNX_PROGRESS=1`, set by the runner next to `PLYNX_LOG_MUX`. Without it, write only log lines. Remove it in `run_in_scratch`, as is done for the log variable.
- [x] **Frame.** Add a `progress` frame to the mux with JSON: `desc`, `n`, `total`, `unit`, `postfix`, `started_at`, `updated_at`.
- [x] **Runner.** Read the frame and write `nodes/<node_id>/progress.json` atomically. Do not write it to any log. Ignore an invalid frame. Add `progress.json` to the stale files removed at the start of `run`.
- [x] **Duplication.** Add it to the names copied for unfinished nodes in `_stage_node`. Reset already archives every file in the node directory.
- [x] **API.** Add a `NodeProgress` model, an optional `progress` on `NodeRunState`, and a `node_progress` event. Fill `progress` when the server returns one run, not in `RunStore.get_run_state`: the scheduler calls that often and the reset plan hashes its result.
- [x] **SSE.** Send `node_progress` from the tailer when the file changes, without a sequence number, like `node_log`. Send the last state when the run ends.
- [x] **Docs.** Update `docs/AGENT_GUIDE.md` (pack section), `docs/guides/author_pack.md` and `docs/PROTOCOL.md` with the ticket's rules.

### Traps

- `_MUX_FRAME_RE` and `_MAX_MUX_HEADER_LEN` in `runner.py` list the known frames. `progress` is longer than `stderr`. If you update only the first, frames split at a chunk edge show up as text.
- `CombinedLogSource` is for log entries. Do not add progress to it.
- An exception inside the loop must leave the bar at its last count and keep the original error.
- Two bars in sequence replace each other. A bar that is never closed must not block later ones forever.

### Tests to add

The SDK, engine and server criteria. Include 1 million items (frame count and time), a slow last item, 8 worker threads, nested bars, a frame split between two chunks, and an engine without the flag.

**Done when** those criteria pass and `git diff` shows no change to the cache key code.

---

## Stage 4: FEAT-ENG-14, progress in the UI

**Files:** `ui/src/api/reducer.ts`, `api/runSnapshot.ts`, `stepper/NodeRow.tsx`, `graph/WorkflowNode.tsx`, `index.css`, one new shared component. Read `docs/UI_STYLE.md` first. **Tests:** `reducer.test.ts`, `StepperView.test.tsx`, `GraphView.test.tsx`.

### Steps

- [x] Handle `node_progress` in the reducer, and return `false` for it in `needsRunSnapshot`.
- [x] Build one component used by both views. Implement every row of the ticket's display table.
- [x] Graph card: 3px bar on the bottom edge of `.flow-node-header`. Stepper: 4px bar under the operation name.
- [x] Use the colors, 0.3 second motion, `prefers-reduced-motion` and `role="progressbar"` rules from the ticket. For an unknown total, leave out `aria-valuenow`.
- [x] Take elapsed time from `progress.started_at`. Use one timer per view, only while something runs. Show "last update" after 60 seconds without one.

### Traps

- The `node_status` case in the reducer builds a new node object field by field. It drops `progress` unless you copy it. Keep it for the same attempt and clear it when a new attempt starts.
- `NodeRow` is sometimes a `<button>`. Put only inline elements (`span`) inside.
- A finished node can still have `progress.json`. Decide by status, and show no bar for success, waiting or a cache hit.
- "Overall Progress" stays green.

### Check by eye

Build the UI. Run a small test pack in a scratch workspace outside `/tmp` with a known total, an unknown total, a failure and a cancel. Take screenshots of Graph and Stepper in Day and Night themes, and after a reload.

**Done when** all UI criteria pass and the screenshots are in the report.

---

## Stage 5: FEAT-ENG-15, saved items core

### API (D1, approved)

These are Python functions used inside an operation. The progress bar has its own function, `progress`. **Retry** is a UI button and needs no code in the operation.

```python
from plynx_sdk import saved_items

items = saved_items(total=len(videos))
for video in videos:
    key = items.key(content_id(video), prompt_version, settings)  # JSON-like parts, hashed
    if key in items:
        results.append(items.load_json(key))
        continue
    results.append(items.save_json(key, review(video)))  # returns the saved value

items.save_file(key, path)  # keep a finished file
items.load_file(key, dest)  # hardlink it into the outputs, or copy
```

**Files:** new `plynx_sdk/saved_items.py`; `cas/cache_key.py`, `cas/materialize.py`, `engine/scheduler.py`, `engine/runner.py`, `store/node_reset.py`, `engine/reset.py`. **Tests:** new `tests/test_saved_items.py`, plus `tests/test_cache_key.py`, `tests/test_resume.py`, `tests/test_run_reset.py`, `tests/test_cancel.py`.

### Steps

- [x] **Items hash.** Compute it beside the cache key from the same parts, with two differences: no checkpoint answers, and the operation's own provider and model (from Stage 1) instead of the resolved ones. Do not change `compute_cache_key`. Add a test that pins its current output.
- [x] **Folder.** `.plynx/cache/items/<items_hash>/`. Pass the path to the child in `PLYNX_ITEMS_DIR`. **The helper** creates it on first use, so other operations create nothing.
- [x] **Pointer.** On first use the helper writes `nodes/<node_id>/items.json` with the folder, hash, hash parts, `total` and `done`. The engine, cleanup and UI use this file. The engine passes the hash parts.
- [x] **Safe writes.** Write to a temporary name in the same folder, flush, then `os.replace`. Only final names count as finished. Remove leftover temporary files when the folder is opened. Save the resolved provider and model with each item.
- [x] **Outside PLynx** (no variable set), use a temporary folder so unit tests of packs work.
- [x] **Two runs, same hash.** The helper takes a non-blocking file lock and holds it until the process exits. It also writes the owner (`run_id`, `node_id`). If the lock is taken, use `nodes/<node_id>/items/` instead. A **waiting** node has no process and no lock, so the engine must also check the owner's status and give the second run the private folder.
- [x] **Reset.** For selected roots only, move the folder into `nodes/<node_id>/attempts/<reset_id>/`. Downstream nodes keep theirs. Do it in the journaled reset so a crash can be recovered. If another active node owns the folder, leave it and use a private one.
- [x] **`run --no-cache`.** Empty the folder once, when a new run first starts the node.
- [x] **Log.** When the hash differs from the one in the old `items.json`, write one line that names what changed: code, dependencies, or which input.

### Traps

- **`plynx resume` turns `no_cache` on by itself.** It passes `no_cache=None`, and the scheduler changes that to `True`. If you empty the folder whenever `no_cache` is set, every retry loses its items. Do it only for a new run.
- **`bypass_cache` stays set until the node succeeds.** A retry after a reset still has it. Do not empty the folder because of it.
- `file://` inputs are hashed by path only. That is agreed. Do not hash their content.
- A file saved by hardlink shares its data with the output. PLynx makes outputs read-only. Never edit a saved file in place.

### Tests to add

Every row of the action table. A failure and a cancel at item 100 of 400, for JSON and binary files. A process killed during a save. Two runs at once, and one while the other waits for an answer. Use small files and no real delays.

**Done when** these pass and an operation that does not use the helper leaves the same files as before.

---

## Stage 6: FEAT-ENG-15, cleanup and size

**This code deletes user data. Test what it must keep before what it must delete.**

**Files:** `cas/clean.py`, `cas/budget.py`, `engine/scheduler.py`, `cli/__init__.py` (`clean_cmd`), `api_models.py` and the `/clean` route. **Tests:** `tests/test_clean.py`, `tests/test_cache_budget.py`, `tests/test_saved_items.py`.

### Steps

- [x] **After success.** Delete the folder after the result is saved in the node cache. Keep it if `done < total` (the user accepted a partial result) or if the operation is not cacheable.
- [x] **Abandoned.** Delete folders unused for 14 days, at the end of a run and in `plynx clean`. Saving, loading or opening counts as use. `clean --days` applies here too.
- [x] **Never delete** a folder that is locked, or whose owner is running, building or waiting. Check again just before deleting, while holding the lock.
- [x] **Size.** Count items in `cache.max_size`. Count hardlinked data once, by device and inode. Remove unused blobs first, then the oldest unused items folders.
- [x] **Report.** Show the number of item folders and the space really freed in `clean`, `clean --dry-run` and the API. A blob with another hardlink frees nothing.

### Traps

- `enforce_cache_budget` returns early when no limit is set. The 14-day rule must run anyway.
- `safe_rmtree` handles read-only files. Use it.
- Windows cannot delete an open file. Skip it and try next time.
- On Windows, or where links are not supported, files are copied. The count must still be right.

**Done when** the storage criteria pass and `--dry-run` lists exactly what the next real run deletes.

---

## Stage 7: FEAT-ENG-15, Retry, count and guide

**Files:** `ui/src/components/OperationReset.tsx`, `RunDetail.tsx`, `ui/src/graph/WorkflowEditor.tsx`, the Stage 4 component, `api_models.py`, `server/routes/runs.py`, `docs/`.

- [x] Show **Retry** on `FAILED` and `CANCELED` runs. Keep **Resume Run** for paused runs. Both call `resumeRun`. Add no status and no endpoint.
- [x] Return the count from `items.json` on the node, filled in where Stage 3 fills `progress`. Show "100 of 400 done" only when it exists.
- [x] When a progress bar is also shown, do not repeat the count. Show it on failed and canceled nodes.
- [x] Add the ticket's "Guidance for operation authors" and "Responsibilities" to the pack guide and `plynx agent-guide --section pack`, with one short example that uses `saved_items` and `progress(initial=...)` together.
- [x] Test the button for each run status, and unsaved reset edits followed by Retry.

**Done when** the UI and guide criteria pass, with screenshots in both themes.

---

## Stage 8: FEAT-ENG-14 and 15, prove it in a scratch pack

**Files:** a scratch workspace under `~/.cache/plynx-tests/`, not committed. Change `packages/` or `ui/` only to fix a bug you find, with a test.

The pack has one operation that makes 400 small image files, uses `progress(initial=...)` and `saved_items` together, and can be told to fail at an item. Use no real delays except a short one where you need time to cancel.

- [x] **Fail and retry.** Fail at item 100, then retry. Count the items made: only the missing ones.
- [x] **Cancel and retry.** Cancel partway, then retry. Same check.
- [x] **Succeed.** The items folder is gone, the outputs are complete, and `du` shows that disk space is used once.
- [x] **Reset.** Reset the operation and resume. It starts over, and other nodes keep their saved items.
- [x] **Agent calls.** Add a second operation that makes one agent call per item with the `mock` provider. Fail partway and retry. The provider is called only for missing items, and each item gets its own answer.
- [x] **Evidence.** Go through every acceptance criterion of the four PLynx tickets and name the test or result that proves it. Add a missing test if it is small. List the rest as open.

**Done when** every criterion has evidence or is listed as open.

Verified on 2026-12-30 in `~/.cache/plynx-tests/stage8.9yHW` (400 items, `mock` provider). One bug was fixed: a pack without `uv.lock` got the file from the first environment build, after the items hash, so the first retry redid every item (`test_a_lock_file_made_by_the_first_environment_build_keeps_items`).

| Scenario | Observed result |
|---|---|
| Fail at item 100, retry (files) | 100 items kept, 400 made in total, none twice, items folder gone |
| Cancel at item 100, retry (files and JSON) | `CANCELED`, count and bar 100 of 400, then only the missing 300 |
| Succeed | No items folder. 400 images are 400 inodes, each shared by the blob and two `workdir/` paths |
| Reset one of two failed operations, resume | The reset one made all 400 again. The other kept 100 and made 299 of 399 |
| One agent call per item, fail at item 100, retry | 401 calls: the failed one twice, every other once. Each item has its own answer |

#### Evidence

Test files are in `tests/`, UI tests in `ui/src/`. UI tests were last run in stages 4 and 7. "Scratch" is the table above.

**BUG-ENG-2**

| Criterion | Proof |
|---|---|
| Changed item list never returns another answer | `test_sdk_agent_op.py::test_turns_replay_only_for_the_same_request`, `test_engine_agent_op.py::test_resume_matches_turns_by_request` |
| `failed` turn is asked again | `test_sdk_agent_op.py::test_failed_turn_is_asked_again` |
| Caught provider error does not break later turns | `test_sdk_agent_op.py::test_caught_provider_error_keeps_later_turns_working` |
| Unchanged resume, checkpoint restart, duplicate replay | `test_sdk_agent_op.py::test_zero_token_replay_across_exit_10_restarts_in_harness`, `test_engine_agent_op.py::test_e2e_agent_op_checkpoint_replay_cache_invalidation_and_rest`, `test_run_duplication.py::test_duplicate_paused_agent` |
| Remaining items replay after removing one | `test_engine_agent_op.py::test_resume_matches_turns_by_request` |
| Validator asks again only when the stage changed | `test_engine_stage_validator.py::test_validator_asks_again_only_when_the_stage_changed` |
| Turns without a fingerprint | `test_sdk_agent_op.py::test_turn_without_fingerprint_is_kept_but_not_replayed` |

**BUG-ENG-3**

| Criterion | Proof |
|---|---|
| Upstream reset works with an empty preset | `test_reset_interfaces.py::test_api_resets_upstream_of_an_empty_preset_on_a_stage_field`, `test_reset_keeps_inputs.py::test_reset_after_finish_keeps_inputs_and_does_not_ask`, `::test_later_stage_that_was_never_reached_asks_and_rejects_empty` |
| Saved inputs and sources unchanged, no question | `test_reset_keeps_inputs.py::test_reset_after_finish_keeps_inputs_and_does_not_ask` |
| Deleted folder: only that field is asked | `test_reset_keeps_inputs.py::test_deleted_folder_is_asked_again_and_nothing_else`, `test_reset_interfaces.py::test_reset_can_reopen_a_missing_saved_file` |
| Unreached stage asks and rejects an empty value | `test_reset_keeps_inputs.py::test_later_stage_that_was_never_reached_asks_and_rejects_empty` |
| Ask-for-missing runs, no empty URI | `test_reset_keeps_inputs.py::test_later_stage_that_was_never_reached_asks_and_rejects_empty`, `::test_reached_stage_asks_for_a_field_without_a_saved_value` |
| Invalid preset on a field no stage asks for | `test_reset_keeps_inputs.py::test_invalid_value_on_a_field_no_stage_asks_for_is_rejected` |
| Validator table, value supplied at launch | `test_validator.py::test_empty_uri_preset`, `::test_malformed_uri_preset`, `::test_omitted_and_null_uri_preset`, `test_local_uri_inputs.py::test_value_supplied_at_launch_replaces_an_empty_preset` |
| Existing runs, snapshot not edited | `test_reset_interfaces.py::test_api_resets_upstream_of_an_empty_preset_on_a_stage_field` |

**FEAT-ENG-14**

| Criterion | Proof |
|---|---|
| Both API forms, live bar, both themes | `test_progress.py::test_iterable_form_reports_start_and_end`, `::test_manual_form_reports_description_and_postfix`, `::test_stream_sends_node_progress_without_storing_it`; screenshots `stage-4/live-*` |
| Display table, also after reload | `StepperView.test.tsx` and `GraphView.test.tsx` progress cases; screenshots `stage-4/*reloaded*`; `test_progress.py::test_run_state_from_the_server_has_progress` |
| Outermost bar, worker threads | `test_progress.py::test_only_the_outermost_bar_is_reported`, `::test_updates_from_worker_threads_are_counted` |
| 1 million items, last count before a slow item | `test_progress.py::test_million_items_is_rate_limited_and_fast`, `::test_last_count_is_sent_while_an_item_is_slow` |
| Log lines | `test_progress.py::test_log_lines_are_at_most_every_30_seconds` |
| No snapshot reload, no `events.jsonl` rows | `reducer.test.ts` "stores progress without asking for a snapshot", `test_progress.py::test_stream_sends_node_progress_without_storing_it` |
| Retry and reset drop the bar, duplicate keeps it | `test_progress.py::test_new_attempt_drops_the_bar_before_the_executor_runs`, `::test_duplicate_keeps_the_bar_and_reset_archives_it` |
| No cache key or result change | `test_progress.py::test_progress_is_not_part_of_the_cache_or_the_result` |
| Engine without progress support | `test_progress.py::test_engine_without_support_gets_only_log_lines` |
| No helper: no files, same look | `test_saved_items.py::test_operations_without_the_helper_leave_the_same_files`, `GraphView.test.tsx` "looks the same as before without progress", `StepperView.test.tsx` "shows nothing when the operation reports no progress" |
| Guides and protocol | `docs/AGENT_GUIDE.md`, `docs/guides/author_pack.md`, `docs/PROTOCOL.md`; `test_docs_snippets.py` |

**FEAT-ENG-15**

| Criterion | Proof |
|---|---|
| Retry after failure or cancel runs only missing items | `test_saved_items.py::test_retry_after_a_failure_runs_only_missing_items`, `::test_retry_after_a_cancel_runs_only_missing_items`, `::test_a_lock_file_made_by_the_first_environment_build_keeps_items`; scratch; `OperationReset.test.tsx` "Retry and Resume Run" |
| Action table | `test_saved_items.py`: `::test_a_new_run_with_the_same_hash_continues_a_failed_one`, `::test_upstream_reset_with_the_same_output_keeps_items`, `::test_changed_input_starts_empty_and_the_log_says_why`, `::test_changed_code_and_dependencies_start_empty_and_the_log_says_why`, `::test_provider_change_elsewhere_keeps_items_and_on_the_input_starts_over`, `::test_reset_of_the_node_starts_over_and_a_later_retry_keeps_new_items`, `::test_no_cache_run_starts_over_once` |
| Killed during a save | `::test_a_process_killed_during_a_save_leaves_no_finished_item` |
| Provider change after a quota failure | `::test_provider_change_elsewhere_keeps_items_and_on_the_input_starts_over` |
| Accepted partial result | `::test_accepting_a_partial_result_keeps_finished_items` |
| No helper: no files, no count | `::test_operations_without_the_helper_leave_the_same_files`, `StepperView.test.tsx` count cases |
| No folder outlives the rules, `--dry-run` | `::test_items_are_deleted_after_success`, `::test_the_end_of_any_run_deletes_abandoned_items`, `::test_items_of_a_failed_run_survive_cleanup_until_14_days_without_use`, `::test_dry_run_expects_the_owner_run_to_be_deleted_first`, `::test_clean_reports_the_space_it_really_frees` |
| 400 images use disk space once | `::test_retry_after_a_failure_runs_only_missing_items` (`FileBatch`), scratch |
| Agent guide says when to use it | `docs/AGENT_GUIDE.md`, `docs/guides/author_pack.md` |

#### Open

No criterion is without evidence. Limits seen in the proof:

- The node cache key of a pack without `uv.lock` is computed before the first build creates the file, so the next run misses the cache once. This is older than this branch.
- An output whose content is already in the blob store is not relinked, so it takes space twice. This is older than this branch.
- A retry keeps `workdir/`. An operation that calls `mkdir()` there without `exist_ok=True` fails on its retry. The pack guide does not say this.


---

## Stage 9: Independent review and full tests

- [x] Review `git diff main...HEAD` against the plan and the tickets. Fix confirmed bugs, each with a test.
- [x] **After the last fix**, run everything in "Checks": the full suite, static checks, UI checks and `tests/test_wheel.py`.
- [x] Fix each failure and run its file and the related tests. Run the full suite a second time only if a fix changed code in `packages/`.
- [x] A test that fails in the full run but passes alone is not automatically fine. Read the error. Report it as unstable only if the cause is load, and name the cause.
- [x] Report to Ivan. He closes the tickets in his own notes, removes this file and decides about the merge.

**Done when** every check passes on the final code. Publishing a release is a separate request.

Verified on 2026-12-31. Two bugs were fixed:

- Resetting an operation, failing it again and then resetting an upstream one deleted the items saved since the first reset (`test_saved_items.py::test_upstream_reset_after_a_reset_of_the_node_keeps_the_new_items`, `::test_upstream_reset_before_the_node_started_over_still_starts_it_over`).
- An abandoned progress loop closed by the garbage collector during output could block an operation forever, because output and progress used two locks (`test_progress.py::test_an_abandoned_loop_closed_during_output_does_not_block_other_threads`).

The full suite ran on the fixed code with its temporary files in `/dev/shm`. On the SD card, `test_stage_inputs.py::test_reviewed_launch_and_atomic_later_form` failed once with `database is locked`: disk writes took longer than the 5 second SQLite limit. It passed alone on the card and in the full run in memory.

---

## Later, not in this plan

`trip_triage` and SHRUB live in `plynx-workspace`. Ivan debugs the newer `trip_triage` separately. Do nothing here. These notes are for that work:

- **Check first:** `_extract_raw_annotations_from_last_turn` in `ai_annotate.py` reads `manifest.turns[-1]`. Since Stage 1 the last turn can belong to another batch, so this fallback can return wrong annotations. Remove it and treat the batch as failed.
- Remove `source_dir: ""` and `vault_dir: ""` from `trip_media_triage.yaml`. Since Stage 2 they give warnings.
- Add `progress` to the video, photo and AI batch loops, and to the SHRUB fitting rounds if they give a reliable count.
- Use `saved_items` in `_run_batched_annotations`: one item per media file, keyed by image content, the row values in the prompt, trip context and a prompt version. Leave out "batch 3/40" and batch folder names.
- Stop at once on quota or login errors. Do not save heuristic values as AI results.
- For bad items, finish the others, then ask with one option, "Accept". List the failed items in the output.

---

# Tickets

Copied on 2026-12-30 from Ivan's backlog.

## Ticket BUG-ENG-2

**Replay a recorded agent turn only when it matches the request**

### Context & Goal

`AgentOp` replays turns from `agent_turns.json` by position. It never checks that the request is the same. Resume can therefore return a wrong answer without an error. Found by agent (2026-12-30) in `plynx_sdk/agent.py` on `v2.5.0` (`fa932e8`).

Reproduced by calling the SDK directly with a fake provider, not through a full `plynx resume`:

- **Wrong answer.** Items A, B, C, D fail at C. Remove A and run again in the same node directory. B receives the answer for A, and C receives the answer for B.
- **Permanent failure.** A turn with `status: failed` is recorded. Every later attempt replays the failure without calling the provider.
- **Works today.** If the provider crashes, no turn is recorded. The next attempt replays the completed turns and continues from the failed one.

Related: an error raised before a turn is recorded still advances the turn counter. If the operation catches it, each later call fails with "Cannot execute agent turn N". The `trip_triage` pack catches this error and applies heuristic fallbacks, so its node can succeed and be cached with poor data. Fix that pack separately.

### Approach

Store a fingerprint of the request with each turn: prompt, task inputs, output schema, provider and model (see below), and prior answers. Replay only on a match. Exclude absolute run paths so that duplicated runs still replay. Do not replay failed turns.

Agreed (Ivan Khomyakov, 2026-12-30):

- **Turns recorded before this change:** do not reuse them, because they have no fingerprint. Unfinished agent runs repeat those calls once.
- **Provider and model:** include them only when set on the operation's own inputs, as in `FEAT-ENG-15`. A change in `plynx.yaml` keeps recorded turns. Do not resume a provider session with another provider.
- **Stage validators** (Ivan Khomyakov, 2026-12-30): if the stage context changed, ask the agent again. Include the context in the fingerprint for validators only. Leave out parts that differ between identical runs, such as the run ID, attempt numbers and log text.
- **On a mismatch:** look for a recorded turn with the same fingerprint. Call the provider only if there is none. Keep the other recorded turns.

### Acceptance Criteria

- [x] Removing, adding or reordering items before a resume never returns an answer recorded for another request.
- [x] A resume after a `failed` turn calls the provider again.
- [x] A caught provider error does not break later turns in the same attempt.
- [x] An unchanged resume, a checkpoint restart and a duplicated run still replay completed turns with no provider call.
- [x] After removing one item, the remaining completed items replay with no provider call.
- [x] A stage validator calls the provider again when a stage result, status, error or the workflow changed, and replays when nothing did.
- [x] Turns without a fingerprint are never replayed and do not cause an error.

## Ticket BUG-ENG-3

**Stop empty URI presets from blocking an upstream reset**

### Context & Goal

Reported by Ivan Khomyakov (2026-12-30). When a downstream stage node sets `port: ""` on a `FileUri` or `DirectoryUri` input in workflow YAML, `plynx validate` exits 0 with no warnings and UI Stage-by-Stage (review) launch runs upstream stages normally. Attempting **Reset Operation (Save & Resume)** on any upstream node then fails with `422` / `ResetPlanError`: `<downstream_node>.<port>: Enter a directory path or an absolute file:// URI`. Because the Reset drawer only shows the selected upstream node's inputs, the user cannot see or edit the downstream field.

Repro:
1. Define a multi-stage workflow where Stage 3 has an op with `vault_dir: DirectoryUri`, exposed in `stages.stage3.inputs`, and `vault_dir: ""` under `nodes.<stage3_node>.inputs`.
2. `plynx validate <workflow.yaml>` passes with zero warnings.
3. Launch in UI Stage-by-Stage (review) mode; Stages 1–2 run without validating Stage 3.
4. Select a Stage 2 node -> **Reset Operation** -> **Save & Resume** -> rejected with `422`.

The error also appears after Stage 3 has finished with a valid folder. A plain reset ignores the submitted value and checks the empty preset. Leaving `vault_dir` out of the YAML avoids the error in both cases.

Root causes, confirmed on `v2.5.0` (`fa932e8`) with a two-stage scratch workflow (agent, 2026-12-30):
- **Misleading unbound warning (`plynx/workflow/validator.py:630`):** Omitting a required `FileUri`/`DirectoryUri` port emits `warning: Node '...': unbound run input '...'` even when exposed in `stages.<id>.inputs`, nudging authors and agents to add `vault_dir: ""`.
- **Missing static `uri_kind` check (`plynx/workflow/validator.py`):** Literal validation checks `literal_matches_port_spec("", port)` (`str` -> valid) without checking `port.uri_kind` (`resolve_local_uri`).
- **Launch vs. reset validation mismatch (`plynx/workflow/stage_inputs.py:109` vs `plynx/engine/reset.py:111-114`):** `launch_inputs(..., mode="review")` skips `field_error` on future unreviewed stages, whereas `plan_reset` runs `field_error(port, binding, ...)` across all affected downstream nodes—including unreached stages not shown in the Reset UI.

### Approach

Agreed (Ivan Khomyakov, 2026-12-30). Both parts are needed. The validator alone does not unblock existing runs.

**Reset keeps inputs (Ivan Khomyakov, 2026-12-30, replaces the earlier rule).** A reset clears the status, results, sub-item progress and cache use of the affected operations. It does not change inputs. Today a reset without edits deletes the values submitted in the affected stages and asks for them again (`store/node_reset.py`, `plan_reset`). That is why a finished run with a valid folder fails on the empty preset.

- Keep every saved input value and its source, with or without edits.
- Do not ask again for a stage whose saved values are still valid.
- If a saved value on a stage field is no longer valid, such as a deleted folder, the reset still works and the stage asks for that field.
- For a stage field with no saved value, skip the preset check. The stage asks for it when it is reached.
- Keep the check for fields that no stage asks for.

Stage approvals and answers to checkpoint questions still reset, as today.

**Validator (`workflow/validator.py`)**, for `FileUri` and `DirectoryUri` ports:

| Preset | Result |
|---|---|
| Empty or whitespace, field listed in stage `inputs` | Warning: remove the line |
| Empty or whitespace, field not listed | Error, unless the value is supplied at launch |
| Malformed address | Error |
| Omitted, field listed in stage `inputs` | No `unbound run input` warning |

Check the format only, not whether the path exists, so workflows stay portable. An error for every empty preset would stop `trip_media_triage.yaml` from launching, since it uses `""` for `source_dir` and `vault_dir`.

The server validates a launch without the supplied inputs (`server/routes/runs.py`). Pass them in, or the second row rejects valid launches.

**Workaround for new runs:** remove the empty preset from the YAML and keep the field in the stage's `inputs`.

### Acceptance Criteria

- [x] With an empty preset on a listed field, resetting an upstream node works before the later stage is reached and after it has finished, with and without edits to the upstream node.
- [x] After a reset without edits, all saved inputs and their sources are unchanged, and resume uses them without asking.
- [x] If a saved folder was deleted, the reset works and the stage asks for that field only.
- [x] A later stage that was never reached asks for its field and rejects an empty value.
- [x] The same holds for runs that ask only for missing inputs. No node starts with an empty URI.
- [x] A reset still rejects an invalid preset on a field that no stage asks for.
- [x] The validator returns the result in each row of the table. A value supplied at launch through the CLI or the API clears the error in the second row.
- [x] Existing runs with an empty preset can be reset without editing their snapshot.

## Ticket FEAT-ENG-14

**Show operation progress**

Proposed by Ivan Khomyakov (2026-12-30). Design and look approved by Ivan Khomyakov (2026-12-30). Checked against `v2.5.0` (`fa932e8`).

### Context & Goal

A long operation (SHRUB fits, video review, frame extraction) shows only a `RUNNING` badge. Users cannot tell whether it is at 5% or 95%. Add a small SDK helper that reports progress to the UI and the logs.

The helper is opt-in. Operations that do not call it keep today's spinner.

Out of scope: default logging (`FEAT-ENG-16`), resuming work (`FEAT-ENG-13`, `FEAT-ENG-15`), a bar in the inspector, run list or `plynx run` terminal output, ETA, several bars at once, and capturing tqdm bars from third-party libraries.

### Approach

#### SDK

The API copies the shape of tqdm. It uses only the standard library and never calls tqdm.

```python
from plynx_sdk import progress

for video in progress(videos, desc="Reviewing videos"):
    ...

with progress(total=28, desc="Fitting", unit="round") as bar:
    bar.update(1)
    bar.set_postfix(loss=0.12)
```

- Support `iterable`, `desc`, `total`, `unit`, `initial`, `update`, `set_description`, `set_postfix` and `close`. Read `total` from `len()` when possible. Otherwise it is unknown.
- **Nested loops:** the UI shows only the outermost open bar. Bars that run one after another replace each other.
- **Threads:** `update()` must work from worker threads. `warn()` uses a `ContextVar` and loses its context there, so do not copy that approach. Use shared state with a lock, like `log_mux.py`.
- **Rate:** send at most 2 updates per second. Always deliver the last one, even when the next item is slow.
- **Logs:** write a plain line at the start, at most every 30 seconds, and at the end. Example: `Reviewing videos: 120/400 (30%), 14m elapsed`. Outside a PLynx run, write only these lines.

#### Engine and server

- Send progress through the `PLYNX_LOG_MUX` pipe as a new `progress` frame. Send it only when the engine sets an environment variable that says it supports progress. The current engine prints an unknown frame as text in the logs.
- The runner keeps only the latest state, in `nodes/<node_id>/progress.json`, written atomically. It includes the start time and the time of the last update.
- Remove the file when a new attempt starts. Keep it after a failure or cancel. Reset archives it with the other node files. Duplication copies files by name, so add it there.
- Add progress to the node state in `RunState`, so a page reload restores the bar. Send live changes as a `node_progress` SSE event that is not stored in `events.jsonl`, like `node_log`.
- Keep progress out of the cache key, `result.json` and CAS. No SQLite change.

#### UI

Show progress on the Graph card and the Stepper operation row.

| State | Display |
|---|---|
| Running, total known | Thin continuous bar, label, count. Percent on the Graph card, elapsed time in the Stepper |
| Running, total unknown | Existing spinner, label, count and elapsed time. No percentage |
| Running, no progress reported | Existing spinner only |
| Running, no recent update | Same bar with "last update 3m ago". Never "stalled", because one item can take minutes |
| Failed or canceled | Bar stays where it stopped, with "Stopped at 143/400". Red for a failure |
| Waiting, success or cache hit | No bar |

- **Graph card:** a 3px bar on the bottom edge of the header.
- **Stepper:** a 4px bar under the operation name.
- **Color:** `--color-status-running`, and `--color-status-failed` after a failure. "Overall Progress" stays green.
- **Motion:** the bar moves over 0.3 seconds between real updates. No shimmer. Turn the motion off for `prefers-reduced-motion`.
- **Accessibility:** use `role="progressbar"` with a label and values.
- Exclude `node_progress` from `needsRunSnapshot`. Unknown events reload the whole run.
- The reducer does not set `started_at` when a node starts. Take elapsed time from the progress data.

#### Agent and author guide

Add to `plynx agent-guide --section pack` and `docs/guides/author_pack.md`:

- Use `plynx_sdk.progress` for loops over many items or steps that are expected to take more than about 10 seconds. Skip it for quick operations.
- Do not use tqdm in an operation. Each tqdm refresh becomes a separate log line and the UI shows no bar.
- When a library shows its own tqdm bar, turn it off if the library allows it. Report the outer loop with `progress`.
- For external tools, report progress only when their output gives a reliable count.

#### Known effects

- Adding a bar changes the pack code, so the operation runs again once. Accepted (Ivan Khomyakov, 2026-12-30). It also drops saved items from `FEAT-ENG-15`.
- `FEAT-ENG-15` can show its finished items by starting the bar with `initial=100`.

#### Checked on 2026-12-30

- Real tqdm through the SDK framing and runner log writer: a 3 second loop wrote 33 log entries, about 10 per second.
- An unknown `progress` frame appeared as raw text in the `stdout` log.
- A `warn()` call from a worker thread was not collected.

Try it first in the Stage 8 scratch pack. `trip_triage` and SHRUB follow later.

### Acceptance Criteria

- [x] Both API forms show a live bar on the Graph card and Stepper row without a page reload, in Day and Night themes.
- [x] Each row of the display table behaves as described, including after a page reload.
- [x] Nested loops show only the outermost bar. Updates from worker threads are counted correctly.
- [x] A loop of 1 million items sends at most 2 updates per second and adds no noticeable delay. The last count before a slow item is shown.
- [x] Logs contain the start and end lines, and at most one line every 30 seconds between them.
- [x] Progress updates do not reload the run snapshot or add rows to `events.jsonl`.
- [x] A retry or reset starts without the old bar. A duplicated failed run keeps it.
- [x] Progress values never change a cache key or result.
- [x] A new SDK with an engine that does not support progress writes only the plain log lines.
- [x] Operations that do not call the helper create no extra files and look the same as today.
- [x] The agent guide and pack guide contain the rules above, and `docs/PROTOCOL.md` describes the frame, file and event.

## Ticket FEAT-ENG-15

**Reuse finished items when a batch operation runs again**

Requested by Ivan Khomyakov (2026-12-30). Design discussed with agent. Checked against `v2.5.0` (`fa932e8`).

### Context & Goal

An operation used AI to review about 400 videos. The quota ran out and the operation failed. A retry should process only the missing items. The same applies to 400 prompts that produce 400 images.

PLynx provides a place to save items, an SDK helper and cleanup. The custom node decides what an item is and what is missing. The feature is opt-in. Operations that do not call the helper do not change.

Out of scope: progress display for other operations (`FEAT-ENG-14`), training or optimizer state (`FEAT-ENG-13`), operations that change external systems, and automatic retry.

### Approach

**PLynx gives the operation a folder of saved items tied to its hash.** The hash covers code, inputs and settings, like the node cache key. It must leave out checkpoint answers. The cache key includes them, so answering a question would otherwise empty the folder.

| Action | Saved items |
|---|---|
| Hash never tried | Empty folder |
| Retry after a failure or cancel | Kept. Only missing items run |
| Reset an upstream node, same output | Same hash. Kept |
| Input or code changed | New hash. Empty folder. The log says why |
| Provider or model changed on the operation's own input | New hash. Empty folder |
| Provider or model changed elsewhere, such as `plynx.yaml` | Kept. Only missing items run |
| Reset this node, or `run --no-cache` | Starts from item 0. A later retry keeps the new items |

If the node already succeeded, the existing node cache returns its result and nothing runs.

- **Provider and model** (Ivan Khomyakov, 2026-12-30). Hash the values set on the operation's own inputs. Leave out values that come from `plynx.yaml`, the workflow `agent:` block, `--agent-provider`, `--agent-model` or the environment. Today PLynx writes the resolved provider and model into the inputs whatever their source (`cas/materialize.py`), so the node cache key changes in both cases. Keep the node cache key as it is. Save the provider and model used with each item, so that mixed results are visible.
- **Safe writes.** Save each item, JSON or file, under a temporary name and rename it. Cancel sends SIGKILL and can leave half-written files.
- **UI.** Show **Retry** on failed and canceled runs, and keep **Resume** for paused runs. Both call the existing resume, which continues every unfinished node. Show "100 of 400 done" only for nodes that use the helper. No new status: a killed process cannot report that it is recoverable.
- **Agent guide.** Add a short rule and example to `plynx agent-guide --section pack`.

#### Responsibilities

PLynx hashes every file of a `Directory` input, but only the path of a `DirectoryUri`. With a `DirectoryUri`, deleting one broken file keeps the hash and the other saved items. Edited files are also not detected. Detecting them is the job of the upstream operation, the pack and the user (Ivan Khomyakov, 2026-12-30). PLynx documents this.

#### Guidance for operation authors

- Use the helper only for many independent items that are costly to redo. Do not use it for quick loops, dependent steps or external writes.
- Identify an item by its content and settings. Leave out run-specific text such as "batch 3/40". Leave out the provider and model, because the operation receives the resolved values and the folder hash already covers its own inputs.
- Save only real results, never fallback values.
- Stop at once on quota or login errors. For bad individual items, finish the rest, then fail or ask the user to accept the partial result.
- After acceptance, list the failed items in the output. Offer only "Accept". PLynx replays a stored "Stop" answer on every later resume.

#### Storage

A trial with the current cleanup code showed that a new folder under `.plynx/cache/` would leak: `plynx clean` and `cache.max_size` both ignore it. `plynx clean` also counted a blob as reclaimed while a hardlinked item still used the space. The feature therefore needs:

- **After success:** delete the folder, because the node cache holds the result. Keep it when the user accepted a partial result, since a new run asks again.
- **After a reset:** move the folder into the archived attempt, so it is deleted with the run.
- **Abandoned folders:** delete them after 14 days without use, at the end of any run and in `plynx clean`. Never delete one that a running or waiting node uses.
- **Size:** count items in `cache.max_size` and in the `clean` report. Count hardlinked data once.
- **No second copy:** hardlink item files into the outputs, with a copy only where links are unsupported.
- **Temporary files:** remove leftovers when the folder is next opened.
- **Two runs with the same hash:** only one uses the shared folder. The other uses a private folder inside its run.

#### Risks

- Fixing a bug in the operation changes the hash and redoes every item. An explicit "reuse anyway" could come later.
- The hash does not cover external programs or a model changed by its provider.
- `BUG-ENG-2` comes first. Skipping finished items shifts agent turns and can return the wrong answer.

Order: fix `BUG-ENG-2`, try the helper in the Stage 8 scratch pack. `trip_triage` follows later.

#### Checked on 2026-12-30

Scratch workspaces with a small test pack:

- Resume after a failure kept binary files in `workdir/` and made only the missing ones.
- After resetting A with unchanged output, a finished B used its cache. A failed B started from item 0.
- After deleting a broken file from a `DirectoryUri` folder, resume redid nothing.

Cancel was read in code, not tested. The original failed run was not available locally.

#### Prior art (docs checked 2026-12-30)

- Reuse by input hash: [Nextflow](https://docs.seqera.io/nextflow/cache-and-resume), [Prefect](https://docs.prefect.io/v3/concepts/caching).
- Skip bad items up to a limit: [Spring Batch](https://docs.spring.io/spring-batch/reference/step/chunk-oriented-processing/configuring-skip.html).
- Restore saved progress on retry: [Temporal](https://docs.temporal.io/encyclopedia/detecting-activity-failures), [Flyte](https://github.com/flyteorg/flytekit/blob/master/flytekit/core/checkpointer.py), [Metaflow](https://docs.metaflow.org/scaling/checkpoint/introduction).

### Acceptance Criteria

- [x] After a failure or cancel at item 100 of 400, Retry processes only the missing items, for JSON and for binary files.
- [x] Each row of the action table behaves as described.
- [x] A process killed during a save never leaves an item that counts as finished.
- [x] After a quota failure, changing the provider in `plynx.yaml` and retrying keeps the finished items. Changing it on the operation's input starts over.
- [x] Accepting a partial result does not redo finished items.
- [x] Operations that do not use the helper create no extra files and show no count.
- [x] After success, reset, code changes and abandoned runs, no items folder outlives the rules above. `plynx clean --dry-run` reports what it would delete.
- [x] 400 image outputs use disk space once on a filesystem that supports hardlinks.
- [x] The agent guide says when to use the helper and when not to.

## Ticket IRE-1

**Build reusable PLynx trip triage pack & workflow (`plynx_trip_triage_spec.md`)**

### Context & Goal
Implement the multi-stage PLynx custom pack (`trip_triage`) and workflow (`trip_media_triage.yaml`) specified in `plynx_trip_triage_spec.md` inside the `plynx-workflow` workspace so any travel folder (`YYYYMMDD_description/`) can be analyzed in place into video `3x1` strips, burst-deduplicated photo candidates, AI-enriched CSV catalogs, and an idempotent Obsidian `.canvas` whiteboard.

### Acceptance Criteria
- [x] All checklist stages in `plynx_trip_triage_spec.md` pass validation (`plynx validate` zero errors/warnings) and smoke tests.
- [ ] Source media folders remain untouched (`DirectoryUri` read-only access; zero raw media copies into `.plynx/cache/blobs/`).
- [x] Re-running vault export preserves manual `(x, y, width, height)` card positions in an existing `board.canvas`.
