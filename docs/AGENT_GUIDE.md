# PLynx User Agent Reference

## Start here

- Reuse registered ops. Give each op one result you can inspect and rerun.
- Wire named, typed outputs. Use a record port for one structured value.
- Split expensive steps from formatting and review so cache hits reuse work.
- Ask for checkpoint answers. Obtain approval before external writes.

| Task | Command |
| --- | --- |
| Find ops and inspect ports | `plynx ops --packs`, `plynx ops <op_id> --json` |
| Author YAML | `plynx agent-guide --section workflow` |
| Author Python ops | `plynx agent-guide --section pack` |
| Run, answer or resume | `plynx agent-guide --section run` |
| Understand reuse | `plynx agent-guide --section cache` |
| Complete reference | `plynx agent-guide --all` |

Widgets: use `plynx ops <op_id> --json` to inspect the port schema.
To author one, read `plynx agent-guide --section widgets`.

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
| `ui` / `clean --dry-run` | Open the inspector / preview what cleanup deletes. |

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
- Stage `inputs` and `outputs` are ordered lists of `{ref: "$node.port", label?: str}`. Each port belongs to that stage. Expose an unwired input with or without a YAML literal. A literal on the node is the stage preset. An explicit run value overrides it. Without either value, the stage uses the Python default or asks for a required input. Do not write `""` to mean no preset: omit the line. `plynx validate` warns about an empty `FileUri` or `DirectoryUri` preset on a stage input and rejects one on any other port. Use workspace-relative paths for file presets. Keep `label` values to short noun phrases (`2–4` words, `<= 28` chars), never prose sentences.

### Draft Graph menus

In Draft Graph, right-click a canvas area, operation, connection, output, or stage header to open its actions. Use the visible **Actions** buttons or press **Shift+F10** or the **Menu** key on a focused target. Select a connection to reveal its action button. Menus open without a focused action. Press **Down** to start at the first enabled action or **Up** to start at the last. Use the arrow keys to move between actions, **Enter** to activate one, and **Escape** to close the menu and return focus. Operation titles are selectable. Inputs, links, code, logs, and selected text keep their browser menus.

- Use the canvas menu to search and place an operation, place a stage, fit the view, or apply auto layout. Use an operation menu to rename, duplicate, move, copy its ID or name, or delete it.
- Use a connection menu to focus either endpoint, copy the source reference, or disconnect. Use an output menu to copy its name or `$node.port` reference, feature or unfeature it in the stage, or add and wire a compatible operation in one undoable edit. The picker matches named JSON inputs by record ID and version. Generic JSON inputs also accept named records.
- Use a stage header menu to rename the stage, change its approval requirement, reorder it, open validator settings, or delete it. Populated stages prompt for reassignment or deletion of their operations. The editor checks stage order and protects the final stage. Use **Undo** in the Graph toolbar to revert draft edits.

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
- Keep Python dependencies in uv. For native commands, prefer compatible prebuilt releases. Record the publisher, version, platform, release lock or checksum, local setup and a sample command in the pack README. Resolve commands with `shutil.which()` inside the op and raise if a required command is missing. See the [pack guide](guides/author_pack.md#native-commands).
- Discovery reads the Python AST. Use literal metadata, decorator arguments and port defaults, or `SideEffect` enum members for side effects. Check `valid` and `error` with `plynx ops --pack <pack_name> --json`.
- Use `SideEffect.NONE` for local computation, `READ` for external queries and `WRITE` for external mutations. `WRITE` implies `CACHEABLE = False`. Disable caching on a `READ` op that needs fresh data.
- Class inputs are `run` parameters; use concise `1–2` word `snake_case` port names (`repo`, `state`, `limit`) and give optional filter/tuning ports sensible Python defaults. Declare outputs with `Outputs(TypedDict)`, and never emit duplicate scalar and file output ports for the same payload unless downstream wiring requires both.
- For a named JSON record, declare a versioned `@value_type` on a total `TypedDict` in the pack’s `types.py`. Inspect `value_type` and the optional port-specific `widget` with `plynx ops <op_id> --json`. See the [pack guide](guides/author_pack.md#named-json-records).
- Use `FileUri` or `DirectoryUri` to read an existing file or directory in place. Paste a path, browse the PLynx server, or explicitly upload from the browser device. The operation receives one absolute local file URI and can decode it with `plynx_sdk.path_from_file_uri`. Use `CACHEABLE = False` if results depend on mutable contents. See the [SDK examples](guides/author_pack.md#local-file-and-directory-uris).
- For variadic inputs use `ALLOW_EXTRA_INPUTS = True` and typed `**extra`. Use typed file outputs such as `MarkdownFile`, `JsonFile`, `CsvFile` or `TextFile`, `Url` for a link, and `Directory` only when file count or filenames are dynamic or unknown at authoring time (such as `N` generated images, split WAV stems or exported trees). Never use `Directory` as a grab-bag for fixed known outputs—declare separate typed file ports so stages can feature and preview each artifact directly. Read inputs without modifying them. Write output files inside the current `workdir/` and return their paths. The scalar/JSON limit is 1 MiB.
- For a named record, call `checkpoint_typed("Choose interval", ClipRange, context={"duration_ms": duration}, suggestion=clip)`. Headless callers pass `{"review.cp_0":{"$typed":{"start_ms":1200,"end_ms":3400}}}` in the run or resume answer file.
- `self.checkpoint(...)` asks one question. `self.checkpoint_batch([...])` returns a map from question IDs to answers. The ID `default` is reserved for single questions. Answering replays `run()` from the top. Keep earlier steps idempotent and let checkpoint interrupts propagate.
- Use `self.warn(...)` when downstream can consume the output. Raise when the operation cannot produce its promised result. Stage validators can inspect the warning or failure log.
- Use `plynx_sdk.progress` for loops over many items or steps that are expected to take more than about 10 seconds. Skip it for quick operations. It copies the shape of tqdm: `for item in progress(items, desc="Reviewing"):` or `with progress(total=28, unit="round") as bar:` with `bar.update(1)`. Only the outermost of nested bars is shown. See the [pack guide](guides/author_pack.md#report-progress).
- Do not use tqdm in an operation. Each tqdm refresh becomes a separate log line and the UI shows no bar. When a library shows its own tqdm bar, turn it off if the library allows it, and report the outer loop with `progress`.
- For external tools, report progress only when their output gives a reliable count.
- `progress` only displays a count. Without `saved_items`, a retry of a failed or canceled operation starts again from item 0, even if files remain in `workdir/`. For each loop that gets a bar, decide whether it also needs `saved_items`.
- Use `plynx_sdk.saved_items` for many independent items that are costly to redo, so a retry processes only the missing ones. Costly means paid or rate-limited calls, or local work such as video decoding that takes more than about a minute in total. Do not use it for quick loops, dependent steps or external writes. See the example below and the [pack guide](guides/author_pack.md#save-finished-items).
- Identify a saved item by its content and settings. Leave out run-specific text such as "batch 3/40", and the provider and model, which the folder hash covers for the operation's own inputs. For source files too large to hash, use the relative path, size and modification time. Save only real results, never fallback values.
- Save each item as soon as it finishes, not after the loop. With a thread pool, save in the worker or as each future completes. A key holds either JSON or a file. When an item has both, use two keys, treat it as finished only when both exist, and count both in `total`.
- Stop at once on quota or login errors. For bad individual items, finish the rest, then fail or ask the user to accept the partial result. Offer only "Accept", because a stored "Stop" answer is replayed on every later resume. After acceptance, list the failed items in the output.
- With a `DirectoryUri` or `FileUri` input, the hash covers only the path. Edited or deleted files keep the saved items, unless the item keys cover the change. Detecting them is the job of the upstream operation, the pack and the user.
- `AgentOp` can inherit `run()` and materialize its declared outputs, or implement `run()` with `self.run_agent(...)` or `self.agent_turn(...)`. A recorded turn in `agent_turns.json` replays only for the same request: prompt, task inputs, output schema, own provider and model, and earlier answers. Pass input files as `Path` so their content counts, and output locations as strings. Leave positions and totals out of per-item requests, since they change when items are added or removed. See the [protocol](PROTOCOL.md#agent_turnsjson-agentop--stagevalidatorop-writes-inside-nodesnode_id).

Saved items with a progress bar that starts at the finished count. Word counting stands for a slow call for each item:

```python
import hashlib
import json
from pathlib import Path
from typing import TypedDict

from plynx_sdk import Directory, JsonFile, Op, SavedItems, progress, saved_items

RULE = "word-count-1"  # Change it when the result of an item changes.


class CountWords(Op):
    """Write the word count of each UTF-8 text file in a directory as JSON."""

    TITLE = "Count Words"

    class Outputs(TypedDict):
        report: JsonFile

    def run(self, folder: Directory) -> Outputs:
        files = sorted(path for path in folder.rglob("*") if path.is_file())
        keys = {f: SavedItems.key(hashlib.sha256(f.read_bytes()).hexdigest(), RULE) for f in files}
        sources = {key: path for path, key in keys.items()}  # Equal files are one item.
        items = saved_items(total=len(sources))
        missing = [key for key in sources if key not in items]
        finished = len(sources) - len(missing)
        for key in progress(missing, desc="Counting", total=len(sources), initial=finished):
            items.save_json(key, len(sources[key].read_text(encoding="utf-8").split()))
        counts = {f.relative_to(folder).as_posix(): items.load_json(keys[f]) for f in files}
        report = Path("words.json")
        report.write_text(json.dumps(counts), encoding="utf-8")
        return {"report": report}
```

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
3. To change a checkpoint answer, select the node that asked it. Use `plynx reset <run_id> <node>... --preview --json` or select **Reset Operation** in the run toolbar in Graph or Stepper. Review the consumers, validators, fields and approvals in the plan. Apply non-interactively with `plynx reset <run_id> <node>... --plan-id <plan_id>` (adding `--acknowledge-write <node_id>` for each listed external write after user confirmation), or run without `--preview` interactively. A stale confirmation requires a fresh preview. In the UI, adjust unconnected inputs under **Reset parameters** and select **Save**. The run becomes `PENDING` under the same ID. Use `plynx resume <run_id>` or **Resume Run** to continue.
4. On exit `2`, inspect `plynx runs <run_id> --json`. Use the open entries in `checkpoints` (`answer` is null) and `stage_gates` (status `WAITING`) to choose flags for `plynx resume <run_id> --non-interactive`.

| Open request | Response |
| --- | --- |
| Checkpoint | Ask the user. Use `--answer node.cp_0=value`. For a batch, use `--answer node.cp_0.question_id=value` or `--answers file.json`. |
| Typed checkpoint | Ask the user for a record. Pass `{"node.cp_0":{"$typed":record}}` in `--answers file.json`, replacing `record` with the JSON object. |
| Input gate | Read `fields` and the stored `run_inputs`. Supply missing values with `--set` or `--input`. |
| Approval gate | Show the stage outputs and what will run next. Obtain explicit user confirmation before `--approve-stage <stage_id>`. |
| Validator patch | Show the `graph_patch` reason, nodes and wiring. Obtain explicit user confirmation before `--approve-patch <stage_id>`. Use `--ignore-patch <stage_id>` to continue without applying it, or `--reject-patch <stage_id>` to reject it and fail the run. |

To change an unconnected input, include `--set node.port=value` or `--input node.port=path` in both reset commands. For example, preview with `plynx reset <run_id> render --set render.speed=0.8 --preview --json`. Check `editable_inputs`, `prefill`, `overrides` and external writes. Repeat the same command with `--plan-id <plan_id>` in place of `--preview` and acknowledge any writes. Omit the node arguments when editing only pending nodes. Saving leaves the run idle. A reset changes only the inputs you edit. Resume asks again only for a stage field that has no usable value, such as a deleted folder, and for stages not yet reached.

Use `plynx run --title TEXT` to name a new run and `plynx runs <run_id> --title TEXT` to rename an idle one. Pass an empty string to clear it. Use the run ID for commands and paths. Reset preserves the title and a duplicate starts untitled.

A busy resume exits 1 before applying inputs or decisions. Inspect the run again after the active operation finishes. Repeat inspection on each pause. Obtain explicit confirmation before replaying external writes with `run-node --allow-side-effects`. Report `[DRIFT]` alerts from `plynx runs` or `plynx runs --stats` and ask whether to promote the repair before editing the baseline YAML.

For a pack that needs native commands, follow its README to expose binaries, links or launchers under the workspace root at `.plynx/tools/<pack>/bin/`. PLynx never installs or builds them. CLI runs, UI runs and `plynx run-node` look there before the inherited `PATH`. If a binary changes, start a fresh `plynx run --no-cache` to bypass stale cache lookup.

Use `plynx duplicate <run_id>` or **Duplicate run** in the top toolbar to try another answer while preserving the source run. The child inherits completed results and pending requests. Pending, waiting, successful, failed and canceled runs can be copied when idle. The copy starts in the same status. Duplication executes no operations. Answer a pending request in the child to continue from the pause. To revise an earlier answer, use `plynx reset <child_id> <node_id>` or select that node in the child and click **Reset Operation**, save and resume it. The original run can resume independently. Inspect `parent_run_id` and the first `duplicated_from` decision with `plynx runs <child_id> --json`.

To inspect a prior result, find the `node_reset` decision in `plynx runs <run_id> --json` or open **Reset receipts** in the affected operation’s properties. Its occurrence ID is the directory name under `.plynx/runs/<run_id>/nodes/<node_id>/attempts/`. Read the archived `result.json` for scalar values and file hashes. A file’s bytes are in `.plynx/cache/blobs/<first-two-hex>/<sha256>`. Decision history preserves the superseded checkpoint answer alongside the new occurrence.

### Run menus

Use the action button or right-click a run operation in Graph or in the Stepper’s **Technical details**. With the target focused, **Shift+F10** or the **Menu** key opens its actions. Use the arrow keys and **Enter** to choose an action. **Escape** closes the menu and returns focus to the action button.

**Open reset preview** selects the operation and opens its parameters. Graph and Stepper show affected operations as pending and hide their previous results. **Discard** restores the saved view. **Save** applies the preview and asks for any required external write acknowledgement. The operation menu also copies the node ID, operation name, or reset preview command and offers preview and download actions for available outputs within the viewer and download limits.

The **Runs** list and the editor’s **Runs & Mode** dock have the same actions for each row. In the dock, use the **…** button in the upper-right corner of the run card. Rename or duplicate an idle run, request cancellation of a running or waiting run, or copy its ID, URL or resume command. You can also rename the current run in the **Inspecting Run** bar. A duplicate appears in history while the current inspection stays open. The **Runs** list clears only filters that would hide the new copy. Copying a command only writes it to the clipboard.

## Cache

- Cacheable ops reuse results when the op ID, source, transitive static imports within the pack, bundled package data, `pyproject.toml`, `uv.lock` if present, file and directory content digests, scalar parameters, and accepted checkpoint answers match.
- Wire expensive preprocessing into separate review and formatting nodes. If a producer reruns and publishes identical content, its consumers can still hit cache.
- Pass settings and artifact inputs explicitly. Dynamic imports, environment variables, host tools, current time and remote state are outside the key. Use `CACHEABLE = False` for queries that must be fresh. External writes are always non-cacheable.
- Inspect cache hits and durations with `plynx runs --stats`. Use `plynx run --no-cache` to start without cache lookup. To revise a review, preview and reset its node, then resume. A reset bypasses lookup on the selected roots but preserves completed upstream results.

## Widgets

The bundled `standard_io` pack has an RGB picker with mini and full views.
Inspect its schema with `plynx ops standard_io/color:AskRgbColor --json`.
Its `initial` port shows the record schema, example, literal default, and
view assets. The `color` output carries the accepted record as one port.

- In `standard_io/types.py`, declare a total `TypedDict` with `@value_type(version=1, validator=validate_rgb_color, example={"r": 64, "g": 128, "b": 192})`. The validator checks each channel against the byte range and the context's `max_channel`. Raise `ValueError("value.r: reason")` to report a field error. Declare a `Widget` with the record, supported schema versions, and package-relative HTML, CSS and JS paths for each view.
- In `standard_io/color.py`, bind `Annotated[RgbColor, rgb_color_picker]` to the input, output and `checkpoint_typed`. The input's Python default initializes the input editor. At the checkpoint, pass `suggestion=initial`, `context={"max_channel": max_channel}`, and `sources=("reference",)` when the reference port is wired. PLynx freezes context and sources with the occurrence and replays the accepted value in Python.
- In `standard_io/assets/rgb_color.js`, register the same state handler with `window.plynxWidget.onInit` and `onUpdate`. Render `state.value`, which already resolves the current value or draft before any default or suggestion. Use `has_value` and `has_default` to distinguish them. Read rendering metadata from `state.context`. Disable controls when `state.editable` is false. While editable, call `window.plynxWidget.setDraft({r, g, b})` on input.
- The bundled RGB picker rounds edits to integers and clamps them to 0–255 in both views. A lower `max_channel` in the checkpoint context applies to the number fields and sliders.
- Use native controls and public CSS tokens such as `var(--plynx-widget-space-3)`. The frame applies `state.styling` before the initial render and updates it in place on a theme change. In full view, the picker uses `state.artifacts.reference.url` as an image source when the host grants access. Handles arrive on init or update. For media that needs fresh access on expiry, call `window.plynxWidget.renewArtifacts()`. Use `onTeardown` to clear local media and timers.
- Give the widget a natural height based on its children. PLynx pads and sizes the iframe automatically. Let controls wrap and allow excess content to scroll. Mini views have 24–128 CSS pixels. Full views grow up to the available dialog height. Leave `mini` out of `views` when a useful inline preview cannot fit. [Widget styling and sizing](UI_STYLE.md#pack-widget-styling-api-v1)
- PLynx owns **Submit** for the checkpoint and Save or Run for ordinary inputs. A draft or a local preview gesture has no durable effect. The widget also renders the accepted color with editing disabled in run history.

Save this as `workflows/rgb_widget_review.yaml` in a workspace initialized with
`plynx init`. The upstream operation publishes the supplied PNG and the review
operation declares it as a reference image for the full view.

```yaml
version: 1
name: rgb_widget_review
stages:
  review:
    title: Review RGB color
    inputs:
      - ref: $source.file
        label: Reference PNG
    outputs:
      - ref: $review.color
        label: Reviewed color
      - ref: $review.hex
        label: Hex color
nodes:
  source:
    op: standard_io/files:ImportFile
    stage: review
  review:
    op: standard_io/color:AskRgbColor
    stage: review
    inputs:
      reference: $source.file
      max_channel: 200
```

Open the workflow in `plynx ui`, choose any PNG when starting the run, and
**Open in full** on the review card to see the granted image. Adjust the color,
use the card's **Submit**, then reopen the result in read-only mode.

For a headless run, save this JSON as `answers.json` and substitute your PNG path.

```json
{"review.cp_0":{"$typed":{"r":32,"g":96,"b":160}}}
```

```bash
plynx validate workflows/rgb_widget_review.yaml
plynx run workflows/rgb_widget_review.yaml --non-interactive --input source.file=reference.png --answers answers.json
```

The review emits `{"r":32,"g":96,"b":160}` and `#2060A0`.
