# PLynx Post-v2.2.0 Implementation Checklist

Self-contained, phase-ordered implementation specification for AI coding agents working on `~/workspace/plynx` (baseline: `main` at `8d0d32d`, post-PR #208).

## Global Rules (Apply to Every Phase)

1. **Read repository contracts first**: Follow `AGENTS.md`, `docs/ARCHITECTURE.md`, `docs/PROTOCOL.md`, `docs/UI_STYLE.md`, and `docs/AGENT_GUIDE.md`.
2. **Zero external dependencies in `plynx-sdk`**: `packages/plynx-sdk/` uses Python `>= 3.11` standard library only.
3. **Strict `StrEnum` types**: Never introduce raw string unions for protocol enums/sources; define `enum.StrEnum` in `plynx_sdk.protocol` / `plynx.api_models` and regenerate TypeScript types via `uv run python scripts/gen_ts_types.py`.
4. **Protocol fixture parity (`tests/test_protocol.py`)**: `docs/PROTOCOL.md` §5 must retain **exact** round-trip parity with the 6 files in `tests/fixtures/` (`inputs.json`, `outputs.json`, `result.json`, `checkpoint.json`, `agent_turns.json`, `graph_patch.json`). Optional new fields on IPC manifests **must be omitted from `to_dict()` / `to_json()` when `None`** so existing fixtures round-trip byte-for-byte unchanged, and no extra ```` ```json ```` blocks may be inserted into `docs/PROTOCOL.md` §5.
5. **Doc snippet tests (`tests/test_docs_snippets.py`)**: All YAML/Python/CLI examples added to `README.md`, `docs/PROTOCOL.md`, `docs/AGENT_GUIDE.md`, and `docs/guides/*.md` are executed/parsed in CI.
6. **Cross-platform**: Support Linux, macOS, and Windows (`pathlib`, POSIX forward slashes in manifests/archives, UTF-8 explicit `encoding="utf-8"` and `newline="\n"`).
7. **Mandatory phase exit gate** (run from repo root before marking a phase `[x]`):
   ```bash
   uv run ruff check
   uv run ruff format --check
   uv run mypy
   uv run python scripts/gen_ts_types.py --check
   uv run pytest
   ```
   Plus when `ui/` changes:
   ```bash
   cd ui && npm run lint && npm run typecheck && npm test
   ```
   Plus when `docs/AGENT_GUIDE.md`, `packages/plynx-sdk/`, or `ui/` changes (final packaging gate):
   ```bash
   uv run python scripts/build.py && uv run pytest tests/test_wheel.py
   ```
8. **Checklist maintenance**: Update the `[ ]` checkboxes in this file as each sub-step and verification gate passes. Do **not** commit this checklist file unless explicitly requested by the owner.

---

## Execution Dependency & Parallelism Map

- **Phase 1 (`BUG-ENG-1`)** and **Phase 2 (`FEAT-ENG-2`)** touch disjoint subsystems and can execute sequentially or in parallel worktrees, provided **Phase 1 merges before Phase 3**.
- **Phase 3 (`FEAT-ENG-6`)** builds on Phase 1 (`scheduler.py` + `run_store.py` ownership).
- **Phase 4 (`FEAT-UI-15`)** refactors `RunInspector.tsx` and `NodeInspector.tsx` and should land **before Phase 5** (`FEAT-UI-4`) and **Phase 6** (`FEAT-UI-14`).
- **Phase 5 (`FEAT-UI-4`)** and **Phase 6 (`FEAT-UI-14`)** both touch `server/routes/runs.py`, `docs/PROTOCOL.md`, and `docs/UI_STYLE.md`; run sequentially (`Phase 5 -> Phase 6`).

---

## Phase 1: Terminal Run Status vs. Ownership-Release Race (`BUG-ENG-1`)

**Goal**: Eliminate the async gap where SQLite `runs.status` and `events.jsonl` already report a terminal run (`SUCCESS`, `FAILED`, `CANCELED`) while `runs.owner_pid` / `runs.owner_token` are still set—fixing the `windows-latest` CI flake in `test_server_background_task_crash_marks_run_failed` and preventing spurious HTTP `409` conflicts on immediate post-run `reset`, `duplicate`, or `resume`.

### Hard Invariants (Do Not Violate)
- **Invariant A (`SQLite status` before `events.jsonl`)**: `RunStore.get_run_state` (`store/run_store.py:1681`) reads `event_seq = event_log.last_sequence()` *before* reading SQLite. `update_run_status` **must** commit before `event_log.append("run_status", ...)`.
- **Invariant B (`events.jsonl` before `release_ownership`)**: `events.jsonl` is single-writer per owner (`docs/PROTOCOL.md` §9). `release_ownership` **must not** run before `event_log.append("run_status", ...)` completes.

### Implementation Checklist
- [x] **Pass `owner_token` into `_execute_claimed` and `_RunExecution` (`packages/plynx/src/plynx/engine/scheduler.py`)**:
  - Thread `owner_token: str | None` from `Scheduler.run` (`token` at line 2548) and `Scheduler.resume` / `_resume_claimed` (`claim` at line 2344) into `_execute_claimed` and `_RunExecution.__init__`.
- [x] **Atomic worker-thread finalizer for normal completion (`_RunExecution._finalize_run`, `scheduler.py:2053-2082`)**:
  - Define a synchronous helper executed inside **one** `await asyncio.to_thread(...)` call that runs:
    1. `self.store.update_run_status(self.active_run_id, final_status, finished_at=finished_ts, error=run_error)`
    2. Conditional `self.event_log.append("run_status", RunStatusData(run_id=self.active_run_id, status=final_status, error=run_error))`
    3. When `final_status in (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELED)` (or `opts.non_interactive` / exiting `WAITING_FOR_USER` without a live polling loop) and `self.owner_token` is set: `self.store.release_ownership(self.active_run_id, self.owner_token)` inside a `try ... finally:` block so ownership still releases in the same worker thread even if `event_log.append` raises `OSError`.
    4. `self.store.get_run_state(self.active_run_id)`
  - Move `await asyncio.to_thread(enforce_cache_budget, ...)` **after** ownership release (all active `result.json` manifests are already on disk).
  - In `Scheduler.run` (`line 2552`) and `Scheduler.resume` (`line 2354`), keep `finally: await asyncio.to_thread(self.store.release_ownership, ...)` (or synchronous idempotent fallback on `CancelledError`) so early cancellation/exceptions always release ownership cleanly.
- [x] **Atomic worker-thread finalizer on crash path (`Scheduler._execute_claimed`, `scheduler.py:2597-2609`)**:
  - Replace the two separate `await asyncio.to_thread(...)` calls for `update_run_status` and `event_log(run_id).append` with a single `await asyncio.to_thread(_finalize_crash)` function that executes `update_run_status(..., RunStatus.FAILED, ...)` -> `try: event_log(run_id).append("run_status", ...) finally: store.release_ownership(run_id, owner_token)` in one worker-thread turn before re-raising.
- [x] **Wait out exiting terminal owners in `RunStore._try_claim` (`packages/plynx/src/plynx/store/run_store.py:946-964`)**:
  - When `live_owner` is `True` AND `status in (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELED)` AND `row["owner_kind"] in ("scheduler", "resume", "auto_resume")`:
    - **Immediately `return False`** (before line 954 raises `RunOwnershipError` and **before** line 988 writes `handoff_token`) so `claim_run`'s `0.05s` retry loop waits out the ~1 ms teardown window without writing a dangling `handoff_token` or raising `409`.
- [x] **Harden tests (`tests/test_server.py`, `tests/test_run_reset.py`)**:
  - Update `tests/test_server.py::test_server_background_task_crash_marks_run_failed` (`lines 1626-1641`) to poll until `state_data.get("status") == "FAILED" and state_data.get("owner_pid") is None`, then assert `events[-1]["type"] == "run_status"` and `events[-1]["data"]["status"] == "FAILED"`.
  - Add a deterministic regression test injecting a brief delay inside `event_log.append` on the crash path and verifying `owner_pid` remains set until `run_status` is appended, then clears to `None`.
  - Add a unit test verifying `store.claim_run(run_id, "reset")` (and `"duplicate"`) waits and succeeds instead of raising `RunOwnershipError` when `status` just committed `FAILED` / `SUCCESS` in SQLite while `owner_token` is released ~20 ms later on a background thread.
- [x] **Phase 1 verification gate passed** (`ruff`, `mypy`, `pytest`).

---

## Phase 2: Intra-Pack Transitive Import & `pyproject.toml` Cache Hashing (`FEAT-ENG-2`)

**Goal**: Hash each operation's transitive intra-pack `.py` import closure (plus bundled package data files inside the Python package) and `pyproject.toml` + `uv.lock` into `plynx-cache-1`, eliminating stale cache hits when shared helpers or unlocked dependencies change while keeping unrelated sibling ops isolated.

### Critical Traps Discovered in Code Audit
1. **`_find_pack_source_dir` vs. Python import root (`registry/pack_registry.py:295`)**:
   - `_find_pack_source_dir(pack_dir, "standard_io")` returns `.../src/standard_io` (the *package* directory), whereas Python's import root (`sys.path` entry) is `.../src`! Mapping files relative to `.../src/standard_io` produces `"text"` instead of `"standard_io.text"`, causing `from standard_io.helpers import x` to miss!
   - **Exact rule for `import_root` vs `package_roots`**:
     - If `(pack_dir / "src").is_dir()`: `import_root = pack_dir / "src"`; package data roots are subdirectories of `import_root` (e.g. `src/<pkg>/`).
     - Else if `(pack_dir / pack_name).is_dir()`: `import_root = pack_dir`; package data root is `pack_dir / pack_name`.
     - Else (flat layout used in unit tests like `tests/test_cache_key.py:97` where `op_file = pack_dir / "my_op.py"`): `import_root = pack_dir`, and **do NOT scan non-`.py` files at `pack_dir` root** (`tests/test_cache_key.py:125` writes `pack_dir / "README.md"` and asserts `key_before == key_after`!).
2. **Walk AST inside ancestor `__init__.py` files**:
   - When `op_a.py` executes `from my_pack.utils import parse_x` and `my_pack/utils/__init__.py` re-exports `from .parser import parse_x`, `my_pack/utils/__init__.py` **must be enqueued into the BFS AST walk**, not merely hashed, so `my_pack/utils/parser.py` is reached.
3. **Preserve `compute_cache_key_raw` golden hash**:
   - Keep `"plynx-cache-1"` and `compute_cache_key_raw` unchanged (`tests/test_cache_key.py::test_golden_cache_key` asserts exact digest `66e2c855...`).

### Implementation Checklist
- [x] **Transitive intra-pack source digest (`packages/plynx/src/plynx/cas/cache_key.py`)**:
  - When `pack_dir is None` (or `op_source_file` is outside `pack_dir`): keep single-file `file_sha256, _ = hash_file(op_source_file)` fallback.
  - When `pack_dir is not None`:
    1. Determine `import_root` (`pack_dir / "src"` if `(pack_dir / "src").is_dir()` else `pack_dir`). Build a map of intra-pack dotted module names to `.py` `Path`s under `import_root` (excluding `__pycache__`, any path with a component starting with `.`, `*.egg-info`, `build/`, `dist/`, `tests/` at `pack_dir` root):
       - `pkg/__init__.py` -> `"pkg"` (mark as package); `pkg/mod.py` -> `"pkg.mod"`.
       - In flat layout (`import_root == pack_dir` and `op_source_file.parent == pack_dir`), also alias `<pack_name>.<mod>` <-> `<mod>` so both `from my_pack import helper` and `import helper` resolve cleanly.
    2. Seed BFS queue with `op_source_file`'s module (if `op_source_file` is the single-file op and has no intra-pack imports and no bundled package data files and no `pyproject.toml`, ensure deterministic hashing—note: in flat layout with zero intra-pack imports beyond `op_source_file` itself, editing an unimported `helper.py` or `pack_dir / "README.md"` must **not** alter `file_sha256`).
    3. For each dequeued module in BFS:
       - Enqueue all existing ancestor package `__init__.py` modules (`pkg`, `pkg.sub`).
       - Parse source with `ast.parse` (on `SyntaxError` or `UnicodeDecodeError`, keep the file in the reached set so its raw bytes are hashed, and skip outgoing edges without raising).
       - Walk all `ast.Import` and `ast.ImportFrom` nodes anywhere in the AST (including inside functions/methods/`if` blocks):
         - `ast.Import`: for each `alias.name`, enqueue any matching module and intra-pack prefix packages (`a`, `a.b`, `a.b.c`).
         - `ast.ImportFrom`: resolve `node.level` and `node.module` against the current module's package (`curr_pkg = mod_name if is_pkg else mod_name.rpartition(".")[0]`). Enqueue the resolved base module (if in pack map) and, for each `alias` in `node.names`, enqueue `<base>.<alias.name>` (or `<alias.name>` when base is empty relative to `import_root`) if present in the pack map; if `alias.name == "*"` and `<base>` is an intra-pack package, enqueue all immediate child modules of `<base>`.
    4. Collect bundled non-`.py` data files **only inside Python package directories** (directories under `pack_dir / "src"` or subdirectories of `pack_dir` containing `__init__.py`; **never** loose root files in `pack_dir` like `README.md`, `pyproject.toml`, `uv.lock`), skipping any path component starting with `.` or matching `__pycache__`, `*.pyc`, `*.pyo`, `*.egg-info`.
    5. If the reached set is solely `{op_source_file}` and bundled data files is empty, `file_sha256` can either be the canonical manifest digest of `[(rel_posix_path, raw_sha256)]` or single-file hash—use canonical newline-joined `f"{rel_posix}:{sha256}"` sorted by `rel_posix` (relative to `pack_dir`) across all reached `.py` + package-data files (`test_unrelated_file_change_in_pack_does_not_alter_key` compares `key_before == key_after` dynamically, so both pass!).
- [x] **Pack dependency digest (`pyproject.toml` + `uv.lock` in `cas/cache_key.py`)**:
  - Compute the dependency slot (`uv_lock_sha256` argument to `compute_cache_key_raw`) from `pack_dir / "pyproject.toml"` (if file exists) and `lock_file` (`uv_lock_path` or `pack_dir / "uv.lock"`, if file exists):
    - If neither exists: `""`.
    - If only `uv.lock` exists (e.g. synthetic test without `pyproject.toml`): `hash_file(lock_file)[0]` (or labeled digest `pyproject:<sha>\nuv.lock:<sha>`—both work with existing tests; labeled `"\n".join(...)` over present files cleanly distinguishes `pyproject.toml`-only vs `uv.lock`-only vs both).
- [x] **Per-run memoization (`packages/plynx/src/plynx/engine/scheduler.py`)**:
  - Add a lightweight per-`Scheduler` (or per-`_RunExecution`) cache object passed to `compute_cache_key` so pack directory scans, `ast.parse` import edges, and raw file `sha256` digests are computed at most once per file during a run (clear or scope per `_RunExecution` so edits between separate runs in a long-lived `plynx ui` server are always picked up fresh!).
- [x] **Tests & Docs (`tests/test_cache_key.py`, `docs/PROTOCOL.md`, `docs/guides/author_pack.md`)**:
  - Keep all 3 existing tests in `tests/test_cache_key.py` passing.
  - Add unit + integration tests covering:
    1. `op_a` importing `shared.py -> sub/leaf.py` (including function-local `from .shared import fn` and `__init__.py` re-export `from my_pack.utils import fn` -> `utils/__init__.py` -> `utils/parser.py`) vs independent `op_b`: editing `leaf.py` or `parser.py` or `__init__.py` invalidates `op_a` only; editing `op_b.py` invalidates `op_b` only.
    2. Bundled non-`.py` data file under `src/my_pack/templates/prompt.txt` invalidates ops in `my_pack`, whereas hidden `.ruff_cache/foo` or `pack_dir/README.md` does not.
    3. Imported sibling with `SyntaxError` hashes raw bytes without crashing `compute_cache_key`.
    4. Editing `pyproject.toml` in a pack **without** `uv.lock` alters `compute_cache_key`.
    5. Long-lived server safety: two sequential `Scheduler.run()` calls on the same `Scheduler` instance detect helper file edits made between Run 1 and Run 2.
  - Update `docs/PROTOCOL.md` §6 and `docs/guides/author_pack.md` (replace the old "shared helpers are not hashed" caveat; note dynamic `importlib`, host binaries, env vars, and network remain untracked).
- [x] **Phase 2 verification gate passed** (`ruff`, `mypy`, `pytest`).

---

## Phase 3: Run Titles & SDK Operation-Driven Renaming (`FEAT-ENG-6`)

**Goal**: Support a non-unique, mutable display `title` (`str | None`) on runs—settable at launch (`--title` / UI launch dialog), dynamically from Python operations (`self.set_run_title()` / `plynx_sdk.set_run_title()`, replayed on cache hits and checkpoint pauses), or manually when idle (`plynx runs <id> --title` / `PATCH /runs/{id}` / inline UI edit)—while keeping `run_id` as the sole immutable identifier.

### Critical Traps Discovered in Code Audit
1. **SDK `set_run_title()` must normalize/truncate, never crash a node on long/multiline dynamic text**:
   - Ops will call `self.set_run_title(f"Topic: {checkpoint_answer}")` where freeform `checkpoint_answer` may contain newlines or exceed 120 chars.
   - **Rule**: Define `MAX_RUN_TITLE_LEN = 120`. In SDK `set_run_title(title: str)`: require `isinstance(title, str)` (raise `TypeError` otherwise); normalize whitespace via `" ".join(title.split())` (collapsing `\r`/`\n`/tabs/spaces to single spaces and stripping ends); if empty after normalization, ignore (no-op); if `len(normalized) > 120`, truncate to `normalized[:119].rstrip() + "…"`.
   - For REST/CLI (`CreateRunRequest`, `UpdateRunRequest`, `--title`): strip ends; reject raw `\r`/`\n` or control chars (`ord(c) < 32`) or `len > 120` with HTTP `422` / Click `BadParameter`; normalize `""` (empty after `.strip()`) to `None` (clears title).
2. **`tests/test_protocol.py` fixture parity**:
   - In `OutputsManifest`, `CheckpointManifest`, and `ResultManifest` (`packages/plynx-sdk/src/plynx_sdk/protocol.py`), add `run_title: str | None = None`. In `to_dict()`, **only emit `"run_title": self.run_title` when `self.run_title is not None`**. Do not add extra JSON blocks to `docs/PROTOCOL.md` §5.
3. **`duplication.py` copies `run_manifest.json` keys from parent**:
   - `store/duplication.py:106` loads parent `run_manifest.json` via `json.loads(...)` and calls `manifest.update(...)`. You **must** explicitly set `title=None` (or `manifest["title"] = None`) in `duplication.py::stage_files` so child `run_manifest.json` matches SQLite `runs.title = NULL`.
4. **`RunStore._try_claim` has THREE hardcoded `("reset", "duplicate")` checks (`store/run_store.py:921, 955, 973`)**:
   - Add `"rename"` (via an `OwnerKind` `StrEnum` or constant tuple) to:
     - `claim_run` `operation` literal & `handoff_token` cleanup on exception (`line 921`),
     - `_try_claim` live waiting-scheduler handoff check (`line 955`: allows renaming a `WAITING_FOR_USER` run while `plynx ui`'s waiting scheduler holds `owner_kind == "scheduler"`; subsequent checkpoint answers auto-resume via `auto_resume_if_unowned`), AND
     - `_try_claim` `status == RunStatus.SUCCESS` guard (`line 973`: otherwise renaming a `SUCCESS` run raises `RunOwnershipError("Run ... already succeeded and cannot be resumed")`!).

### Implementation Checklist
- [x] **1. SDK & IPC (`packages/plynx-sdk/src/plynx_sdk/`)**:
  - Add `title_context()` / `set_run_title(title: str) -> None` (modeled on `anomaly.py` `ContextVar`, stdlib-only; safe no-op outside `harness.py`). Export `set_run_title` from `plynx_sdk/__init__.py` and add `Op.set_run_title(self, title: str) -> None` on `Op` in `op.py` (do **not** modify `AgentOp` `turn_schema.json`).
  - Add `run_title: str | None = None` to `OutputsManifest`, `CheckpointManifest`, and `ResultManifest` in `protocol.py` (omitted in `to_dict()` when `None`; validated as `str | None` in `from_dict()`).
  - Wire `title_context()` in `harness.py::run_harness` and `checkpoint.py`: attach latest `run_title` onto `CheckpointManifest` before `EXIT_CHECKPOINT` (10) and onto `OutputsManifest` before `EXIT_SUCCESS` (0).
  - Do **not** include `run_title` in `plynx-cache-1` `inputs_hash` or `params_hash`.
- [x] **2. SQLite Schema v8 & `RunStore` (`packages/plynx/src/plynx/store/`)**:
  - Bump `USER_VERSION = 8` in `run_store.py` (accepting `version in (1..8)` in `_ensure_initialized`), adding `title TEXT` to `SCHEMA_SQL` `runs` table and `ALTER TABLE runs ADD COLUMN title TEXT` when `"title" not in columns`.
  - Add `title: str | None = None` to `RunSummary`, `RunState`, `RunStatusData` (optional, omitted when `None` or included cleanly), `CreateRunRequest`, and new `UpdateRunRequest` in `api_models.py`; run `uv run python scripts/gen_ts_types.py`.
  - Accept `title: str | None = None` in `RunStore.create_run`, persisting to `runs.title` and `run_manifest.json`.
  - Update `duplication.py::stage_files` to write `"title": None` in child `run_manifest.json` (and keep `runs.title` `NULL` in `copy_records`). Keep `runs.title` untouched in `node_reset.py`.
  - Add `RunStore.update_run_title_owned(run_id, title)` (used by active `Scheduler` while already holding ownership) and `RunStore.set_run_title(run_id, title)` (for idle user renames: claims run with `operation="rename"`, updates `runs.title` + atomic `run_manifest.json`, appends `run_status` event with current `status` and updated `title` to `events.jsonl`, and releases ownership in `finally:`).
- [x] **3. Scheduler Title Application (`packages/plynx/src/plynx/engine/scheduler.py`)**:
  - Pass `title: str | None = None` via `SchedulerOptions` into `create_run`.
  - Whenever a node finishes (`OutputsManifest` -> `ResultManifest`, persisting `run_title` into `ResultManifest` before caching in `cache_index`), pauses on a checkpoint (`CheckpointManifest.run_title`), or hits `plynx-cache-1` cache (`cached_result.run_title`): if `run_title is not None`, apply last-writer-wins via `update_run_title_owned` (in deterministic node order within a tick) and append a `run_status` SSE event when `title` actually changed.
- [x] **4. REST API & CLI (`packages/plynx/src/plynx/server/routes/runs.py`, `packages/plynx/src/plynx/cli/`)**:
  - Wire `req.title` in `POST /runs`.
  - Add `PATCH /runs/{run_id}` accepting `UpdateRunRequest` (`{ title: str | None }`): resolve `run_id` (prefix-aware), call `store.set_run_title(resolved_id, normalized_title)` (mapping `RunOwnershipError` -> HTTP `409`), and return updated `RunState`.
  - Add `--title TEXT` to `plynx run` (`cli/`).
  - Extend `plynx runs [RUN_ID]` with `--title TEXT`: require `RUN_ID` when `--title` is provided and reject combining `--title` with `--stats` (`ClickException` / `UsageError`); `--title ""` clears to `None`; exit `1` on active `RUNNING` run (`RunOwnershipError`); respect `--json`; show `title` alongside `run_id` in `plynx runs` table and detail views.
- [x] **5. Web UI & Docs (`ui/src/`, `docs/`)**:
  - `ui/src/api/client.ts`: pass `title` in `createRun` and add `updateRunTitle(runId, title)` (`PATCH /api/v1/runs/${runId}`).
  - `RunInputsForm.tsx`: add optional single-line **Run title** input (`maxLength={120}`) in the launch form.
  - `RunsHistoryPane.tsx` & `RunList.tsx`: render `run.title` prominently with `#<short_id>` secondary monospace badge (falling back to current `#<id>` display when `!run.title`), and update local run state when SSE `run_status` events carry `title`.
  - Inline idle rename in **both** run inspection headers:
    - `WorkflowEditor.tsx` (**Inspecting Run** banner around line 1349) and `RunDetail.tsx` (`/runs/:id` toolbar/header): show title + `#<id>`, and when run is idle (`status !== "RUNNING"`), allow inline edit/rename button (`Enter` saves via `PATCH /runs/{id}`, `Escape` cancels, empty clears to `null`). Ensure `SSE run_status` updates `selectedRun.title` / `runState.title` live even when `status` stays `RUNNING`.
  - Update `docs/PROTOCOL.md`, `docs/ARCHITECTURE.md`, `docs/AGENT_GUIDE.md`, `docs/UI_STYLE.md`, and `CHANGELOG.md`.
- [x] **6. Tests**:
  - SDK/harness unit tests (`set_run_title` normalization/truncation on multiline >120-char strings, no-op outside harness, `CheckpointManifest` + `OutputsManifest` + `ResultManifest` serialization omitting `None`).
  - Engine/store tests: schema v7 -> v8 migration; op sets title after checkpoint -> cached replay on second run applies same title; `duplicate` clears child title in both SQLite and `run_manifest.json`; `reset` preserves title; `PATCH /runs/{id}` and `plynx runs <id> --title` succeed on `WAITING_FOR_USER` (including with live server waiting scheduler) and `SUCCESS`, clear with `""`, and fail with `409` / exit `1` while a node is `RUNNING`.
  - Frontend Vitest tests (`RunsHistoryPane.test.tsx`, `RunList.test.tsx`, `RunInputsForm.test.tsx`, inline rename test).
- [x] **Phase 3 verification gate passed** (`ruff`, `mypy`, `gen_ts_types --check`, `pytest`, `ui` lint/typecheck/test).

---

## Phase 4: Operation-Scoped `.PropertiesBar` in Graph Run Inspection (`FEAT-UI-15`)

**Goal**: Keep Stepper untouched, while in **Graph** run inspection `.PropertiesBar` reflects exact selection: (1) nothing selected -> `activeStage`, (2) stage selected -> that stage's `stagePanel`, (3) operation selected (regular node or `__stage_validator__<stage_id>`) -> **only** that operation's own properties (`ResetReceipts`, its own open `<CheckpointCard>`s, `Agent Provenance`, `Node`, `Description`, `Inputs`, `Outputs` in Graph port order) with **no** `runStagePanel` and **no** `Technical details` wrapper.

### Critical Trap Discovered in Code Audit
- **Open-checkpoint filter MUST match `runStages.ts` (`lines 57, 74, 101`), NOT `!cp.answer`**:
  - On `CANCELED` or `FAILED` runs (or when `run.cancel_requested` is true), unanswered rows in `runState.checkpoints` **still** have `answer === null` and `answered_at === null`, while `runState.decisions` marks them `outcome: "canceled"` or `"superseded"`.
  - Filtering only `!cp.answer` would render live editable `<CheckpointCard>` forms on canceled/failed runs and treat an empty freeform answer `""` as unanswered!
  - **Exact rule**: Extract and export `getOpenNodeCheckpoints(run: RunState | null | undefined, nodeId: string): CheckpointState[]` in `ui/src/components/runStages.ts`:
    1. Return `[]` unless `run && !run.cancel_requested && ["PENDING", "RUNNING", "WAITING_FOR_USER"].includes(run.status)`.
    2. Build `occurrences = new Map((run.decisions ?? []).map(d => [`${d.kind}:${d.occurrence_id}`, d]))`.
    3. Filter `run.checkpoints` to `cp.node_id === nodeId && cp.answered_at == null && (occurrences.get(`checkpoint:${checkpointOccurrence(cp)}`)?.outcome ?? "open") === "open"`, sorted by `decision.sequence` then `cp.created_at`.
  - Note: Validator `graph_patch` repair approvals (`allow_graph_edits: confirm`) are already represented as `CheckpointState` items with `cp.graph_patch != null` and `cp.node_id === "__stage_validator__<stage_id>"`, so `<CheckpointCard>` renders repair approvals automatically for selected validator nodes!

### Implementation Checklist
- [x] **Extract `getOpenNodeCheckpoints` (`ui/src/components/runStages.ts`)**:
  - Share the exact active + `answered_at == null` + `decision.outcome === "open"` logic between `getRunStages` and `NodeInspector`.
- [x] **Remove `runStagePanel` & `Technical details` wrapper (`ui/src/components/RunInspector.tsx`, `ui/src/graph/NodeInspector.tsx`)**:
  - In `RunInspector.tsx` (`lines 277-288`), remove `runStagePanel={...}` from `<NodeInspector>` and pass `onCheckpointAnswered={onCheckpointAnswered}` instead. Leave the `!selectedNodeId` branch (`Stage properties` aside with `stagePanel` + `Technical details` operation list) intact.
  - Ensure `RunInspector.tsx` line 126 computes `stage` for `!selectedNodeId` from `selectedStageId ?? activeStage?.id` so selecting an operation and then deselecting (`onPaneClick` / `onEdgeClick` clearing `selectedNodeId` and `selectedStageId`, or clicking a stage frame calling `selectStage`) transitions cleanly.
  - In `NodeInspector.tsx`:
    - Remove `runStagePanel` prop and remove `const Technical = runStagePanel ? "details" : "div"` (`lines 87, 897, 958-960, 1861`).
    - Accept `onCheckpointAnswered?: () => void`. When `runState && !inline` (Graph run inspection) and `openCheckpoints = getOpenNodeCheckpoints(runState, nodeId)` is non-empty, render a `Needs your attention` box at the top of `PropertiesBoxRoot` containing `<CheckpointCard key={checkpointOccurrence(cp)} runId={runState.id} checkpoint={cp} onAnswered={onCheckpointAnswered} />` for each open checkpoint of `nodeId` (sharing `RunActionDraftContext` from `RunInspector`). When `openCheckpoints.length === 0`, render **no** `Needs your attention` section.
    - Verify `ports.outputs` in `NodeInspector` matches the exact `OutputPortSpec[]` port declaration order rendered on Graph `WorkflowNode` cards.
- [x] **Update existing tests & add new coverage (`ui/src/components/RunInspector.test.tsx`, `ui/e2e/smoke.spec.ts`, `ui/e2e/duplicate.spec.ts`)**:
  - Update tests in `RunInspector.test.tsx` (`lines 214, 232, 277, 388`), `ui/e2e/smoke.spec.ts` (`lines 605, 618`), and `ui/e2e/duplicate.spec.ts` (`line 50`) that previously clicked `"Technical details"` *after* selecting a Graph node.
  - Add explicit Vitest tests verifying in Graph mode:
    1. Nothing selected -> `activeStage` featured outputs & `Technical details` op list shown.
    2. Stage selected -> that stage's featured outputs shown.
    3. Operation selected -> no Stage dropdown, no stage featured outputs, no stage approval/input gate, no `Technical details` wrapper; operation's `Node` / `Description` -> `Inputs` -> `Outputs` shown in Graph port order.
    4. Parallel nodes A (open checkpoint) and B (completed / no checkpoint): selecting A shows A's `<CheckpointCard>`; selecting B shows no checkpoint; on a `CANCELED` run with an unanswered checkpoint row, selecting A shows **no** editable `<CheckpointCard>`.
    5. Deselecting node returns `.PropertiesBar` to `activeStage`, and Stepper view remains unchanged.
- [x] **Docs**: Update `docs/UI_STYLE.md` §4 (Right Dock `.PropertiesBar`) and `CHANGELOG.md`.
- [x] **Phase 4 verification gate passed** (`ui` lint/typecheck/test + Python checks; run Playwright specs if Chromium is installed).

---

## Phase 5: Directory File-List Preview, On-Demand `.zip` Download & Agent Guidance (`FEAT-UI-4`)

**Goal**: Support `Directory` outputs for dynamic `N`-file collections via a bounded `200`-row file-list preview in `ArtifactPreviewDialog`, on-demand temp-file `<port>.zip` streaming on `?download=true` (`200 MiB` cap -> HTTP `413`), and explicit `docs/AGENT_GUIDE.md` rules.

### Critical Traps Discovered in Code Audit
1. **CAS blobs are `0o444` read-only on disk — do NOT use `ZipFile.write(blob_path)`**:
   - `.plynx/cache/blobs/` marks files `0o444`. Python's `ZipFile.write(blob_path, arcname=entry.path)` copies `0o444` into `ZipInfo.external_attr`, causing every unzipped file on macOS/Linux/Windows to extract read-only!
   - **Exact rule**: For each `DirectoryEntry`, build `zinfo = zipfile.ZipInfo(filename=entry.path, date_time=(2026, 1, 1, 0, 0, 0))`, set `zinfo.compress_type = zipfile.ZIP_STORED`, set `zinfo.external_attr = 0o100644 << 16`, and stream bytes with `with blob_path.open("rb") as src, zf.open(zinfo, "w") as dst: shutil.copyfileobj(src, dst, length=65536)`.
2. **Temp-file cleanup on mid-archive error**:
   - Create temp file via `tempfile.mkstemp(prefix=f".plynx-dir-{name}-", suffix=".zip")` inside a worker thread (`asyncio.to_thread`). Wrap archive assembly in `try ... except BaseException: os.unlink(tmp_path); raise` so a missing blob (`404`) or `OSError` never leaks a temp `.zip` before `FileResponse(..., background=BackgroundTask(os.unlink, tmp_path))` is returned.
3. **Two UI traps when flipping `canPreviewArtifact` to `true` for `directory`**:
   - **`StageRunContent.tsx:67`**: Currently `const downloadHref = target ? (kind === "file" || !previewGuard.previewable ? "${target.url}?download=1" : target.url) : undefined;`. Once `previewGuard.previewable` becomes `true` for `directory`, `?download=1` **disappears** unless updated to `kind === "file" || kind === "directory" || !previewGuard.previewable`!
   - **`NodeInspector.tsx:1840` (`<InlineOutputPreview>`)**: `NodeInspector` renders `<InlineOutputPreview>` (which does a `2 KiB` `Range` text fetch and dumps raw text inline) whenever `previewGuard.previewable` is `true`! For `out.type === "directory" || target.outputKind === "directory"`, do **not** fetch raw `ResultDirectoryValue` JSON in `<InlineOutputPreview>`; render the compact `<N> file(s) · <formatted size>` summary (and a **Download .zip** link alongside **Preview**) instead!

### Implementation Checklist
- [ ] **1. Backend on-demand `.zip` endpoint (`packages/plynx/src/plynx/server/routes/runs.py:855-935`)**:
  - Define `MAX_DIRECTORY_ZIP_BYTES = 200 * 1024 * 1024` (`200 MiB`).
  - In `get_node_output`: branch on `isinstance(output_val, ResultDirectoryValue)`:
    - `if not download`: return `JSONResponse(content=output_val.to_dict())` (unchanged).
    - `if download`:
      1. Sum `total_bytes = sum(e.size_bytes for e in output_val.entries)`. If `total_bytes > MAX_DIRECTORY_ZIP_BYTES`, return `error_response(413, "directory_too_large", f"Directory output '{name}' is {total_bytes} bytes, exceeding the 200 MiB .zip download limit")`.
      2. Verify every `entry.path` is a clean relative POSIX path (no leading `/`, no `..` segments) and verify every `blob_store.blob_path(entry.sha256).is_file()` exists; if any blob is missing, return `error_response(404, "blob_not_found", ...)`.
      3. Assemble `<name>.zip` in a temp file on `asyncio.to_thread` using `ZIP_STORED`, `0o100644 << 16` permissions, and `shutil.copyfileobj` (cleaning up `tmp_path` on any exception).
      4. Return `FileResponse(tmp_path, media_type="application/zip", filename=f"{name}.zip", content_disposition_type="attachment", background=BackgroundTask(os.unlink, tmp_path))`.
- [ ] **2. Frontend Directory Preview & Summary (`ui/src/previewers/`, `ui/src/graph/NodeInspector.tsx`, `ui/src/components/StageRunContent.tsx`)**:
  - In `ArtifactPreviewDialog.tsx`:
    - Export `MAX_DIRECTORY_ZIP_BYTES = 200 * 1024 * 1024` and `MAX_DIRECTORY_PREVIEW_ROWS = 200`.
    - Update `canPreviewArtifact`: return `{ previewable: true }` when `opts.outputType === "directory" || opts.kind === "directory"`.
    - Add `DirectoryPreviewer` (rendered when `target.outputKind === "directory"` or fetched JSON matches `{ kind: "directory", entries: [...] }`):
      - Header summary: `<N> file(s) · <formatted total size>` + short `tree_sha256` monospace badge + client-side path filter input (when `entries.length > 10`).
      - Empty state (`entries.length === 0`): `"Empty directory (0 files)"`.
      - Monospace `Path` + human-readable `Size` table sorted by `path`, rendering at most `200` matching rows, with a footer `"+ M more files not shown (all N files are included in .zip download)"` when truncated.
      - Modal download button: label `"Download .zip"` pointing to `${target.url}?download=1` (`download={`${portName}.zip`}`), or disabled with tooltip `"Directory exceeds 200 MiB .zip download limit"` when total size `> MAX_DIRECTORY_ZIP_BYTES`.
  - In `NodeInspector.tsx` (`buildOutputPreviewTarget` & `Outputs` box) and `StageRunContent.tsx`:
    - For directory outputs (`out.type === "directory"` or `kind === "directory"`), compute `entryCount` and `totalBytes` from `recorded.value.entries` (`Array.isArray`), set `target.outputKind = "directory"`, `target.sizeBytes = totalBytes`, `target.filename = "${outputName}.zip"`.
    - Render `<N> file(s) · <formatted size>` inline (no raw JSON `<InlineOutputPreview>`), **Preview** button, and **Download .zip** button (`href="${target.url}?download=1"`, disabled/guarded with clear reason if `totalBytes > MAX_DIRECTORY_ZIP_BYTES`).
- [ ] **3. Agent Guide & Docs (`docs/AGENT_GUIDE.md`, `docs/PROTOCOL.md`, `docs/UI_STYLE.md`, `CHANGELOG.md`)**:
  - In `docs/AGENT_GUIDE.md` (`## Pack` and `## Workflow` sections): state clearly to use `Directory` when file count or filenames are **dynamic / unknown at authoring time** (e.g., `N` generated images, split WAV stems, exported trees), and **never** use `Directory` as a grab-bag for fixed known outputs (declare separate typed file ports so stages can pin `★` and preview each artifact directly). Do **not** add an `AgentDirectory` op to `standard_io`.
  - Document `?download=true` `.zip` streaming and HTTP `413` (`200 MiB` cap) in `docs/PROTOCOL.md` §10 and `docs/UI_STYLE.md` §7.
- [ ] **4. Tests**:
  - Backend pytest (`tests/test_server.py`):
    1. `GET .../outputs/{dir_port}` (`download=false`) still returns `ResultDirectoryValue` JSON; no `.zip` exists in `.plynx/`.
    2. `GET .../outputs/{dir_port}?download=true` streams valid `application/zip` with exact entry bytes, regular writable file mode (`0o644`, **not** `0o444`), handles empty directory (`0` entries), and deletes the temp `.zip` file after response finishes.
    3. Total `size_bytes > 200 MiB` returns `413 directory_too_large`; evicted/missing blob returns `404 blob_not_found` with no leaked temp file.
  - Frontend Vitest (`ArtifactPreviewDialog`, `StageRunContent`, `NodeInspector`): `> 200`-entry manifest caps table rows at `200` with `"+ M more"` notice and filter; `downloadHref` includes `?download=1` and `"Download .zip"` label; `> 200 MiB` directory disables `.zip` download while keeping **Preview** enabled.
- [ ] **Phase 5 verification gate passed** (`ruff`, `mypy`, `pytest`, `ui` lint/typecheck/test).

---

## Phase 6: Ordered `All` Node Logs by Default (`FEAT-UI-14`)

**Goal**: Open every node's `LogsPanel` on **All** by default (including `FAILED` nodes) and sequence `stdout`, `stderr`, and 1-line `Agent` turn summaries in true capture order across live execution, SSE reconnects, and replay via append-only `logs/<node_id>.combined.jsonl`, while keeping clean `stdout.log`, `stderr.log`, and `Agent Turns` intact.

### Critical Traps Discovered in Code Audit
1. **FastAPI route registration order (`server/routes/runs.py:790`)**:
   - `@router.get("/runs/{run_id}/nodes/{node_id}/logs/{stream}")` matches `/logs/all` with `stream="all"` and returns `400 invalid_stream` if `/logs/all` is defined below it! Register `@router.get("/runs/{run_id}/nodes/{node_id}/logs/all")` **above** `get_node_logs`, or handle it explicitly first.
2. **`asyncio.StreamReader.readline()` crashes at `64 KiB` (`LimitOverrunError`)**:
   - Never call default `proc.stdout.readline()` in `engine/runner.py`: a `> 64 KiB` JSON line or `\r`-only progress bar (`tqdm`, `ffmpeg`) raises `LimitOverrunError`. Read byte chunks (`await stream.read(8192)`), split on `\n`, and cap in-memory partial line buffering (e.g. force-flush partial chunks at `64 KiB`).
3. **Mid-line `\x1ePLYNX:` framing when native child binaries or C extensions write raw FD 1 without `\n`**:
   - If a child CLI or C library writes `"raw..."` directly to OS FD 1 without `\n` and Python then prints `"hi"`, FD 1 receives `"raw...\x1ePLYNX:stdout:hi\n"`.
   - Use prefix `\x1ePLYNX:` (`\x1e` ASCII Record Separator): in `harness.py`'s mux writer, escape any literal `\x1e` inside user payload text (or encode payload cleanly) and emit `\x1ePLYNX:<stdout|stderr|agent>:<payload>\n`; in `runner.py`'s FD 1 line parser, scan for `\x1ePLYNX:(stdout|stderr|agent):` **anywhere** in the line—routing any leading bytes before `\x1ePLYNX:` as unframed `stdout` so `\x1ePLYNX:` framing bytes **never** leak into `stdout.log`!
4. **`sys.stdout` / `sys.stderr` wrapper compatibility in `harness.py`**:
   - Libraries (`subprocess.run(..., stdout=sys.stdout)`, `faulthandler`, `click`, `rich`) access `.fileno()`, `.encoding`, `.errors`, `.isatty()`, and `.buffer`. The thread-safe mux text wrapper **must** expose `encoding = "utf-8"`, `errors = "replace"`, `isatty() -> False`, `writable() -> True`, `flush()`, and `fileno()` (flushing buffered text before returning original FD 1/2).
5. **Post-reset attempt numbering (`store/node_reset.py:78` vs `engine/runner.py:146`)**:
   - `plynx reset` sets `node_runs.attempt = 0` while keeping `logs/` on disk, so the next execution passes `attempt = 1` to `runner.py`!
   - In `_prepare_log_files`: keep `stdout.log` / `stderr.log` separator compatibility (`tests/test_local_executor.py:277` and `tests/test_resume.py:202` assert `"--- attempt 2 ---"` on retry `attempt=2`), and in `<node_id>.combined.jsonl`, read the last `seq` and count prior attempt boundaries (if `combined.jsonl` is non-empty, `effective_attempt = max(attempt, last_attempt + 1)`) so both retry (`attempt=2`) and post-`plynx reset` resume record monotonic `seq` and `"--- attempt 2 ---"` (`attempt: 2`)!
6. **`_LogTailer` must detect `agent`-only writes to `combined.jsonl` (`server/routes/runs.py:129`)**:
   - Under `PLYNX_LOG_MUX=1`, `agent.py` emits `\x1ePLYNX:agent:<json>` instead of `print("[agent] Turn ...")`, so `stdout.log` and `stderr.log` do **not** grow when an agent turn finishes! Update `_LogTailer` to also track `*.combined.jsonl` file sizes (emitting a lightweight notification or extending `NodeLogData` / `stream="combined"` or triggering SSE `node_log` without corrupting `stdout`/`stderr` readers) so `LogsPanel` updates live during multi-turn `AgentOp` runs.

### Implementation Checklist
- [ ] **1. Protocol Enums & Models (`packages/plynx-sdk/src/plynx_sdk/protocol.py`, `packages/plynx/src/plynx/api_models.py`)**:
  - Define `class CombinedLogSource(StrEnum): STDOUT = "stdout"; STDERR = "stderr"; AGENT = "agent"; ATTEMPT = "attempt"` in `plynx_sdk.protocol` (re-exported in `api_models.py`).
  - Add `CombinedLogEntry` (`seq: int`, `ts: float`, `source: CombinedLogSource`, `text: str`, `turn_index: int | None = None`, `provider: str | None = None`, `status: AgentTurnStatus | None = None`, `attempt: int | None = None`) and `CombinedLogsResponse` (`entries: list[CombinedLogEntry]`, `next_seq: int`, `ordered: bool`) in `api_models.py`; update `NodeLogData.stream` if `"combined"` notification is used; run `uv run python scripts/gen_ts_types.py`.
- [ ] **2. SDK Harness & Agent Framing (`packages/plynx-sdk/src/plynx_sdk/harness.py`, `agent.py`)**:
  - When `os.environ.get("PLYNX_LOG_MUX") == "1"` in `run_harness`:
    - Wrap `sys.stdout` and `sys.stderr` with a shared `threading.Lock()` line-buffering stream wrapper writing `\x1ePLYNX:stdout:<line>\n` and `\x1ePLYNX:stderr:<line>\n` to the saved raw FD 1 binary writer, flushing partial trailing text on `finally:` exit and delegating `fileno()`, `encoding`, `errors`, `isatty()`.
    - Expose an internal SDK helper `emit_mux_agent_turn(payload: dict[str, Any]) -> bool` that flushes buffered `stdout`/`stderr` under the same lock, writes `\x1ePLYNX:agent:<compact_json>\n` to raw FD 1, and returns `True` when mux is active (`False` when `PLYNX_LOG_MUX` is unset).
  - In `plynx_sdk/agent.py` (`lines 1037-1060`): right after `save_agent_turns(node_dir, manifest)`, format the concise 1-line turn summary (`Turn <idx + 1> (<provider>) · <status> · <duration>` + question count / patch summary / error detail). If `emit_mux_agent_turn(...)` returns `True`, skip the raw `print("[agent] Turn ...")` so the turn is never duplicated in `stdout` or `All`; if `False` (`plynx run-node` or unit tests), keep the existing `print(...)` fallback.
- [ ] **3. Engine Pipe Pump & `combined.jsonl` (`packages/plynx/src/plynx/engine/runner.py`)**:
  - Set `child_env["PYTHONUNBUFFERED"] = "1"` and `child_env["PLYNX_LOG_MUX"] = "1"` for harnessed node executions.
  - Extend `_prepare_log_files(logs_dir, node_id, attempt)` to inspect `logs_dir / f"{node_id}.combined.jsonl"`, recover `(last_seq, prior_attempts)` by scanning existing lines if non-empty, and when `attempt > 1` or prior logs exist, append a `CombinedLogSource.ATTEMPT` JSONL record (`seq = last_seq + 1`, `attempt = max(attempt, prior_attempts + 1)`, `text = f"--- attempt {effective_attempt} ---"`). Also ensure `_append_stderr_line` (used by engine-level timeout/protocol errors) appends a matching `stderr` record to `combined.jsonl`!
  - Replace raw file-handle `stdout=stdout_handle, stderr=stderr_handle` in `LocalExecutor.run` (`lines 486-504`) with `stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE` and two concurrent chunk-reading tasks (`read(8192)`, never `readline()`), synchronized by a single per-attempt writer lock:
    - Demultiplex `\x1ePLYNX:stdout:` -> `stdout.log` (clean bytes) + `combined.jsonl` (`source="stdout"`).
    - Demultiplex `\x1ePLYNX:stderr:` -> `stderr.log` (clean bytes) + `combined.jsonl` (`source="stderr"`).
    - Demultiplex `\x1ePLYNX:agent:<json>` -> `combined.jsonl` (`source="agent"`, with `turn_index`, `provider`, `status`, `text`).
    - Route unframed FD 1 text (including any prefix before a mid-line `\x1ePLYNX:`) -> `stdout.log` + `combined.jsonl` (`source="stdout"`), and unframed FD 2 text -> `stderr.log` + `combined.jsonl` (`source="stderr"`).
    - Flush file handles promptly after each chunk and await full pipe drain after process exit/kill before closing handles and calling `_interpret_exit`.
- [ ] **4. REST Endpoint & SSE Tailer (`packages/plynx/src/plynx/server/routes/runs.py`)**:
  - Register `@router.get("/runs/{run_id}/nodes/{node_id}/logs/all", response_model=CombinedLogsResponse)` **above** `@router.get("/runs/{run_id}/nodes/{node_id}/logs/{stream}")`:
    - Validate `node_id` (`RUNTIME_NODE_ID_PATTERN`), resolve `run_id`, accept `after_seq: int = Query(default=0, ge=0)`.
    - When `logs/<node_id>.combined.jsonl` exists: parse complete `\n`-terminated JSONL lines (ignoring any half-written trailing bytes without `\n`), filter `entry.seq > after_seq`, and return `CombinedLogsResponse(entries=entries, next_seq=last_seen_seq, ordered=True)`.
    - Legacy fallback when `<node_id>.combined.jsonl` does **not** exist (if `stdout.log` or `stderr.log` exists): synthesize `stdout` lines followed by `stderr` lines with sequential `seq = 1..M`, filter `seq > after_seq`, and return `ordered=False` (if neither log file exists yet, return `entries=[], next_seq=0, ordered=True`).
  - Update `_LogTailer` (`lines 105-203`) so growth in `<node_id>.combined.jsonl` also emits an SSE `node_log` frame (`stream="combined"` or trigger) within the 50 ms throttle window, waking `LogsPanel`'s combined reader even when only an `agent` turn was logged.
- [ ] **5. Frontend `RunInspector` & `LogsPanel` (`ui/src/api/client.ts`, `ui/src/components/RunInspector.tsx`, `ui/src/components/LogsPanel.tsx`)**:
  - Remove `initialTab={runState.nodes[logsNodeId]?.status === "FAILED" ? "stderr" : "stdout"}` in `RunInspector.tsx` (`line 247`) so `LogsPanel` always opens on `"all"`.
  - Add `fetchNodeCombinedLogs(runId, nodeId, afterSeq)` in `ui/src/api/client.ts`.
  - In `LogsPanel.tsx`:
    - Replace the `setCombinedLines` concatenation hack (`line 133`) with a dedicated coalesced cursor reader (`afterSeq = 0`, single in-flight request loop identical to `streamReader`) calling `fetchNodeCombinedLogs(runId, nodeId, afterSeq)` on mount, on any `node_log` SSE event for `nodeId`, on `node_status` / `node_checkpoint` / `checkpoint_resolved` for `nodeId`, and on SSE `open` reconnect.
    - Keep `stdout` and `stderr` stream readers strictly feeding `stdoutLines` and `stderrLines` (ignoring `event.data.stream === "combined"` in `readers[stream]`).
    - Render structured **All** rows with compact, accessible Day/Night badges:
      - `stdout`: subtle muted label (`var(--text-tertiary)`), ANSI-rendered text.
      - `stderr`: amber label (`var(--color-warning)`), ANSI-rendered text (not red by default, since many CLIs log progress/info on stderr).
      - `agent`: blue label (`var(--color-primary)`), or red (`var(--color-error)`) when `entry.status === "failed"`; clicking the row switches `activeTab` to `"agent_turns"`.
      - `attempt`: subtle horizontal divider row (`--- attempt N ---`).
    - When `ordered === false`, show a compact non-intrusive notice at top of **All**: `"Cross-stream log order was not recorded for this legacy run (showing stdout then stderr)."`
    - Ensure search filter (`filterQuery`) and **Copy** button work cleanly across structured **All** entries.
- [ ] **6. Tests & Docs**:
  - Backend pytest (`tests/test_local_executor.py`, `tests/test_server.py`, `tests/test_run_reset.py`, `tests/test_run_duplication.py`):
    1. Op writing `stdout 1` -> `stderr 1` -> `AgentOp` `mock` turn -> `stdout 2` -> raising `RuntimeError`: `combined.jsonl` and `GET .../logs/all` return exact order `stdout` -> `stderr` -> `agent` -> `stdout` -> `stderr` (traceback), each appearing **once**; `stdout.log` and `stderr.log` contain zero `\x1ePLYNX:` bytes; `> 100 KiB` single line without newline does not raise `LimitOverrunError`; mid-line raw `os.write(1, b"raw")` followed by `print("framed")` does not leak `\x1ePLYNX:` into `stdout.log`.
    2. `plynx reset` + `plynx resume` appends `source="attempt"` (`--- attempt 2 ---`) with continuing monotonic `seq`; `plynx duplicate` preserves `combined.jsonl` (`ordered=True`).
    3. Legacy run directory with `stdout.log` + `stderr.log` and no `combined.jsonl` returns `ordered=False` from `GET .../logs/all`.
  - Frontend Vitest (`LogsPanel.test.tsx`, `RunInspector.test.tsx`): failed node still opens on **All** by default; renders `stdout`/`stderr`/`Agent` rows in `seq` order; clicking `Agent` row opens **Agent Turns**; `ordered: false` renders legacy banner; SSE reconnect with `after_seq` does not duplicate entries.
  - Update `docs/PROTOCOL.md` (§8 `logs/<node_id>.combined.jsonl` & §10 `GET .../logs/all`), `docs/UI_STYLE.md`, and `CHANGELOG.md`.
- [ ] **Phase 6 & Final Release Readiness Gate Passed**:
  ```bash
  uv run ruff check
  uv run ruff format --check
  uv run mypy
  uv run python scripts/gen_ts_types.py --check
  uv run pytest
  cd ui && npm run lint && npm run typecheck && npm test && cd ..
  uv run python scripts/build.py
  uv run pytest tests/test_wheel.py
  ```
