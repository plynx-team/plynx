# PLynx Agent Instructions, Skills & CLI Improvements

Self-contained implementation specification for **PLynx** (`main` baseline: `v2.1.0`). Execute all tasks from this repository root.

## 0. Rules & Invariants (Read First)

1. **Follow `AGENTS.md`, `docs/ARCHITECTURE.md`, and `docs/PROTOCOL.md`.** Do not guess; if anything conflicts with existing code, stop and ask the owner.
2. **Preserve core constraints:**
   - `packages/plynx-sdk` uses the Python standard library only (zero third-party dependencies).
   - Core `packages/plynx` adds **no** new third-party dependencies for these tasks (use stdlib `pathlib`, `tomllib`, `importlib.metadata`, `urllib.request`, `subprocess`).
   - Cross-platform support is mandatory (Linux, macOS, Windows).
   - **Never** add `plynx.__version__` to the `plynx-cache-1` node execution CAS cache key (`packages/plynx/src/plynx/cas/`). `plynx.__version__` may only be used in `.plynx/registry_cache.json` and `.plynx/update_check.json`.
   - If `packages/plynx/src/plynx/api_models.py` or `workflow/models.py` changes, run `uv run python scripts/gen_ts_types.py` and commit `ui/src/api/types.gen.ts`.

---

## 1. Master Checklist

- [ ] **Task 1**: Bundled 2-skill split (`plynx-create-workflow` + `plynx-run-workflow`), `plynx init` skill refresh, and conditional `.claude/skills/` mirroring
- [ ] **Task 2**: Section-scoped `plynx agent-guide --section <workflow|pack|run>` and updated `docs/AGENT_GUIDE.md` rules
- [ ] **Task 3**: Progressive pack & op discovery (`plynx ops --packs`, `--pack`, `[OP_IDS...]`, 1-line table summaries) + compact `stage_context.json`
- [ ] **Task 4**: Non-interactive `plynx resume` flags (`--set`, `--input`, `--approve-stage`, `--approve-patch`, `--reject-patch`)
- [ ] **Task 5**: Non-blocking `plynx validate` warnings (path-like `str` output ports & custom pack `[project].description` hygiene)
- [ ] **Task 6**: Offline-safe 24h cached PyPI update notifier (`<workspace_root>/.plynx/update_check.json`, agent & interactive TTY only)
- [ ] **Task 7**: Sync docs (`PROTOCOL.md`, `ARCHITECTURE.md`, `CHANGELOG.md`) and pass all checks + wheel tests

---

## 2. Exact Task Specifications

### Task 1: 2-Skill Split, `plynx init` Skill Refresh & Conditional `.claude/skills/` Mirroring

**Problem:**
1. `init_cmd` in `packages/plynx/src/plynx/cli/__init__.py` checks `if not target_skill.is_file():` and never updates bundled skills after a `plynx` upgrade.
2. Shipping a single overloaded `plynx-create-workflow` skill forces operator sessions (simply running an existing workflow) to load authoring and pack-building rules.
3. Claude Code (`claude`) scans `.claude/skills/**/SKILL.md` rather than `.agents/skills/**/SKILL.md`.

**What to change:**

1. **Bundled thin shims (`packages/plynx/src/plynx/skills/`)**:
   Keep both `SKILL.md` files under ~12 lines with **no** duplicated schema rules so all authoritative guidance lives in `plynx agent-guide`:
   - **`packages/plynx/src/plynx/skills/plynx-create-workflow/SKILL.md`** (*Builder: workflows, custom Node Packs & debugging*):
     - Frontmatter: `name: plynx-create-workflow`, `description: Create, edit, validate, and debug PLynx YAML workflows and custom Node Packs in this workspace.`
     - Body steps:
       1. Discover existing operations progressively before writing code: `plynx ops --packs`, then `plynx ops --pack <pack>` and `plynx ops <op_id> --json`.
       2. Read workflow authoring and debugging rules: `plynx agent-guide --section workflow`.
       3. **Before creating or modifying any Node Pack in `custom_packs/`**, run `plynx agent-guide --section pack` first (covers `uv lock`, static AST literal rules, `SideEffect`, ≥2-shape `pytest`, and maintaining a concise `[project].description` in `pyproject.toml`).
       4. Validate with `plynx validate <workflow.yaml>`. Create a workspace domain skill (`.agents/skills/<topic>/SKILL.md`) **only** when the user explicitly requests a repeatable slash command for a stabilized workflow.
   - **`packages/plynx/src/plynx/skills/plynx-run-workflow/SKILL.md`** (*Operator: run, answer checkpoints, review gates & resume*):
     - Frontmatter: `name: plynx-run-workflow`, `description: Run, supply inputs or checkpoint answers, review approval gates, and resume existing PLynx workflows in this workspace.`
     - Body steps:
       1. Read operator execution rules: `plynx agent-guide --section run`.
       2. Read the target `workflows/<name>.yaml` and inspect **only** its referenced ops (`plynx ops <op_id>... --json`) for unbound inputs and `side_effects`—do not dump all workspace packs.
       3. Execute with `plynx run --non-interactive ...` and handle exit code `2` (`WAITING_FOR_USER`) via `plynx runs <run_id> --json` and `plynx resume <run_id> --non-interactive ...`.
       4. **Never** pass `--approve-stage` or `--approve-patch` (or `--allow-side-effects`) without explicit human user confirmation first.

2. **`init_cmd` (`packages/plynx/src/plynx/cli/__init__.py`)**:
   - Iterate over all bundled PLynx skill directories under `packages/plynx/src/plynx/skills/plynx-*/SKILL.md` (`plynx-create-workflow`, `plynx-run-workflow`).
   - **Always write/overwrite** `<dest>/.agents/skills/<skill_name>/SKILL.md` with the installed wheel's bundled content (even if the file already exists). Never modify or delete non-`plynx-*` user skills in `<dest>/.agents/skills/`.
   - **Conditional Claude Code mirroring**: Check whether `(dest / ".claude").is_dir()` or `(dest / "CLAUDE.md").is_file()` (also check `git_root` when `git_root == dest`). **Only if true**, also write/overwrite `<dest>/.claude/skills/<skill_name>/SKILL.md` for each bundled `plynx-*` skill. Do **not** create `.claude/` in repositories where neither `.claude/` nor `CLAUDE.md` exists.

3. **Packaging verification (`tests/test_wheel.py`)**:
   - Assert both `"plynx/skills/plynx-create-workflow/SKILL.md"` and `"plynx/skills/plynx-run-workflow/SKILL.md"` are present in built wheels (`packages/plynx/pyproject.toml` already includes `src/plynx/skills/**`).
   - Add CLI tests verifying: (a) `plynx init` overwrites stale `plynx-*` skills while leaving `.agents/skills/user-custom/SKILL.md` untouched, (b) `.claude/skills/` is NOT created in a clean directory, and (c) `.claude/skills/plynx-*/SKILL.md` IS written/updated when `.claude/` or `CLAUDE.md` exists.

---

### Task 2: Section-Scoped `plynx agent-guide` & Updated `docs/AGENT_GUIDE.md` Rules

**Problem:**
`plynx agent-guide` always prints all ~200+ lines across workflow authoring, pack coding, and run operations, diluting critical guardrails. Several operational loops (`[DRIFT]` graduation, CAS outputs vs. disk writes, `[project].description` maintenance, and non-interactive `resume` gates) also need crisp rules.

**What to change:**

1. **CLI flag (`packages/plynx/src/plynx/cli/__init__.py`, `agent_guide_cmd`)**:
   - Add `@click.option("--section", type=click.Choice(("workflow", "pack", "run")), default=None, help="Print only a specific section of the agent reference.")`.
   - When `--section` is `None`, print the full `AGENT_GUIDE.md` (strip any internal HTML section comments if used, or slice cleanly by section markers).
   - Section mapping:
     - `workflow`: Quick Authoring Loop + CLI summary + Workflow Design & Granularity Heuristics + `workflow.yaml` Schema + Agentic Execution & Dynamic DAG Repair + `[DRIFT]` Graduation + Debugging Failed Nodes (`run-node`).
     - `pack`: Adding & Maintaining a Custom Node Pack (`pyproject.toml`, `[project].description`, `uv lock`, AST literal constraints, `SideEffect`, `Url`, variadic inputs, `workdir/` rules, `checkpoint` / `checkpoint_batch`, `warn()` vs. raising, `AgentOp` Choice A/B, ≥2-shape `pytest`, caching).
     - `run`: Operator Execution Loop (locating workflows via `plynx.yaml` `workflows:` / `workflows/`, reading target YAML + querying only referenced ops with `plynx ops <op_id>... --json`, exit codes `0`/`1`/`2`/`130`, inspecting open `checkpoints` and `stage_gates` via `plynx runs <run_id> --json`, resolving them with `plynx resume <run_id> --non-interactive` flags, mandatory human confirmation before `--approve-stage` / `--approve-patch`, and surfacing `[DRIFT]` alerts without silently editing baseline YAML).

2. **Required rule additions in `docs/AGENT_GUIDE.md`** (concise, zero fluff):
   - **Expose CAS Outputs Directly (No Unrequested Local Disk Exports)**: When an operation already produces a typed file (`MarkdownFile`, `JsonFile`, `CsvFile`, `TextFile`, `ImageFile`, `PdfFile`, `AudioWav`), feature `$<node>.<port>` directly in `stages.<stage_id>.outputs:`. Do **not** write custom ops that export/copy artifacts to workspace paths, return raw `str` file paths, or chain redundant file-copy nodes unless the user explicitly asks to export files to a local disk path.
   - **Maintain Concise, Accurate Pack `[project].description`** (in `pack` section): Every Node Pack's `pyproject.toml` must define `[project] description = "..."` as **one accurate single-line sentence (`<= 120` chars)** summarizing the concrete operations in that pack (never generic filler like `"Add your description here"`). Whenever creating a pack **or adding, renaming, or removing operations** in an existing pack, update `[project].description` in the same edit.
   - **`[DRIFT]` Alert Handling**:
     - In `run` section: If `plynx runs` or `plynx runs --stats` prints `[DRIFT]`, report it to the user and ask whether they want to promote the recurring repair into baseline `workflows/<name>.yaml`; never mutate baseline YAML automatically during a run task.
     - In `workflow` section: When asked to resolve `[DRIFT]`, compare `.plynx/runs/<run_id>/workflow.snapshot.yaml` against `workflows/<name>.yaml`, fold the proven adapter node/wiring into the baseline workflow, and run `plynx validate`.

---

### Task 3: Progressive Pack & Op Discovery (`plynx ops`) + Compact `stage_context.json`

**Problem:**
`plynx ops --json` already exceeds ~120 KB across 5 packs, plain `plynx ops` prints full multi-line docstrings (`Args: ...`) into 1,500-char rows, and `scheduler.py` (`_write_stage_context_sync`) embeds full `op.model_dump(mode="json")` for every workspace op inside `stage_context.json["registered_ops"]`, risking file-read truncation for `StageSupervisor`.

**What to change:**

1. **Pack descriptions in `PackRegistry` (`packages/plynx/src/plynx/registry/pack_registry.py`)**:
   - Parse `[project].description` (`str`, stripped; `""` if absent) from each discovered pack's `pyproject.toml` via `tomllib` and expose pack summaries on `OpRegistry` / `PackRegistry` (e.g. `list_packs()` or `pack_descriptions: Mapping[str, str]`; provide matching default/method on `OpRegistry` protocol and `tests/fakes/fake_registry.py`).
   - Bump `CACHE_SCHEMA_VERSION` and include `"plynx_version": __version__` in `.plynx/registry_cache.json` so AST/pack metadata refreshes automatically across `plynx` upgrades.

2. **`plynx ops` progressive CLI flags (`packages/plynx/src/plynx/cli/__init__.py`, `ops_cmd`)**:
   - Signature:
     - Optional positional `op_ids`: `@click.argument("op_ids", nargs=-1)` — filter to matching `<pack>/<module>:<Name>` IDs (also accept bare `<Name>` when it uniquely matches one registered op; exit `1` with a clear `stderr` error if an ID is unknown or ambiguous).
     - `@click.option("--packs", "list_packs_only", is_flag=True, default=False, help="List discovered Node Packs, op counts, and descriptions.")`
     - `@click.option("--pack", "pack_filters", multiple=True, help="Filter operations to specific pack name(s).")`
     - Keep `--json`.
   - `--packs` output:
     - Table columns: `PACK`, `OPS` (e.g. `2 (DetectLanguage, TranslateText)` — list up to 5 op names, `+N more` if larger), `CATEGORIES`, `DESCRIPTION` (`pyproject.toml` `[project].description` or `"-"`).
     - `--packs --json`: JSON list of `{"pack": str, "op_count": int, "ops": list[str], "categories": list[str], "description": str}`.
     - Emit a non-blocking `stderr` warning for any non-`standard_io` pack whose `description` is empty, contains newlines, exceeds `140` chars, or lowercased matches `"add your description here"` / `"todo"`.
   - Plain `plynx ops` table formatting:
     - Format `DESCRIPTION` as a **1-line summary**: take the first paragraph / line of `op.description` (whitespace-collapsed; if `> 100` chars, truncate to `97` chars + `"..."`). Full `description` remains intact in `plynx ops [OP_IDS...] [--pack P] --json`.

3. **Compact `stage_context.json` (`packages/plynx/src/plynx/engine/scheduler.py` & `packages/plynx-sdk/src/plynx_sdk/agent.py`)**:
   - In `_write_stage_context_sync`:
     - Add `"packs": [{"pack": name, "op_count": count, "description": desc}, ...]`.
     - Compact each entry in `"registered_ops"` to:
       ```json
       {
         "id": "pack/mod:Op",
         "pack": "pack",
         "category": "Category",
         "side_effects": "none",
         "allow_extra_inputs": false,
         "inputs": [{"name": "text", "type": "str", "media": null, "required": true}],
         "outputs": [{"name": "out", "type": "file", "media": "text/markdown"}],
         "summary": "One-line summary from docstring."
       }
       ```
       (Preserve `agent_role` if non-null so validators can identify `AgentOp`s.)
   - Update the `stage_context.json` hint in `packages/plynx-sdk/src/plynx_sdk/agent.py` (`_build_full_turn_prompt`) to note that `registered_ops` contains compact schemas and `plynx ops <op_id> --json` can be run if full `options`/`min`/`max`/`default` metadata is needed.

---

### Task 4: Non-Interactive `plynx resume` Flags (`--set`, `--input`, `--approve-stage`, `--approve-patch`, `--reject-patch`)

**Problem:**
`plynx resume` only accepts `--answer` / `--answers` (node checkpoints). In `--non-interactive` mode, an agent cannot supply missing stage inputs (`StageGateKind.INPUT`) or approve a `require_approval: true` stage gate (`StageGateKind.APPROVAL`), causing `plynx resume --non-interactive` to exit `2` indefinitely.

**What to change (`packages/plynx/src/plynx/cli/__init__.py`, `resume_cmd`):**

1. Add options to `plynx resume <run_id>`:
   - `--set` (`set_pairs`, `multiple=True`, `"Set scalar input (node.port=value)."`)
   - `--input` (`input_pairs`, `multiple=True`, `"Set file/dir input (node.port=path)."`)
   - `--approve-stage` (`approve_stages`, `multiple=True`, `"Approve a waiting stage approval gate (<stage_id>)."`)
   - `--approve-patch` (`approve_patches`, `multiple=True`, `"Approve a waiting stage validator graph patch (<stage_id>)."`)
   - `--reject-patch` (`reject_patches`, `multiple=True`, `"Reject a waiting stage validator graph patch (<stage_id>)."`)
2. Behavior before calling `scheduler.resume(resolved_id, options=opts)`:
   - Load the run's current `RunState` (`store.get_run_state(resolved_id)`) and active workflow snapshot (`load_workflow(store.run_dir(resolved_id) / "workflow.snapshot.yaml")`).
   - Parse `--set` and `--input` identically to `run_cmd` (against the snapshot workflow and `registry`). Pass merged `run_inputs` into `SchedulerOptions(run_inputs=...)` (and ensure `scheduler.resume()` persists new/changed `base_opts.run_inputs` via `store.update_run_inputs`).
   - If any `StageGateKind.INPUT` gate on the run is currently `StageGateStatus.WAITING` and `--set` / `--input` supplies inputs satisfying that stage's fields (`get_stage_fields` / `gate.fields`), validate via `resolve_stage_inputs(...)` and mark the gate approved via `store.approve_stage_gate(resolved_id, stage_id, kind=StageGateKind.INPUT, occurrence_id=gate.occurrence_id, inputs=values, sources=sources, submitted=submitted_for_stage, source="cli")`.
   - For each `<stage_id>` in `--approve-stage`: verify an open `StageGateKind.APPROVAL` gate with `status == StageGateStatus.WAITING` exists on `<stage_id>` (if not, print an error to `stderr` and `sys.exit(1)`), then call `store.approve_stage_gate(resolved_id, stage_id, kind=StageGateKind.APPROVAL, occurrence_id=gate.occurrence_id, source="cli")`.
   - For `--approve-patch <stage_id>` / `--reject-patch <stage_id>`: reject with `sys.exit(1)` if the same `<stage_id>` appears in both; locate the open (`answer is None`) patch confirmation checkpoint (`options == ["Approve Patch", "Reject"]`) on `stage_validator_node_id(stage_id)` (`__stage_validator__<stage_id>`), erroring (`sys.exit(1)`) if none is open, and record `"Approve Patch"` or `"Reject"` in `answers[f"{val_nid}.{cp.checkpoint_id}"]`.
3. Add integration tests in `tests/` covering `--non-interactive` pause (`exit 2`) -> `plynx resume --non-interactive` completion (`exit 0`) for: (a) a missing stage `input` gate via `--set`/`--input`, (b) a `require_approval: true` gate before a `SideEffect.WRITE` op via `--approve-stage`, and (c) a `StageSupervisor` `confirm` patch via `--approve-patch` and `--reject-patch`.

---

### Task 5: Static `plynx validate` Lint Warnings

**Problem:**
Prompt guidance alone does not give mechanical feedback when an author declares raw `str` file-path outputs instead of typed CAS files, or leaves placeholder `[project].description` metadata in a custom pack.

**What to change (`packages/plynx/src/plynx/workflow/validator.py` & `tests/test_validator.py`):**

All checks below must emit `ValidationIssue(severity="warning", ...)` (non-blocking: `plynx validate` still exits `0` when there are no `error` issues, and existing `standard_io` / `FakeRegistry` tests continue passing with zero false positives):

1. **Path-like `str` output ports on custom ops**:
   - For each node's resolved `OpEntry` where `op.pack != "standard_io"`: inspect `op.outputs`.
   - If `out_port.type == "str"` and `out_port.media is None` (do **not** warn on `Url`, which has `media == "text/uri-list"`) and `out_port.name.lower()` is in `{"path", "filepath", "file_path", "output_path", "out_path", "dir_path"}` or ends with `("_path", "_filepath", "_dir")`:
     - Emit a `warning` on `node_id` advising typed CAS output annotations (`TextFile`, `MarkdownFile`, `JsonFile`, `CsvFile`, `ImageFile`, `Path`, or `Directory`) instead of a raw `str` path so PLynx caches and previews the artifact.
2. **Custom pack `[project].description` hygiene**:
   - Alongside `_check_pack_lockfiles`: for each referenced non-direct-builtin pack whose `pack_dir` exists in `discovered_packs` **and** `(pack_dir / "pyproject.toml").is_file()` exists (skip synthetic unit-test packs without `pyproject.toml` on disk):
     - Parse `[project].description`. Emit a `warning` if `description` is missing/empty, contains `\n` or `\r`, has `len(description) > 140`, or `description.strip().lower()` is in `{"add your description here", "add your description here.", "todo"}`.
   - Verify all packs in `builtin_packs/` and `examples/custom_packs/` pass with zero warnings.

---

### Task 6: Offline-Safe Cached PyPI Update Notifier (`.plynx/update_check.json`)

**Problem:**
Agents and interactive CLI users have no zero-latency way to learn that a newer `plynx` release is available on PyPI without risking offline hangs, `$HOME` sandbox permission errors, or broken `--json` pipes.

**What to change:**

1. **New module `packages/plynx/src/plynx/cli/update_check.py`** (stdlib only):
   - **Cache path & workspace guard**: `cache_path = workspace_root / ".plynx" / "update_check.json"`. **Only** read or spawn a refresh when `(workspace_root / ".plynx").is_dir()` already exists—never create `.plynx/` outside `plynx init`.
   - **Opt-out & test guards**: Return `None` immediately (no file I/O, no subprocess) when any of `NO_UPDATE_NOTIFIER`, `CI` (truthy: `"1"`, `"true"`, `"yes"`), or `PYTEST_CURRENT_TEST` (unless overridden in unit tests via explicit parameter) is set in `os.environ`.
   - **Version comparison**: Read installed version via `importlib.metadata.version("plynx")`. Parse release versions into numeric tuples (ignore PyPI pre-releases containing `a`, `b`, `rc`, `dev` unless the installed version is itself a pre-release). Return an update notice string **only** when `installed_tuple < latest_tuple` (so upgrading `plynx` immediately suppresses the notice without waiting for TTL expiry).
   - **24h TTL (`86400` seconds) & 0 ms detached refresh**:
     - Read `update_check.json` (`{"checked_at": float, "latest_version": str}`) in `<1ms` if present.
     - If missing or `now - checked_at >= 86400`: spawn a detached background child `[sys.executable, "-m", "plynx.cli.update_check", str(cache_path)]` (`stdin=DEVNULL`, `stdout=DEVNULL`, `stderr=DEVNULL`; `start_new_session=True` on POSIX, `CREATE_NO_WINDOW | DETACHED_PROCESS` creationflags on Windows; swallow `OSError`).
     - In `if __name__ == "__main__":`: query `https://pypi.org/pypi/plynx/json` via `urllib.request.urlopen(..., timeout=1.5)`. Extract `data["info"]["version"]` (if stable release). On **any** exception (`URLError`, `TimeoutError`, `OSError`, `ValueError`, `KeyError`), preserve any prior `latest_version` (or `""`), still update `checked_at = time.time()` via `atomic_write_text` so offline machines do not re-spawn on every command, and exit `0` silently.

2. **Strictly scoped output (`packages/plynx/src/plynx/cli/__init__.py`)**:
   - **Agent sessions (`plynx agent-guide` on `stdout`)**: Regardless of TTY, if an update is available, prepend at the top of `stdout`:
     ```markdown
     > **Note:** PLynx v<latest> is available (installed: v<installed>). Let the user know they can upgrade (`uv tool upgrade plynx` or `pip install -U plynx`); do NOT upgrade automatically without asking.

     ```
   - **Interactive human sessions (`init`, `run`, `resume`, `runs`, `ui` on `stderr`)**: Emit a 1-line notice to `stderr` **only** when `sys.stderr.isatty()`, `not effective_non_interactive`, and `not as_json`:
     `Note: PLynx v<latest> is available (installed: v<installed>). Upgrade with: uv tool upgrade plynx`
   - **Never** print update notices on `validate`, `ops`, `run-node`, `clean`, `--json`, or non-TTY streams.

3. **Unit tests (`tests/test_update_check.py`)**:
   - Test version tuple comparison (newer, equal, local newer, pre-release filtering, immediate suppression after upgrade).
   - Test no `.plynx/` directory created when absent.
   - Test offline/timeout failure in background worker exits `0`, preserves prior `latest_version`, updates `checked_at`, and emits nothing to `stdout`/`stderr`.
   - Test `NO_UPDATE_NOTIFIER=1` and `CI=1` suppression, `agent-guide` banner presence, and zero output on `ops --json`.

---

### Task 7: Documentation Sync & Verification

1. Update matching documentation in the same change:
   - `docs/PROTOCOL.md`: `plynx init` skill refresh + conditional `.claude/skills/`, `plynx agent-guide --section`, `plynx ops` (`--packs`, `--pack`, `[OP_IDS...]`), `plynx resume` (`--set`, `--input`, `--approve-stage`, `--approve-patch`, `--reject-patch`), compact `stage_context.json` (`packs`, `registered_ops`), and `.plynx/update_check.json`.
   - `docs/ARCHITECTURE.md` & `README.md` / `packages/plynx/README.md`: 2 bundled skills (`plynx-create-workflow`, `plynx-run-workflow`) in workspace layout and updated CLI flags.
   - `CHANGELOG.md`: record changes under `## [Unreleased]`.
2. Run and pass every check from repository root:
   ```bash
   uv run ruff check
   uv run ruff format --check
   uv run mypy
   uv run pytest
   uv run python scripts/gen_ts_types.py --check
   uv run python scripts/build.py
   uv run pytest tests/test_wheel.py
   ```
