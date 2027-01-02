# Architecture (PLynx v2.5.0)

Rigid reference. No philosophy. Exact formats are in [PROTOCOL.md](PROTOCOL.md).

## What it is

A local-first workflow engine. A workflow is a static DAG in `workflow.yaml`. Each node runs as a separate OS process inside an isolated `uv` environment. Outputs are content-addressed and cached. A browser UI shows the DAG as a Stepper (default) or an editable Graph. Single user. No database server.

## Directory layout

```text
AGENTS.md
pyproject.toml            uv workspace (members: packages/*, builtin_packs/*)
uv.lock                   development workspace lock
plynx.yaml                repository workspace configuration
docs/                     these instructions
scripts/                  repo tooling (build.py, gen_ts_types.py)
tests/                    end-to-end tests (cross-package)
examples/                 public workflows, samples, and demo packs
  custom_packs/<pack>/    standalone uv project with its own uv.lock
packages/
  plynx-sdk/              stdlib-only. Imported inside node environments.
    pyproject.toml
    src/plynx_sdk/
      __init__.py         exports Op, AgentOp, StageValidatorOp, op, warn, set_run_title, Media, Range, Directory, checkpoint types, protocol enums
      op.py               Op base class and @op decorator
      agent.py            AgentOp, StageValidatorOp, turn schema generation, output materialization, agent_turns.json
      adapters.py         non-interactive CLI coding harness adapters (claude, cursor-agent, codex, gemini, opencode, goose, aider, custom, mock)
      types.py            semantic media aliases (PdfFile, AudioWav, ...)
      protocol.py         IPC manifest dataclasses (inputs/outputs/checkpoint/agent_turns/graph_patch) and StrEnum constants
      harness.py          child entrypoint: python -m plynx_sdk.harness
      checkpoint.py       CheckpointInterrupt, checkpoint() / checkpoint_batch() replay logic
      anomaly.py          warn() per-attempt warning collection
      run_title.py        set_run_title() per-attempt display metadata
      progress.py         progress() bar: shared state, rate limit and log lines
      saved_items.py      saved_items(): finished items of a batch operation, file lock and items.json
      log_mux.py          framed stdout/stderr, agent and progress lines for the engine
  plynx/                  engine, CLI, server
    pyproject.toml
    src/plynx/
      cli/                click commands: run, validate, reset, duplicate, resume, run-node, runs, ops, clean, ui, init, agent-guide; update_check.py
      skills/             bundled thin agent shims (plynx-create-workflow, plynx-run-workflow)
      workflow/           workflow.yaml models (pydantic), loader, writer, validator, snapshot mutation guardrails (mutation.py)
      registry/           static AST extraction, registry cache, workspace discovery
      engine/             scheduler, executor, runner, procgroup
      store/              SQLite access, run directories, event log, baseline drift & stats telemetry (telemetry.py)
      cas/                blob store, hashing, cache key, GC of blobs and saved items
      local_uri.py        workspace-relative resolution for filesystem references
      server/             FastAPI app, routes (ops, runs, workflows), state, REST, SSE
      _files.py           stdlib-only atomic file writes shared by the store and notifier
      config.py           plynx.yaml workspace config loader
      api_models.py       pydantic models for REST/SSE (source of TypeScript types)
      static/             built UI (generated, gitignored)
ui/                       React + TypeScript + Vite
  src/
    api/                  generated types + REST/SSE client
    components/           common UI components, PortInput, SearchBar, FeatherIcon
    graph/                React Flow editor, palette, inspector, nodes
    stepper/              Stepper view, stage cards, checkpoint cards
    previewers/           artifact previewers
    widgets/              sandboxed typed-value widget host and schema fallback
    router/               view router and navigation
builtin_packs/            Node Packs shipped with plynx (tracked)
  standard_io/            pyproject.toml, src/standard_io/ (stdlib-only, bundled in wheel)
custom_packs/             user packs (gitignored, .gitkeep tracked) — only in workspaces
```

A **workspace** is a user project directory. Its root is discovered by scanning upward for:
1. Nearest ancestor containing `.plynx/` or `plynx.yaml`.
2. Nearest ancestor containing `.git/`.
3. Nearest ancestor containing `pyproject.toml` (excluding `custom_packs/`).
4. Falling back to the working directory.

Workspace layout:

```text
plynx.yaml                optional config
workflows/**/*.yaml       workflows
workflows/.<name>.layout.json   Graph coordinates (sidecar, UI-owned)
custom_packs/                   user packs (searched after the packs shipped inside the plynx wheel)
.agents/skills/                 workspace skills refreshed by plynx init (plynx-create-workflow, plynx-run-workflow; mirrored to .claude/skills/ when .claude/ or CLAUDE.md exists)
.env                      secrets (gitignored)
.plynx/                   runtime state (gitignored)
  plynx.db                SQLite
  runs/<run_id>/          run directories
  cache/blobs/ab/ab12...  content-addressed blobs
  cache/items/<hash>/     saved items of batch operations, with <hash>.lock beside the folder
  envs/<pack>-<hash>/     uv virtual environments
  tools/<pack>/bin/       optional locally prepared native commands
  registry_cache.json       AST cache scoped to the extraction schema and PLynx version
  uploads/                 explicitly uploaded files and isolated folder trees
  update_check.json       24h-cached PyPI release check
```

## Stack

| Area | Choice |
|---|---|
| Python | >= 3.11. Windows, macOS, Linux. |
| Packaging | `uv` workspace. Dist names `plynx` and `plynx-sdk`, version `2.5.0`. |
| SDK dependencies | stdlib only. Wire models are `dataclasses`. |
| Engine dependencies | `pydantic>=2` (workflow, REST, SSE models), `fastapi`, `uvicorn`, `click`, `ruamel.yaml` (round-trip YAML writes), `python-multipart` (file uploads). |
| Scheduling | `graphlib.TopologicalSorter` + `asyncio` + `asyncio.Semaphore(concurrency)`. |
| Child processes | `uv run` (or `sys.executable -B` for stdlib-only built-in packs), one per node attempt, in its own process group. |
| State | SQLite (WAL) via stdlib `sqlite3`, called through `asyncio.to_thread`. |
| Lint / types / tests | `ruff`, `mypy --strict`, `pytest`. |
| UI | Vite, React, TypeScript strict, Tailwind, `@xyflow/react`, `dagre`. No component library. |
| UI types | Generated from the pydantic JSON Schema (`scripts/gen_ts_types.py`). Never hand-written. |

## Invariants

1. `plynx-sdk` imports only the standard library. Node environments never install `plynx`.
2. `workflow.yaml` holds logic only. No coordinates, no sizes. Layout lives in the sidecar.
3. Every node runs in its own process. Only files and JSON cross a process boundary. No in-memory objects.
4. SQLite and files on disk are the ground truth. SSE events are push notifications that can be lost.
5. Resume reuses completed outputs within a run. An explicit node reset reopens the selected roots and affected consumers and validators under the same run ID. Independent completed branches retain their results and execution records.
6. A fresh run starts with empty node directories. Pending cacheable nodes can use the shared cache. Selected reset roots bypass lookup through checkpoint pauses until their next success. Cleanup and budget eviction retain blobs referenced by active and archived attempt manifests.
7. Paths in node manifests are relative to the node directory, use `/`, and never contain `..`.
8. Times are UTC float seconds (`time.time()`).
9. Files shared between processes are written atomically (write temp, then `os.replace`).
10. Secrets live in `.env` or the host environment. They are never written to snapshots, manifests, logs by the engine, or the database.
11. Workflows are strict DAGs. Inter-stage edges go forward only.
12. Node outputs enter the blob store read-only. Materialized artifact inputs are read-only. URI inputs use the referenced filesystem object's permissions.
13. Engine code is split so that only `engine/procgroup.py` contains OS-specific process-tree code.
14. Every seam has a typed definition (dataclass, pydantic model, or generated TypeScript type) before its implementation.
15. The server binds to `127.0.0.1` and has no authentication, because it can run arbitrary code. Binding elsewhere is a non-goal.

Named pack records travel as ordinary JSON scalars. Registry discovery reads the pack’s `types.py` and checks renderer assets without importing pack code. Only the harness imports the Python declarations.

## Executors

The engine talks to a node through the `Executor` protocol in `plynx/engine/executor.py`:

| Method | Meaning | v2.5.0 |
|---|---|---|
| `run(request) -> NodeResult` | Execute a node now, in this machine, and wait. | `LocalExecutor` implements it. |
| `launch(request) -> LaunchHandle` | Hand a node to an external engine and return immediately. | Signature only. Raises `NotImplementedError`. |

`plynx run` calls `LocalExecutor` in the same process. No server is needed. `plynx ui` runs the same engine inside the server process when a run is started from the browser.

## Who owns a run

One operation owns a run at a time. A SQLite write transaction checks eligibility and records a fresh token and PID. The API passes the token from the request to its background scheduler. CLI resume and automatic resume use the same claim. Only the matching token can release it.

- **Watching:** the server tails `.plynx/runs/<run_id>/events.jsonl` and the log files and emits SSE. A run started from the CLI is visible in the UI.
- **Answering and cancelling:** a client writes the answer or `cancel_requested` row. The owner polls SQLite every 200 ms. First answer wins (`UPDATE ... WHERE answer IS NULL`).
- **Waiting scheduler handoff.** Reset, duplication and rename can reserve a waiting scheduler's next release. The reservation blocks new dispatch and form submissions while the scheduler exits its checkpoint and stage waiters. Their unanswered occurrences stay open. The acquiring operation checks eligibility again on acquisition and reset recomputes its confirmed plan while holding the claim.
- **Dead owner.** Server startup and `plynx runs` mark an active run with a dead scheduler `FAILED` (`engine_died`). They clear abandoned handoff reservations and preparation claims while preserving decisions.

## Statuses (single source)

| Entity | Values |
|---|---|
| Node | `PENDING`, `BUILDING_ENVIRONMENT`, `RUNNING`, `WAITING_FOR_USER`, `SUCCESS`, `FAILED`, `CANCELED`, `BLOCKED` |
| Run | `PENDING`, `RUNNING`, `WAITING_FOR_USER`, `SUCCESS`, `FAILED`, `CANCELED` |

`BLOCKED` means a dependency is `FAILED` or `CANCELED`. A run is `WAITING_FOR_USER` when nothing is running and at least one checkpoint or stage approval is open. A cache hit is `SUCCESS` with `cache_hit = true`.

## Non-goals (do not build)

- MongoDB, Flask, Docker, Docker Compose, Kubernetes, Celery, Redis, any database server.
- Users, login, tokens, IAM, multi-user isolation.
- S3, GCS, SSH or any remote artifact storage.
- Distributed workers, worker server, `launch` implementation.
- Recursive sub-graphs, `include:`, templates, hubs, a node database.
- Dynamic fan-out (`map:`). Batching happens inside Python nodes with `Directory` or lists of paths.
- MCP server. It is in [TODO.md](TODO.md).
- API key vault, model selector, marketplace, `plynx pack install`.
- Tauri or desktop packaging.
- Real-time streaming or audio DSP inside the engine.
- Step debugger and breakpoints. (Checkpoints and stage approvals are not breakpoints.)
- Inline editing of output artifacts.
- Migration tools or compatibility with v1 workflows, runs, or databases.
- Backend graph layout (Graphviz, NetworkX).
- Any import of the legacy package.

## Key behaviors

- **Run titles.** A mutable display title is stored in SQLite and mirrored in the run manifest. Operation titles take effect on success, cache hit or checkpoint pause. Later updates win, with simultaneous updates applied in node ID order.
- **Cache key:** `sha256(op_entrypoint + file_sha256 + uv_lock_sha256 + inputs_hash + params_hash)`. Exact canonicalization in PROTOCOL.md. Identical output bytes end the cascade (early cutoff).
- **Checkpoints:** `self.checkpoint(...)` raises an interrupt on first call. The child writes `checkpoint.json` and exits 10. After an answer, the node is re-run from the top and the call returns the stored answer. See [guides/author_pack.md](guides/author_pack.md) for the idempotency rule. `self.checkpoint_batch([...])` asks several questions in one pause (one exit 10, one resume) and returns a map of question id to answer. A checkpoint answer is not remembered between fresh runs.
- **Warnings:** `self.warn(message)` records a non-fatal anomaly. The harness writes `warnings` to `outputs.json`, the engine copies them to `result.json`, and they are kept on cache hits. A warning never changes the exit code.
- **Stage declarations.** Workflow YAML owns ordered input and output declarations and their labels. Registry metadata supplies port types and defaults. Declarations are presentation metadata outside the graph and cache key. The run snapshot preserves the declarations used for inspection.
- **Stage input review:** The registry-backed stage descriptor drives the launch form, terminal prompt and waiting gate. SQLite stores the run review mode, effective input sources and gate occurrence ID. A conditional transaction accepts the values and resolves the matching open gate before dispatch.
- **Typed reviews.** A proposal reaches the child replay manifest only after the store commits it. Pack validation runs outside the SQLite write transaction. Resume checks source and dependency revisions and archives stale work through the node-reset journal. Declared review `sources` persist CAS descriptors or the canonical URI and filesystem identity of a bound `FileUri`; on open or expiry, `/api/v1/runs/{id}/reviews/{occurrence_id}/grants` issues short-lived, read-only media grants supporting byte-range streaming across open and archived decisions.
- **Typed widgets.** Built-in and custom packs serve packaged `mini` and `full` views through `/api/v1/widgets/...` into sandboxed `allow-scripts` iframes scoped per mount and field/occurrence. `PortInput`, `CheckpointCard`, output previews, and decision history share one host draft and fall back to the saved value and JSON schema when a renderer is absent, incompatible, or fails. Standalone HTML file artifacts keep their separate report viewer.
- **Widget context.** The registry reads static JSON context from widget declarations. The host combines it with any binding-specific context and sends it separately from the draft and default. Packs own domain rules for both ordinary inputs and typed checkpoints.
- **Widget styling.** `ui/src/widgets/widgetTheme.ts` resolves host CSS values into the public widget tokens. The frame bootstrap installs the v1 base stylesheet and tokens before rendering pack markup. Theme messages update CSS and native color scheme on the mounted document, retaining local interaction and media state.
- **Agent reference.** The CLI reads `docs/AGENT_GUIDE.md` in the checkout and the copy bundled by the Hatch hook in an installed wheel. The quick reference, task sections, and complete guide come from that source. The runnable RGB review uses the same `standard_io` operation discovery and installed asset loader as other built-in widgets.

- **Decision history.** SQLite orders occurrences across parallel nodes and both gate kinds. The store commits each answer with its resolution. Graph and Stepper use SSE to refresh the selected run. They share stage content for actions, recorded ports, activity and history. The run inspector keeps form drafts in memory by request occurrence across stage and view changes. The store upgrades older v2 databases in place and reconstructs partial history from surviving checkpoint and gate rows. Recorded inputs and results come from execution manifests, including cache hits.
- **Artifact inspection.** Graph and Stepper share the artifact dialog. Directory browsing derives folders from the existing result manifest. The server resolves individual files through the CAS. New tabs open browser-native media and sandboxed HTML directly. The React viewer handles other previewable files.
- **CLI resume decisions.** The CLI captures the open occurrence. After acquiring ownership and validating the snapshot, the scheduler resolves the matching gate or patch checkpoint. Partial input submissions and their sources are stored in SQLite and the run manifest.
- **Run duplication.** The CLI and API call the same store operation. The store claims an idle source, stages an independent child directory, and publishes all child rows together. Recovery removes unpublished files using the source's reserved child ID. The child inherits the accepted graph and completed output hashes. Its first decision names its parent. It owns fresh request occurrences, an event log and sanitized SDK replay state. The inspector opens the child after publication. The child uses the existing reset planner and resume scheduler.
- **Reset recovery.** The run owner journals the affected attempts, input overrides and sources before moving their files into per-node archives. One SQLite transaction supersedes their requests, clears the active results, saves edits and records a decision. It keeps all other inputs, and queues stage input review only for fields that need a new answer. The owner then synchronizes the manifest from SQLite. Its occurrence ID identifies the archive and lets recovery recognize a committed reset. The run stays idle in `PENDING` until explicit resume.
- **Saved items.** The engine computes an items hash beside the cache key and passes a folder path to the child. Only `plynx_sdk.saved_items` creates the folder, so other operations leave no files. One node owns a shared folder at a time. A file lock covers running processes, and the owner's node status covers a node that waits for an answer without a process. A second node gets a private folder in its run. The reset journal lists the shared folders of selected roots and moves them into the archive. Cleanup applies the same ownership rules and deletes a folder after success, after 14 days without use, or to stay within `cache.max_size`.
- **Reset planning.** The shared engine planner resolves editable inputs against the accepted snapshot, current registry and run state. It traces active data dependencies from selected roots and edited pending nodes and includes stage validators when their stage or an explicit input is affected. CLI and API apply the same confirmed plan. The engine checks its identifier and the acknowledged external writes against a fresh plan under the run claim. Both run inspection entry points keep one in-memory reset draft above Graph and Stepper. The inspector uses the server preview to show affected operations as pending and hide their active results and requests. The saved run and decision history stay intact until apply succeeds. Open inspectors follow run status events across reset and resume.
- **Stage gates:** `require_approval: true` pauses the run after all nodes of the stage reach `SUCCESS`, before any node of a later stage starts.
- **Stage validators & bounded dynamic snapshot reload:** `stages.<id>.validator` schedules a reserved stage-end node `__stage_validator__<id>`. When all stage nodes and explicit input producers hit the cache (no stage warnings, validator not selected for reset), or when `ValidatorMode` (`on_anomaly`, `on_failure`) is not triggered, the validator skips in 0ms without spawning a subprocess. When triggered (including intercepting a stage `FAILED` node before downstream stages block), the engine writes `stage_context.json` and runs the validator. Proposed `graph_patch.json` splices—as well as outer-agent edits to `.plynx/runs/<run_id>/workflow.snapshot.yaml` before `plynx resume`—are validated after worker quiescence against 4 guardrails (`plynx validate`, `PENDING`-only / immutable `SUCCESS` nodes, Lineage Preservation `U -> [New Subgraph] -> V`, and cumulative `max_injected_nodes`), written only to `workflow.snapshot.yaml` (never modifying `workflows/<name>.yaml` or layout sidecars), and dynamically reloaded into `TopologicalSorter`.
- **Patch recovery.** A run-local journal holds the validated snapshot until SQLite commits the applied-change receipt and node states. Resume reconciles the journal before dispatch. A validator starts its next repair at fresh turn and checkpoint indices.
- **Baseline drift detection:** `store/telemetry.py` compares `workflow.snapshot.yaml` against `.workflow.baseline.yaml`; when the same `(injected_op, upstream_op, downstream_op)` splice recurs in 3 of the last 5 runs of a workflow, `plynx runs`, `GET /runs`, and the UI surface a drift alert suggesting promoting the op into static `workflow.yaml`. A child discounts signatures already present on the same node in its inherited snapshot. Its original baseline still governs the patch budget.
- **Failure:** a failed node blocks only its dependents (unless intercepted and repaired or superseded by a stage validator). Independent branches finish. The run ends `FAILED` if unrepaired.
- **Cancel / timeout:** the whole process tree is killed. POSIX: `os.killpg`. Windows: `taskkill /T /F`. Both inside `procgroup.py`.
- **First run:** the engine emits `BUILDING_ENVIRONMENT` while `uv` creates an environment.
- **Environments:** `UV_PROJECT_ENVIRONMENT=.plynx/envs/<pack>-<hash(pyproject+lock)>`, and `uv run --frozen`. Stdlib-only built-in packs (`standard_io`) run directly with `sys.executable -B`, `PYTHONPATH` pointing to the pack source, and `PYTHONDONTWRITEBYTECODE=1` so packs inside `site-packages` stay read-only.
- **Pack code reuse:** one pack is one `uv` project; ops in a pack share helpers.
- **Example pack locks:** the root project lists example packs as editable development dependencies. Each example pack resolves the checked-out SDK by relative path. Refresh its lock with `uv lock --project examples/custom_packs/<pack>`.
- **Op definition:** a class (`Op`) or a function (`@op`). Both produce the same registry schema. Metadata must be literals so static AST reading works. See PROTOCOL.md "Op declaration subset".

## Architectural decisions

| # | Decision |
|---|---|
| 1 | SDK is stdlib-only with dataclass wire models. Pydantic is engine-only. TypeScript types are generated from pydantic. |
| 2 | Op reference in YAML: `op: <pack>/<module>:<Name>`, for example `standard_io/text:Concat`. |
| 3 | Environments live in `.plynx/envs/`, not in pack directories. |
| 4 | Artifact inputs are materialized as read-only hard links (or copies) under `inputs/<port>/<original_filename>` so file extensions survive. URI inputs travel as strings. |
| 5 | Directories are stored as a tree of file blobs and rebuilt on demand. |
| 6 | `events.jsonl` per run is the SSE source. SQLite polling is the cross-process bus. |
| 7 | CLI is `click`. UI uses Tailwind and native React state with no component library. |
| 8 | Exit 137 is dropped. Engine-initiated kill is `CANCELED`. Other non-zero exits or signals are `FAILED`. |
| 9 | `plynx run --no-cache` bypasses lookup for changes outside the cache key, such as dynamic imports or environment variables. |
| 10 | CI runs on Linux, macOS, Windows via GitHub Actions (`.github/workflows/ci.yml`). |
