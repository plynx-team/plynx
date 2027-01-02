# AGENTS.md (PLynx)

Instructions for AI coding agents working on the PLynx codebase.

## Philosophy

- **Code-first workflows and operations.** Workflows are plain YAML; operations are plain Python (`Op` or `@op`). Both are Git-friendly, diffable, and easy to read.
- **Reuse over reinvention.** Build small, general-purpose operations that compose cleanly. Do not overfit core code or built-in packs to one demo use case.
- **Minimal abstractions.** Use standard library and built-in data structures first. Add a class, protocol, or layer only when current features clearly require it. Code must stay readable by humans.
- **Human-friendly workflows.** Users should understand, run, and debug workflows without fighting graph clutter or opaque runtime errors. Listen to real user feedback and simplify friction.
- **Docs match code.** Every change to behavior, CLI flags, API models, schemas, or file layout must update the matching doc in the same commit. Stale docs are bugs.

## Read First

1. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — module boundaries, invariants, non-goals.
2. [docs/PROTOCOL.md](docs/PROTOCOL.md) — exact wire formats, YAML schema, REST API, CLI, SQLite tables.
3. [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md) — authoring and debugging reference for workflows and operations. Edit this source for `plynx agent-guide`. Editable installs read it directly, and the build includes it in the wheel.

## Code Structure

- `packages/plynx-sdk/src/plynx_sdk/` — zero-dependency SDK (`Op`, `@op`, types, `checkpoint()`, `progress()`, `saved_items()`, `protocol.py`, child-process `harness.py`). Stdlib only.
- `packages/plynx/src/plynx/` — core engine and CLI:
  - `workflow/` — YAML workflow models and static DAG validator.
  - `registry/` — static AST op extractor (`extractor.py`) and pack discovery (`pack_registry.py`).
  - `engine/` — `graphlib` scheduler, local `uv` runner, env loader, process-group kill.
  - `cas/` — content-addressed blob store, cache keys, input materialization, output ingestion, GC.
  - `store/` — SQLite run/node/checkpoint/cache store and append-only `events.jsonl`.
  - `server/` — FastAPI REST + SSE server and bundled static UI.
  - `cli/` — Click CLI (`validate`, `run`, `reset`, `duplicate`, `resume`, `run-node`, `runs`, `ops`, `clean`, `ui`, `init`, `agent-guide`) and cached PyPI update notifier (`update_check.py`).
  - `skills/` — bundled agent skills (`plynx-create-workflow`, `plynx-run-workflow`).
  - `api_models.py` — Pydantic models that generate `ui/src/api/types.gen.ts`.
- `builtin_packs/` — core domain-agnostic packs shipped in the `plynx` wheel (`standard_io` only).
- `examples/` — optional demo packs (`examples/custom_packs/`) and showcase workflows (`examples/workflows/`).
- `ui/` — React + TypeScript + Vite web app (Stepper + Graph editor + Run inspector). Builds into `packages/plynx/src/plynx/static/`.
- `scripts/` — `gen_ts_types.py`, `build.py`.
- `tests/` — pytest unit, integration, e2e, and wheel smoke tests.

## Hard Rules

- **Keep dependencies light.** `plynx-sdk` must have zero third-party dependencies. Core `plynx` keeps only lightweight CLI/HTTP/YAML packages. Heavy libraries belong only in isolated Node Packs.
- **Detached, context-free operations.** Outside `tests/`, never hardcode workflow-specific CSV/JSON keys, strings, lookup tables, survey options, or toy heuristics inside an operation. Design and unit-test generic ops on ≥2 synthetic input shapes before wiring a workflow, pass variable schema/context via simple typed input ports (never YAML expression DSLs; fixed vendor API schemas in dedicated API packs are fine), and use real libraries in isolated Node Packs or `AgentOp` when general or unstructured capability is required.
- **100% accurate descriptions.** An operation's `TITLE`, docstring, and port names must state concisely and accurately what the code actually does for arbitrary inputs. Never claim general capabilities (such as language detection or translation) unless the implementation genuinely performs them on any valid input.
- **`self.warn()` vs. raising (`FAILED`).** Use `self.warn(...)` only when an operation still produces valid output and downstream can proceed if unguarded (giving an optional `on_anomaly` stage validator a signal to inspect). When an operation cannot fulfill its contract (e.g. missing OS tool or invalid input), raise an exception (`FAILED`) rather than returning fake fallback data; downstream stops and an `on_failure`/`on_anomaly` validator can inspect `stderr.log` and splice an alternative.
- **No test code in production packages.** Test fakes and demo fixtures live in `tests/`, never in `packages/plynx/src/`.
- **Cross-platform.** Support Linux, macOS, and Windows. Use `pathlib`, POSIX forward slashes in manifests/outputs, no OS-specific shell commands in core or built-in packs.
- **Types stay synced.** After changing `api_models.py` or `workflow/models.py`, run `uv run python scripts/gen_ts_types.py` and commit `ui/src/api/types.gen.ts`.
- **Stage handoff and repairs.** Label exposed inputs, feature meaningful results, and validate changes to nodes or ports referenced by a stage. Reuse compatible completed outputs for repair inputs. Ask for and validate missing values before proposing a patch. Retarget featured outputs explicitly with `retarget_stage_outputs` when the producer changes.
- **Concise technical English.** Write comments, docstrings, and docs in short, clear, standard engineering English. Avoid fluff and marketing language. Keep one fact in one place.
- **Do not guess.** If a spec or product call is unclear, stop and ask the owner.

## Verification (Before Every Commit)

Run from the repository root:

```bash
uv run ruff check
uv run ruff format --check
uv run mypy
uv run pytest
uv run python scripts/gen_ts_types.py --check
```

If `ui/` changed:

```bash
cd ui && npm run lint && npm run typecheck && npm test
```

If packaging or `builtin_packs/` changed:

```bash
uv run python scripts/build.py
uv run pytest tests/test_wheel.py
```

## Definition of Done

1. Acceptance criteria for the task pass.
2. All checks above pass.
3. Matching docs (`README.md`, `PROTOCOL.md`, `ARCHITECTURE.md`, guides, or `AGENTS.md`) are updated if behavior or structure changed.
