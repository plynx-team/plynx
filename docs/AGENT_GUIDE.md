# PLynx User Agent Reference

Self-contained reference for AI coding agents working in a PLynx workspace. Print the full guide with `plynx agent-guide`, or load one section with `plynx agent-guide --section <workflow|pack|run>`.

## 1. Quick Authoring Loop

```bash
# 1. Initialize or refresh workspace skills (.plynx/, workflows/, custom_packs/, plynx.yaml, .agents/skills/)
plynx init

# 2. Discover packs and operation schemas progressively (avoid dumping every pack at once)
plynx ops --packs
plynx ops --pack standard_io
plynx ops standard_io/text:Concat --json

# 3. Statically validate workflow schema, ports, gates, and pack hygiene (exit 0 = ok, 1 = errors)
plynx validate workflows/my_flow.yaml

# 4. Execute non-interactively and inspect run telemetry
plynx run --non-interactive workflows/my_flow.yaml
plynx runs
plynx runs --stats
```

## 2. CLI Commands & Exit Codes

| Command | Purpose |
| :--- | :--- |
| `plynx init [dir]` | Initialize workspace and refresh bundled `plynx-*` skills in `.agents/skills/` (and `.claude/skills/` when `.claude/` or `CLAUDE.md` exists). |
| `plynx ops [OP_IDS...] [--packs] [--pack P] [--json]` | Progressive discovery: `--packs` lists packs and op counts; `--pack P` scopes to pack `P`; `[OP_IDS...]` filters by `<pack>/<module>:<Name>` or unique `<Name>`; `--json` dumps full schemas. |
| `plynx validate <workflow.yaml>` | Statically validate schema, DAG cycles, op IDs, port types/media, stage validators, approval gates, `uv.lock`, path-like `str` outputs, and pack descriptions. |
| `plynx run <workflow.yaml> [opts]` | Execute a workflow. Options: `--set node.port=val`, `--input node.port=path`, `--answer node.cp_n=val`, `--answers file.json`, `--concurrency N`, `--agent-provider <p>`, `--agent-model <m>`, `--max-injected-nodes N`, `--non-interactive`, `--no-cache`. |
| `plynx resume <run_id> [opts]` | Continue a failed, canceled, or waiting run, reusing completed outputs and validating `workflow.snapshot.yaml` edits. Options: `--set`, `--input`, `--answer`, `--answers`, `--approve-stage <stage>`, `--approve-patch <stage>`, `--reject-patch <stage>`, `--concurrency`, `--agent-provider`, `--agent-model`, `--max-injected-nodes N`, `--non-interactive`. |
| `plynx run-node <node_dir> [--op <op>] [--allow-side-effects]` | Re-run one node attempt in an isolated scratch copy without touching SQLite. Blocks `side_effects: "write"` ops unless `--allow-side-effects` is passed after user confirmation. |
| `plynx runs [run_id] [--limit N] [--workflow PATH] [--stats] [--json]` | List runs (with `[DRIFT]` alerts), inspect one run by ID or unique prefix, or report per-node stats and dynamic injections (`--stats`). |
| `plynx clean [--days 14] [--dry-run]` | Delete old unpinned runs and unreferenced cache blobs. |
| `plynx ui [--port 8080] [--host 127.0.0.1] [--no-browser]` | Start local web UI and REST/SSE API. |
| `plynx agent-guide [--section workflow\|pack\|run]` | Print full or section-scoped agent reference to stdout. |

Exit codes for `plynx run` and `plynx resume`: `0` (`SUCCESS`), `1` (`FAILED` or CLI/validation error), `2` (`WAITING_FOR_USER` on a checkpoint, missing input, patch confirmation, or stage approval gate in `--non-interactive` mode), `130` (`CANCELED`).

## 3. Workflow Design & Granularity Heuristics

Design for handoff: test one normal input, one unexpected recoverable input, and one case requiring human clarification. Label exposed `stages.<id>.inputs` for the operator and feature key results in `stages.<id>.outputs`. Give a stage supervisor the required outcome and acceptance evidence; reuse compatible completed outputs for repair inputs, ask a validator checkpoint with `repair_input: "<op>.<port>"` for missing scalar/choice values before proposing a patch, explain if a fresh file upload is needed, and retarget replaced featured results via `retarget_stage_outputs`.

1. **Reuse Before Authoring (`plynx ops --packs` first)**: Inspect built-in `standard_io` ops (including `AgentPrompt`, `AgentText`, `AgentJson`, `AgentBool`, `StageSupervisor`) and existing `custom_packs/` ops progressively (`plynx ops --packs` -> `plynx ops --pack <pack>` -> `plynx ops <op_id> --json`) before writing Python code.
2. **Detached, Honest Operations (Op-First, Never Overfit)**: Design and unit-test generic ops on **>=2 synthetic input shapes** *before* wiring `workflows/<name>.yaml`. Pass variable schemas/keys/prompts via typed input ports (raise `ValueError` listing available keys when missing); never hardcode workflow-specific strings/headers, invent untyped YAML expression DSLs, or over-abstract fixed vendor API schemas. Keep `TITLE` and docstrings 100% accurate for arbitrary inputs.
3. **Goldilocks Granularity (Typically 3–8 Nodes Across 2–4 Stages)**: Avoid 1-node monoliths (defeats Stepper visibility and intermediate caching) and 25 tiny micro-nodes (UI clutter and subprocess overhead). One node = one coherent step.
4. **Cache-Boundary Splitting**: Separate slow or non-deterministic steps (`AgentOp`, network I/O, parsing, rendering) from fast deterministic formatting so downstream tweaks hit `plynx-cache-1` in 0 ms.
5. **Declare `SIDE_EFFECTS` & Isolate External Writes Behind Approval Gates**: Separate preview/fetch steps (`SideEffect.NONE` or `SideEffect.READ`) from external mutations (`SideEffect.WRITE`, `CACHEABLE = False`). Place `WRITE` ops in a final stage preceded by a `require_approval: true` stage gate (`plynx validate` warns if unguarded).
6. **Safe Debugging by `side_effects`**: Inspect historical `.plynx/runs/<run_id>/nodes/<node_id>/{inputs.json,result.json}` and `logs/` read-only, run `plynx validate`, and check `side_effects` (`"none"` = replay freely; `"read"` = watch API/LLM cost; `"write"` = **never** pass `--allow-side-effects` or approve a pre-write gate without explicit human confirmation).
7. **Expose CAS Outputs Directly (No Unrequested Local Disk Exports)**: Declare explicit previewable output types (`MarkdownFile`, `JsonFile`, `CsvFile`, `TextFile`, `ImageFile`, `PdfFile`, `AudioWav`, `Url`; reserve `Directory` for dynamic `N`-file collections) and feature `$<node>.<port>` directly in `stages.<stage_id>.outputs:`. Do **not** write custom ops that export/copy artifacts to workspace paths, return raw `str` file paths, or chain redundant file-copy nodes unless the user explicitly asks to export files to a local disk path.

## 4. `workflow.yaml` Schema

```yaml
version: 1
name: example_flow
stages:
  prepare:
    title: "1. Prepare"
    require_approval: false
    outputs:
      - ref: $step_a.text
        label: Greeting
    validator:
      op: standard_io/agent:StageSupervisor
      mode: on_anomaly
      allow_graph_edits: confirm
      inputs:
        prompt: "If any node emitted a warning, propose a bounded adapter splice before finish."
  finish:
    title: "2. Finish"
    outputs:
      - ref: $step_b.text
        label: Final message
nodes:
  step_a:
    op: standard_io/demo:Echo
    stage: prepare
    inputs:
      text: "hello"
  step_b:
    op: standard_io/text:Concat
    stage: finish
    inputs:
      a: $step_a.text
      b: " world"
```

Rules:
- Top-level `nodes` maps node IDs (`^[a-z][a-z0-9_]*$`); never nest `nodes:` inside `stages:`.
- Optional top-level `stages` (`stage_id: { title?, require_approval?, inputs?, outputs?, validator? }`); edges stay in the same stage or point forward.
- Stage `inputs` and `outputs` are ordered `{ ref: "$node.port", label?: str }` lists. Exposed `inputs` must be unbound on the node.
- `stages.<stage_id>.validator` schedules `__stage_validator__<stage_id>` (`mode`: `on_anomaly` | `on_failure` | `always`; `allow_graph_edits`: `confirm` | `auto` | `forbidden`).
- `op` is `<pack>/<module>:<Name>`. `inputs` values: `$<node>.<out>` wire, YAML literal (workspace-relative string for `file`/`directory`), or `$$`-escaped string. Omitted required inputs become run inputs (`--set` / `--input`).

## 5. Agentic Execution, Credentials & `[DRIFT]` Graduation

- **Built-in Agent Ops (`standard_io/agent`)**: `AgentPrompt` (`-> MarkdownFile`), `AgentText` (`-> str`), `AgentJson` (`-> dict, JsonFile`), `AgentBool` (`-> bool, str`), and `StageSupervisor` (`StageValidatorOp` reading `stage_context.json` with compact `registered_ops` and `packs`). Turn envelopes support `"warnings": [...]` and `"status": "failed"` with `"error": "..."`.
- **Provider & Model Precedence**: `plynx.yaml` / `PLYNX_AGENT_PROVIDER` & `PLYNX_AGENT_MODEL` -> `workflow.yaml` `agent:` -> CLI `--agent-provider` / `--agent-model` -> node input `provider` / `model` (`--set`).
- **Credentials**: Coding-agent CLIs (`claude`, `cursor-agent`, `codex`, `gemini`, `opencode`, `goose`, `aider`) use host CLI login sessions or keys in gitignored `.env` (`env_passthrough` in `plynx.yaml`). Never write secrets to workflows, snapshots, outputs, or logs.
- **Dynamic DAG Reload**: Graph patches and paused edits to `.plynx/runs/<run_id>/workflow.snapshot.yaml` before `plynx resume <run_id>` must pass `validate_snapshot_mutation` (`plynx validate`, immutable `SUCCESS`/`RUNNING` nodes, lineage `U -> [New Subgraph] -> V`, and `max_injected_nodes`).
- **`[DRIFT]` Graduation**: Baseline `workflows/<name>.yaml` is never mutated automatically. When the user asks to resolve a `[DRIFT]` alert from `plynx runs` / `plynx runs --stats`, compare `.plynx/runs/<run_id>/workflow.snapshot.yaml` against `workflows/<name>.yaml`, fold the proven adapter node and wiring into the baseline workflow, and run `plynx validate`.

## 6. Debugging Failed Nodes

1. Inspect the run and stderr log: `plynx runs <run_id>` and `.plynx/runs/<run_id>/logs/<node_id>.stderr.log`.
2. Reproduce `"none"` (or `"read"`) ops in a scratch copy without touching SQLite (`"write"` ops require user-confirmed `--allow-side-effects`):
   ```bash
   plynx run-node .plynx/runs/<run_id>/nodes/<node_id>
   ```
3. Fix the Python op, re-run `plynx run-node` until exit `0`, then resume without re-running completed upstream nodes: `plynx resume <run_id> --non-interactive`.

## 7. Adding & Maintaining a Custom Node Pack

Create `custom_packs/<pack_name>/` with `pyproject.toml`, `uv.lock` (`cd custom_packs/<pack_name> && uv lock`), `src/<pack_name>/<module>.py`, and unit tests. Packs depend on `plynx-sdk` (never `plynx`).

```toml
[project]
name = "text-tools"
version = "0.1.0"
description = "Text wrapping and directory file-counting operations."
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]
```

```python
"""Custom text op example."""

from pathlib import Path
from typing import Annotated, Literal, TypedDict

from plynx_sdk import Directory, Media, Op, Range, SideEffect, TextFile, op

CsvReport = Annotated[Path, Media("text/csv")]


class WrapText(Op):
    """Wrap text with upper/plain styling and write a UTF-8 text artifact."""

    TITLE = "Wrap Text"
    CATEGORY = "Custom"
    CACHEABLE = True
    SIDE_EFFECTS = SideEffect.NONE

    class Outputs(TypedDict):
        text: str
        out_file: TextFile

    def run(
        self,
        text: str,
        style: Literal["plain", "upper"] = "plain",
        repeat: Annotated[int, Range(1, 10, step=1)] = 1,
    ) -> Outputs:
        body = (text.upper() if style == "upper" else text) * repeat
        out = Path("wrapped.txt")
        out.write_text(body, encoding="utf-8")
        return {"text": body, "out_file": out}


@op(title="Count Files", category="Custom", cacheable=True)
def count_files(folder: Directory) -> int:
    """Count files in a directory."""
    return sum(1 for p in folder.rglob("*") if p.is_file())
```

Key pack authoring rules:
- **Maintain Concise, Accurate Pack `[project].description`**: Every Node Pack's `pyproject.toml` must define `[project] description = "..."` as **one accurate single-line sentence (`<= 120` chars)** summarizing the concrete operations in that pack (never generic filler like `"Add your description here"` or `"TODO"`). Whenever creating a pack **or adding, renaming, or removing operations** in an existing pack, update `[project].description` in the same edit.
- **Lockfile & >=2-Shape Unit Tests**: Run `uv lock` inside `custom_packs/<pack_name>/` and unit-test every generic op with `pytest` on **>=2 distinct synthetic input shapes** before wiring `workflows/<name>.yaml`.
- **Static AST Discovery**: `TITLE`, `CATEGORY`, `CACHEABLE`, `ALLOW_EXTRA_INPUTS`, `SIDE_EFFECTS`, `@op(...)` arguments, and port defaults must be plain literals (or `SideEffect.<MEMBER>`). Verify with `plynx ops --pack <pack_name> --json` (`"valid": true`).
- **Side-Effect Classification (`SIDE_EFFECTS`)**: `SideEffect.NONE` (pure `workdir/`), `SideEffect.READ` (external read-only API/LLM; set `CACHEABLE = False` if live freshness is required), `SideEffect.WRITE` (external mutation; defaults `CACHEABLE = False` and forbids `CACHEABLE = True`).
- **Ports & Filesystem**: Declare class `Op` inputs on `run(self, ...)` and outputs on `class Outputs(TypedDict):` using typed CAS files (`MarkdownFile`, `JsonFile`, `CsvFile`, `TextFile`, `ImageFile`, `PdfFile`, `AudioWav`) or `Url` (`Annotated[str, Media("text/uri-list")]`), never raw `str` file paths. For variadic inputs, set `ALLOW_EXTRA_INPUTS = True` with `**extra: <Type>`. Inputs are read-only; write outputs only inside `workdir/` as relative `Path` objects; keep scalars/JSON under 1 MiB.
- **Checkpoints**: `self.checkpoint(question, options=[...], allow_freeform=False)` and `self.checkpoint_batch([...])` (returns `{id: str | list[str]}`; `default` is reserved) replay `run()` from the top once answered—keep pre-checkpoint work idempotent and never catch `BaseException` around them.
- **Warnings vs. Failures**: Call `self.warn("...")` only when the op still produces valid output (`exit 0`, triggers `on_anomaly` validators). When an op cannot fulfill its contract (missing tool, corrupt input), raise an exception (`exit 1` `FAILED`) instead of returning fake fallback data.
- **Agent Operations (`AgentOp` / `StageValidatorOp`)**: Omit `run()` (Choice A: inherits `prompt_file`, `prompt`, `provider`, `model`, `**extra` and materializes `Outputs`) or define `run(...)` calling `self.run_agent(...)` / `self.agent_turn(...)` (Choice B; turns replay in 0 tokens from `agent_turns.json`).
- **Caching**: `plynx-cache-1` hashes op entrypoint, op source bytes, pack `uv.lock`, input hashes, scalar params, and checkpoint answers (not shared helper modules or env vars—use `plynx run --no-cache` after editing shared helpers).

## 8. Operator Execution Loop (Running & Resuming Workflows)

1. **Locate & Inspect Minimally**: Find workflow files via `plynx.yaml` (`workflows:` directories, default `workflows/`). Read the target `workflows/<name>.yaml` and inspect **only** its referenced operations with `plynx ops <op_id>... --json` to check unbound required inputs, types, and `side_effects`—do not dump all packs with `plynx ops --json`.
2. **Launch Non-Interactively**: Supply known scalars with `--set node.port=value` and files/directories with `--input node.port=path`:
   ```bash
   plynx run --non-interactive --set join.a=Hello --input read_doc.path=notes.txt workflows/my_flow.yaml
   ```
   Interpret exit codes: `0` = `SUCCESS`, `1` = `FAILED`, `2` = `WAITING_FOR_USER`, `130` = `CANCELED`.
3. **Inspect Open Gates & Checkpoints (`exit 2`)**: Run `plynx runs <run_id> --json` and inspect:
   - `checkpoints` (`answer == null`): single-question (`--answer node.cp_n=val`), batch (`--answer node.cp_n.qid=val` or `--answers file.json`), or validator graph-patch confirmation (`options: ["Approve Patch", "Reject"]` with `graph_patch` details).
   - `stage_gates` (`status == "WAITING"`): `kind: "input"` (missing `fields` on a stage) or `kind: "approval"` (`require_approval: true` stage gate).
4. **Confirm With the User & Resume**:
   - Ask the user for any missing checkpoint answers or stage input values, then resume:
     ```bash
     plynx resume <run_id> --non-interactive --set node.port=val --input node.file=path.txt --answer node.cp_0=choice
     ```
   - **Mandatory Human Confirmation for Approvals & Side Effects**: Present the stage outputs (for `kind: "approval"`) or `graph_patch` reason/nodes (for validator patches) to the human user first. **Never** pass `--approve-stage <stage_id>`, `--approve-patch <stage_id>`, or `--allow-side-effects` without explicit user confirmation (`--reject-patch <stage_id>` rejects an unwanted patch).
5. **Surface `[DRIFT]` Alerts Without Silent Edits**: Check `plynx runs` (or `plynx runs --stats`). If `[DRIFT]` is printed, report it to the user and ask whether they want to promote the recurring repair into baseline `workflows/<name>.yaml`; never mutate baseline YAML automatically during a run task.
