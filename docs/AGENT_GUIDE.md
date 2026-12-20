# PLynx User Agent Reference

## Workflow

### Authoring loop

```bash
plynx init
plynx ops --packs
plynx ops --pack standard_io
plynx ops standard_io/text:Concat --json
plynx validate workflows/my_flow.yaml
plynx run --non-interactive workflows/my_flow.yaml
```

`init` refreshes the bundled skills. Use `ops --packs` for an inventory, `--pack` to browse a pack, and one or more operation IDs with `--json` for full port schemas. A bare name must be unique within the selected packs. Read `plynx agent-guide --section pack` before editing a pack.

| Command | When to use it |
| --- | --- |
| `validate <workflow>` | Check YAML, wiring and pack metadata. Warnings allow execution. |
| `run <workflow>` | Start a new run. Use `--set node.port=value` for scalars and `--input node.port=path` for files or directories. |
| `runs <id> --json` | Inspect the snapshot, decisions and recorded ports. |
| `reset <id> <node>... --preview` | Inspect which consumers, gates and external writes a reset affects. |
| `duplicate <id>` | Copy an idle run and print the child ID. |
| `resume <id>` | Continue with completed outputs. See `plynx agent-guide --section run` for gate decisions. |
| `run-node <node_dir>` | Replay a node in a scratch directory. |
| `runs --stats` | Inspect cache hits, durations and recurring repairs. |
| `ui` / `clean --dry-run` | Open the inspector / preview garbage collection. |

### Workflow design

- Reuse registered operations. Give each node one inspectable result. Separate expensive computation from formatting so edits can reuse cached results.
- Expose only 1–4 primary operator inputs in `stages.<id>.inputs`; bind defaults on `nodes.<id>.inputs` or rely on Python port defaults for advanced filter/tuning knobs so Stepper stays uncluttered.
- Feature 1–2 primary typed outputs per stage in `stages.<id>.outputs`. Keep diagnostic ports in *View all outputs*. For generated detail files whose paths vary, return a structured `Directory` alongside the typed outputs. For example, feature `$render.overview` (`ImageFile`) and `$render.metrics` (`CsvFile`), and return `$render.details` (`Directory`) with files such as `train/plot.png`, `test/metrics.csv` and `test/notes.md`. Graph and Stepper can browse and filter that tree. Add a `SideEffect.WRITE` sink only when the user requests an external export.
- Put external writes in a later stage. Set `require_approval: true` on the preceding review stage. Its gate opens **after** its nodes finish.
- Test a normal input, a recoverable anomaly and a case that needs human input. Give the stage validator an outcome and the evidence it should check.

### Workflow YAML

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

- Declare `nodes` at the top level. Node IDs match `^[a-z][a-z0-9_]*$`. Edges stay within a stage or point to a later one.
- Use `<pack>/<module>:<Name>` for `op`. Bind inputs to YAML literals or `$node.output`. Use `$$` for a literal leading dollar. Relative file and directory paths resolve from the workspace. Omitted required ports become run inputs.
- Stage `inputs` and `outputs` are ordered lists of `{ref: "$node.port", label?: str}`. Each port belongs to that stage. Expose an unwired input with or without a YAML literal. A literal on the node is the stage preset. An explicit run value overrides it. Without either value, the stage uses the Python default or asks for a required input. Use workspace-relative paths for file presets. Keep `label` values to short noun phrases (`2–4` words, `<= 28` chars), never prose sentences.

### Agents and repairs

`standard_io/agent` includes `AgentPrompt` (Markdown file), `AgentText` (string), `AgentJson` (object and JSON file), `AgentBool` (decision and reason), and `StageSupervisor`. Provider and model settings apply in increasing precedence from workspace/environment, workflow `agent`, CLI flags, explicit node inputs, then `--set`. Use host credentials or a gitignored `.env` for keys.

A stage validator runs as `__stage_validator__<stage_id>`. Select `on_anomaly`, `on_failure` or `always`, and a graph-edit policy of `confirm`, `auto` or `forbidden`. `stage_context.json` lists available outputs and compact operation schemas. Bind compatible completed outputs first. For a missing scalar or choice, ask a checkpoint with `repair_input: "<op_id>.<port>"` and validate the answer before proposing the patch. Explain when a fresh upload is required. Use `retarget_stage_outputs` when replacing a featured producer.

Patches and edits to a paused run's `workflow.snapshot.yaml` must preserve completed nodes and upstream-to-downstream lineage, pass workflow validation and fit `max_injected_nodes`. If the user wants to promote a `[DRIFT]` repair, compare `.plynx/runs/<run_id>/workflow.snapshot.yaml` with the baseline workflow, copy the proven nodes and wiring, then run `plynx validate` on the baseline.

### Debugging failed nodes

Inspect `plynx runs <run_id>` and `.plynx/runs/<run_id>/logs/<node_id>.stderr.log`. The node directory contains its `inputs.json` and `result.json`. After fixing the op, test it with `plynx run-node .plynx/runs/<run_id>/nodes/<node_id>`, then `plynx resume <run_id> --non-interactive`. Replaying a `read` op can incur API costs. Obtain explicit user confirmation before passing `--allow-side-effects` for a `write` op.

## Pack

Create `custom_packs/<pack_name>/pyproject.toml` and `src/<pack_name>/<module>.py` inside the pack. Depend on `plynx-sdk`. Add or update `[project].description` whenever creating a pack or adding, renaming or removing an operation. Use one accurate sentence of at most 120 characters.

```toml
[project]
name = "text-tools"
version = "0.1.0"
description = "Repeat text and count files in a directory."
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]
```

```python
from pathlib import Path
from typing import Annotated, Literal, TypedDict

from plynx_sdk import Directory, Op, Range, SideEffect, TextFile, op


class RepeatText(Op):
    """Repeat plain or uppercase text and write it as UTF-8."""

    TITLE = "Repeat Text"
    CATEGORY = "Custom"
    CACHEABLE = True
    SIDE_EFFECTS = SideEffect.NONE

    class Outputs(TypedDict):
        out_file: TextFile

    def run(
        self,
        text: str,
        style: Literal["plain", "upper"] = "plain",
        repeat: Annotated[int, Range(1, 10, step=1)] = 1,
    ) -> Outputs:
        body = (text.upper() if style == "upper" else text) * repeat
        out = Path("repeated.txt")
        out.write_text(body, encoding="utf-8")
        return {"out_file": out}


@op(title="Count Files", category="Custom", cacheable=True)
def count_files(folder: Directory) -> int:
    """Count files in a directory."""
    return sum(1 for p in folder.rglob("*") if p.is_file())
```

- Pass variable keys, schemas and prompts through typed ports. Keep titles and docstrings accurate for arbitrary valid inputs. Run `uv lock` in the pack and test each new op with `pytest` on at least two distinct input shapes before wiring it into a workflow.
- Discovery reads the Python AST. Use literal metadata, decorator arguments and port defaults, or `SideEffect` enum members for side effects. Check `valid` and `error` with `plynx ops --pack <pack_name> --json`.
- Use `SideEffect.NONE` for local computation, `READ` for external queries and `WRITE` for external mutations. `WRITE` implies `CACHEABLE = False`. Disable caching on a `READ` op that needs fresh data.
- Class inputs are `run` parameters; use concise `1–2` word `snake_case` port names (`repo`, `state`, `limit`) and give optional filter/tuning ports sensible Python defaults. Declare outputs with `Outputs(TypedDict)`, and never emit duplicate scalar and file output ports for the same payload unless downstream wiring requires both.
- For a named JSON record, declare a versioned `@value_type` on a total `TypedDict` in the pack’s `types.py`. Inspect `value_type` and the optional port-specific `widget` with `plynx ops <op_id> --json`. See the [pack guide](guides/author_pack.md#named-json-records).
- For variadic inputs use `ALLOW_EXTRA_INPUTS = True` and typed `**extra`. Use typed file outputs such as `MarkdownFile`, `JsonFile`, `CsvFile` or `TextFile`, `Url` for a link, and `Directory` only when file count or filenames are dynamic or unknown at authoring time (such as `N` generated images, split WAV stems or exported trees). Never use `Directory` as a grab-bag for fixed known outputs—declare separate typed file ports so stages can feature and preview each artifact directly. Read inputs without modifying them. Write output files inside the current `workdir/` and return their paths. The scalar/JSON limit is 1 MiB.
- For a named record, call `checkpoint_typed("Choose interval", ClipRange, context={"duration_ms": duration}, suggestion=clip)`. Headless callers pass `{"review.cp_0":{"$typed":{"start_ms":1200,"end_ms":3400}}}` in the run or resume answer file.
- `self.checkpoint(...)` asks one question. `self.checkpoint_batch([...])` returns a map from question IDs to answers. The ID `default` is reserved for single questions. Answering replays `run()` from the top. Keep earlier steps idempotent and let checkpoint interrupts propagate.
- Use `self.warn(...)` when downstream can consume the output. Raise when the operation cannot produce its promised result. Stage validators can inspect the warning or failure log.
- `AgentOp` can inherit `run()` and materialize its declared outputs, or implement `run()` with `self.run_agent(...)` or `self.agent_turn(...)`. Recorded turns replay from `agent_turns.json`.
- Execution cache keys include the op entrypoint and source, statically imported helpers within the pack, bundled package data, `pyproject.toml`, `uv.lock` when present, inputs, scalar parameters and checkpoint answers. Use `plynx run --no-cache` when an untracked dependency changes, such as a dynamically imported module, a host binary or an environment variable.

Use `self.set_run_title(title)` in an operation class or `plynx_sdk.set_run_title(title)` in an `@op` function to name the run from its inputs or results. The SDK collapses whitespace, ignores blank titles and adds an ellipsis when truncating to 120 characters. The title takes effect when the attempt succeeds or pauses at a checkpoint. Cache hits replay the recorded title.

An operation that generates a variable number of detail files can expose this output schema. Feature `overview` and `metrics` on the stage and group the details by split or sample in the directory.

| Output port | Type | Stage display |
| --- | --- | --- |
| `overview` | `ImageFile` | Featured |
| `metrics` | `CsvFile` | Featured |
| `details` | `Directory` | View all outputs |

```text
details/
  train/plot.png
  test/metrics.csv
  test/notes.md
```

A path-only index is optional because the inspector lists the directory entries. Avoid large JSON payloads whose purpose is to reduce the number of ports. Use typed files for substantial data and a separate `SideEffect.WRITE` sink for a requested external export.

## Run

1. Locate the target YAML in the `workflows:` directories in `plynx.yaml` (default `workflows/`). Read it and inspect only its referenced ops with `plynx ops <op_id> ... --json`. Check required inputs, port types and `side_effects`.
2. Start with `plynx run --non-interactive workflows/<name>.yaml`. Supply known values with `--set node.port=value` or `--input node.port=path`. Run and resume exit `0` on success, `1` on failure, `2` when waiting for input or approval, and `130` on cancellation.
3. To change a checkpoint answer, select the node that asked it. Use `plynx reset <run_id> <node>... --preview --json` or **Reset Operation** in the top toolbar in Graph or Stepper. Review the consumers, validators, fields and approvals in the plan. Apply non-interactively with `plynx reset <run_id> <node>... --plan-id <plan_id>` (adding `--acknowledge-write <node_id>` for each listed external write after user confirmation), or run without `--preview` interactively. A stale confirmation requires a fresh preview. The run becomes `PENDING` under the same ID. Use `plynx resume <run_id>` or **Resume Run** to continue.
4. On exit `2`, inspect `plynx runs <run_id> --json`. Use the open entries in `checkpoints` (`answer` is null) and `stage_gates` (status `WAITING`) to choose flags for `plynx resume <run_id> --non-interactive`.

| Open request | Response |
| --- | --- |
| Checkpoint | Ask the user. Use `--answer node.cp_0=value`. For a batch, use `--answer node.cp_0.question_id=value` or `--answers file.json`. |
| Input gate | Read `fields` and the stored `run_inputs`. Supply missing values with `--set` or `--input`. |
| Approval gate | Show the stage outputs and what will run next. Obtain explicit user confirmation before `--approve-stage <stage_id>`. |
| Validator patch | Show the `graph_patch` reason, nodes and wiring. Obtain explicit user confirmation before `--approve-patch <stage_id>`. Use `--ignore-patch <stage_id>` to continue without applying it, or `--reject-patch <stage_id>` to reject it and fail the run. |

Use `plynx run --title TEXT` to name a new run and `plynx runs <run_id> --title TEXT` to rename an idle one. Pass an empty string to clear it. Use the run ID for commands and paths. Reset preserves the title and a duplicate starts untitled.

A busy resume exits 1 before applying inputs or decisions. Inspect the run again after the active operation finishes. Repeat inspection on each pause. Obtain explicit confirmation before replaying external writes with `run-node --allow-side-effects`. Report `[DRIFT]` alerts from `plynx runs` or `plynx runs --stats` and ask whether to promote the repair before editing the baseline YAML.

Use `plynx duplicate <run_id>` or **Duplicate run** in the top toolbar to try another answer while preserving the source run. The child inherits completed results and pending requests. Pending, waiting, successful, failed and canceled runs can be copied when idle. The copy starts in the same status. Duplication executes no operations. Answer a pending request in the child to continue from the pause. To revise an earlier answer, use `plynx reset <child_id> <node_id>` or select that node in the child and click **Reset Operation**, then resume it. The original run can resume independently. Inspect `parent_run_id` and the first `duplicated_from` decision with `plynx runs <child_id> --json`.

To inspect a prior result, find the `node_reset` decision in `plynx runs <run_id> --json` or open **Reset receipts** in the affected operation’s properties. Its occurrence ID is the directory name under `.plynx/runs/<run_id>/nodes/<node_id>/attempts/`. Read the archived `result.json` for scalar values and file hashes. A file’s bytes are in `.plynx/cache/blobs/<first-two-hex>/<sha256>`. Decision history preserves the superseded checkpoint answer alongside the new occurrence.
