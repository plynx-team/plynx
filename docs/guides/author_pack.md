# Guide: Authoring a Node Pack

A **Node Pack** is a Python package defining one or more PLynx operations (`Op` subclasses or `@op` functions). Custom packs run in isolated `uv` virtual environments so heavy or conflicting dependencies stay out of the core engine.

## 1. Directory Layout & Discovery

Place custom packs under `custom_packs/<pack_name>/` in your workspace (or configure additional pack directories in `plynx.yaml`):

```text
my_workspace/
├── plynx.yaml
├── custom_packs/
│   └── my_pack/
│       ├── pyproject.toml
│       ├── uv.lock
│       └── src/
│           └── my_pack/
│               ├── __init__.py
│               └── text_ops.py
```

Optional `plynx.yaml` configuration:

```yaml
workflows: workflows
packs:
  - custom_packs
  - external_packs
env_passthrough:
  - OPENAI_API_KEY
```

### `pyproject.toml`

A pack depends on `plynx-sdk` and its own libraries. Never depend on `plynx`.

```toml
[project]
name = "my-pack"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "plynx-sdk>=2.0.0,<3.0.0",
    "polars>=1.0.0",
]

[build-system]
requires = ["hatchling>=1.25"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["src/my_pack"]
```

Generate and commit `uv.lock` inside each custom pack for reproducible environments and cache keys:

```bash
cd custom_packs/my_pack && uv lock
```

### Native commands

Keep Python dependencies in `pyproject.toml` and `uv.lock`. For external commands, prefer a compatible prebuilt release. Record the publisher, version, supported platform and architecture, release lock or checksum, setup steps, and a sample command such as `ffprobe -version` in the pack README. See the [Media Studio README](../../examples/custom_packs/media_studio/README.md) for an example.

Expose the binaries, links, or launchers in `.plynx/tools/<pack>/bin/` under the workspace root. Use the name before `/` in the op ID for `<pack>`. Prepare the directory locally with the tools needed by the pack. PLynx never installs or builds them. CLI runs, UI runs and `plynx run-node` use that directory ahead of the inherited `PATH`, which supplies commands missing from the pack directory.

Use `shutil.which("ffprobe")` inside the operation and pass the resolved path to `subprocess.run()`. Raise an actionable error if a required command is missing. Changing a binary can reuse a stale result because command binaries are outside the cache key. Start a fresh `plynx run --no-cache` to bypass lookup.

## 2. Defining Operations

PLynx discovers operations via static AST parsing (pack code is never imported at discovery time). Metadata (`TITLE`, `CATEGORY`, `CACHEABLE`, `ALLOW_EXTRA_INPUTS`, `SIDE_EFFECTS`, and `@op(...)` arguments) and port defaults must be plain literals (or `SideEffect.<MEMBER>`).

Use `SIDE_EFFECTS` (`SideEffect.NONE`, `SideEffect.READ`, or `SideEffect.WRITE`) to declare whether an operation is safe to run in scratch debugging (`plynx run-node`):
- `SideEffect.NONE` (default on `Op` / `@op`): pure local computation inside `workdir/`.
- `SideEffect.READ` (default on `AgentOp` / `StageValidatorOp`): reads external APIs/state or calls LLMs without mutating external systems (combine with `CACHEABLE = False` for live queries).
- `SideEffect.WRITE`: mutates external state (sending messages, webhooks, creating tickets, `git push`). Automatically defaults `CACHEABLE = False` (rejects `CACHEABLE = True`) and blocks `plynx run-node` unless `--allow-side-effects` is passed.

### Function Form (`@op`)

Use `@op` for concise, stateless operations. Declare multiple outputs with a module-level `TypedDict`, or return a single typed value (which becomes output `result`):

```python
"""Text helper operations."""

from typing import TypedDict

from plynx_sdk import op


class ConcatOutputs(TypedDict):
    result: str


@op(title="Concat Strings", category="Text", cacheable=True)
def concat(prefix: str, suffix: str = "!") -> ConcatOutputs:
    """Concatenate two strings."""
    return {"result": f"{prefix}{suffix}"}
```

### Class Form (`Op`)

Use `Op` when grouping outputs as a nested `Outputs(TypedDict)` or calling `self.checkpoint(...)`. Input ports are parameters of `run(self, ...)`, **not** class attributes:

```python
"""File processing operations."""

from pathlib import Path
from typing import TypedDict

from plynx_sdk import Op, TextFile


class CountLines(Op):
    """Count lines in a text file and write a summary."""

    TITLE = "Count Lines"
    CATEGORY = "Files"
    CACHEABLE = True

    class Outputs(TypedDict):
        count: int
        summary_file: TextFile

    def run(self, input_file: Path, prefix: str = "Total lines: ") -> Outputs:
        """Count lines and optionally confirm before writing summary.

        Args:
            input_file: Source text file to inspect.
            prefix: Prefix text written before the line count.
        """
        lines = input_file.read_text(encoding="utf-8").splitlines()
        count = len(lines)

        if count > 1000:
            proceed = self.checkpoint(
                f"File contains {count} lines. Proceed?",
                options=["yes", "no"],
            )
            if proceed == "no":
                raise ValueError("Operation stopped by user choice.")

        out_path = Path("summary.txt")
        out_path.write_text(f"{prefix}{count}\n", encoding="utf-8")
        return {"count": count, "summary_file": out_path}
```

## 3. Port Types & Annotations

| Port Type | Python Annotation | Notes |
| :--- | :--- | :--- |
| Scalars | `str`, `int`, `float`, `bool` | Inlined in `inputs.json`; editable in UI. |
| Choices | `Literal["fast", "accurate"]` | String or int literals; renders as a dropdown (`options`). |
| Bounded numbers | `Annotated[int, Range(0, 100, step=5)]` | `Range(min, max, step=...)` from `plynx_sdk` for `int` or `float`. |
| JSON collections | `dict`, `list` | Serialized as JSON (< 1 MiB). Use a file for larger payloads. |
| Generic file | `Path` | Stored in CAS; materialized read-only under `inputs/<port>/`. |
| Typed media file | `Annotated[Path, Media("image/png")]` | Enforces MIME compatibility and selects UI previewer. |
| Built-in media aliases | `PdfFile`, `AudioWav`, `MidiFile`, `MarkdownFile`, `JsonFile`, `ImageFile`, `CsvFile`, `TextFile` | Imported from `plynx_sdk` (or `plynx_sdk.types`). |
| Directory tree | `Directory` | Imported from `plynx_sdk`. Materialized read-only; hashed via `tree_sha256`. |
| Local references | `FileUri`, `DirectoryUri` | Absolute URI strings that refer to an existing file or directory. |
| Optional | `X \| None` or `Optional[X]` | Marks the port optional. |

### Local file and directory URIs

```python
from typing import Annotated

from plynx_sdk import DirectoryUri, FileUri, Media, op, path_from_file_uri


@op(title="Video File Size", cacheable=False, side_effects="read")
def video_size(video: Annotated[FileUri, Media("video/*")]) -> int:
    """Return the size of the selected video file in bytes."""
    return path_from_file_uri(video).stat().st_size


@op(title="Count Directory Entries", cacheable=False, side_effects="read")
def count_entries(dataset: DirectoryUri) -> int:
    """Count the immediate children of the selected directory."""
    return sum(1 for _ in path_from_file_uri(dataset).iterdir())
```

In YAML, bind `video: "media/Clip #1.mp4"` or `dataset: "data/samples"`.
For a CLI override, use `--input 'inspect.video=media/Clip #1.mp4'` or
`--input 'inspect.dataset=data/samples'`. In the browser, paste the path,
choose it with **Browse server**, or transfer it with **Upload from device**.
See the [protocol](../PROTOCOL.md#10-rest-api) for upload limits and executor visibility.

### Preview a FileUri in a typed checkpoint

This example uses the records and widget from `media_studio.types`. Pass a bound input port name in `sources` so the widget can access `state.artifacts.video.url`.

```python
from typing import Annotated

from plynx_sdk import FileUri, Media, Op

from media_studio.types import ClipRange, clip_selector


class ConfirmClip(Op):
    TITLE = "Confirm Clip"
    CACHEABLE = False

    def run(self, video: Annotated[FileUri, Media("video/*")], duration_ms: int) -> dict[str, int]:
        selection: ClipRange = self.checkpoint_typed(
            "Choose a clip",
            Annotated[ClipRange, clip_selector],
            context={"duration_ms": duration_ms},
            sources=("video",),
            suggestion={"start_ms": 0, "end_ms": duration_ms},
        )
        return {"start_ms": selection["start_ms"], "end_ms": selection["end_ms"]}
```

The bundled video workflow needs usable duration metadata for the first video stream. It reads timing metadata with `ffprobe` and checks the selected interval against decoded frame timestamps during `ffmpeg` extraction. The mini selector displays a paused frame at the clip start. The full selector supports scrubbing and playback. Both views depend on the browser's container and codec support. If playback fails, enter the clip boundaries numerically or supply a typed checkpoint answer from the CLI. The engine and executor must both be able to read the original path.

The clip selector declares `confirm_edits: true` on its full view. **Accept** copies the edited range to the checkpoint form, and **Submit** continues the run. **Cancel** discards edits. Closing the full view with changes opens a discard confirmation.

### Named JSON records

Run `plynx agent-guide --section widgets` for a complete RGB review using the
installed `standard_io` pack. For a custom pack, include each declared HTML,
CSS, and JS asset under its import package so the installed pack can resolve it.

Put the declaration in the pack's top-level `types.py`. The following example belongs to a pack named `clips`. Include the referenced files under `src/clips/assets/` in its wheel.

```python
# clips/types.py
from typing import TypedDict

from plynx_sdk import Widget, value_type


def validate_clip(value: dict, context: dict) -> None:
    if not 0 <= value["start_ms"] < value["end_ms"]:
        raise ValueError("end_ms must follow start_ms")


@value_type(version=1, validator=validate_clip, example={"start_ms": 1200, "end_ms": 3400})
class ClipRange(TypedDict):
    start_ms: int
    end_ms: int


clip_editor = Widget(
    value=ClipRange,
    versions=[1],
    views={
        "mini": {"html": "assets/mini.html", "editable": False},
        "full": {
            "html": "assets/full.html",
            "css": "assets/view.css",
            "js": "assets/view.js",
            "editable": True,
        },
    },
)
```

Declare required fields with primitive Python types, earlier total `TypedDict` records, or `list[T]` of either. Use literal metadata, a positive integer version and a reference to an earlier function accepting the proposed value and separate read-only context. The example documents one valid value. Supply an ordinary Python parameter default when an input can be omitted.

In a sibling op module, import `Annotated` from `typing` and `ClipRange, clip_editor` from `.types`. Declare `clip: Annotated[ClipRange, clip_editor]` inside the producer's `Outputs(TypedDict)`. Return `{"clip": {"start_ms": 1200, "end_ms": 3400}}`. A consumer parameter `clip: ClipRange` accepts the whole dictionary via `$producer.clip` or the inline mapping and uses the generic editor binding. Another widget can bind to the same record on another port.

Use the optional `Widget(context={...})` JSON literal for renderer metadata such as a fixed choice catalog. The host exposes it in the frame's `context` and overlays binding-specific context by top-level key. Keep the selected values in the named record and the initial value in the operation's input default. Validators enforce domain rules in Python.

The MIDI Groove Studio sequencer binds two ordinary inputs to grid widgets. The drum pattern supports mini and full views. The bass piano roll uses a full view. Both share their table renderer and stylesheet in `pedalboard_studio`. `DrumPattern` v2 stores `steps` per 4/4 bar and ordered `tracks`. Each track pairs a unique catalog `instrument_id` with exactly `steps` boolean cells. A `true` cell triggers one hit.

`PianoRollPattern` v2 stores `steps`, `octaves`, and `rows`. Each row pairs a unique MIDI `pitch` with exactly `steps` cells. A `true` cell starts a one-step note and an integer of two or more starts a note held for that many steps. All cells without a note start are `false`, including the remaining steps of a held note. For example, `[2, false, true, false]` starts a two-step note at the first step and a separate one-step note at the third. Notes stay within the bar. Notes of different pitches can overlap. Existing boolean patterns keep their separate note attacks. The range starts at C1 (MIDI 24) and spans one to four octaves. Either grid can use 1–32 steps. Empty collections silence their grid.

If omitted, the drum input uses a 16-step default and the piano roll uses an empty 16-step, two-octave default. Both grids share the sequencer's tempo, bar count, and swing. The downstream drum synth takes its procedural kit as an explicit `kit` input. [Pattern declarations](../../examples/custom_packs/pedalboard_studio/src/pedalboard_studio/types.py) · [Demo workflow](../../examples/workflows/midi_groove_studio.yaml)

The demo also binds the chord picker to `ChordProgressionScore.chord_sequence`. The `ChordSequence` record carries a `key` and a nonempty, ordered `chords` list of Roman numerals or chord symbols. The record supplies both the key and progression when present. An omitted record uses the operation's text `progression` and `key` inputs. Text entry in the full widget splits a progression into the same tokens used by the score operation. [Chord sequence declaration](../../examples/custom_packs/pedalboard_studio/src/pedalboard_studio/types.py)

A named record validator receives the proposed JSON value and a separate context mapping. Typed checkpoints supply frozen operation context. Bound inputs receive the other resolved scalar inputs as context. Raise `ValueError("value.field: reason")` for an invalid field. Use `checkpoint_typed(prompt, Annotated[Record, editor], context=..., sources=["input_port"], suggestion=...)` (or `widget=editor`) to review a record before returning it.

Inside a packaged widget script, listen with `window.plynxWidget.onInit(state => ...)` and `window.plynxWidget.onUpdate(state => ...)`. Call `window.plynxWidget.setDraft(nextValue)` only when `state.editable` is `true`, and keep local playback or preview gestures out of the draft. When `checkpoint_typed` declares `sources=["preview"]`, the host resolves those handles to short-lived, read-only URLs on `state.artifacts.preview.url` (with `expires_at` and byte-range streaming); load media with `crossOrigin="anonymous"` and call `window.plynxWidget.renewArtifacts()` to refresh an expired grant in place. PLynx renders **Open in full** whenever `full` exists and owns **Submit** and workflow Save/Run actions. See the [widget bridge payload](../PROTOCOL.md#sandboxed-widget-bridge-plynxwidgetv1).

Plain HTML labels, inputs, and buttons use the default Day/Night styles. Use the [public widget CSS tokens](../UI_STYLE.md#pack-widget-styling-api-v1) for custom layouts. For example, a grid can use `gap: var(--plynx-widget-space-2)` and `background: var(--plynx-widget-surface-raised)`. Styles update in place. Preserve the existing controls and media when an update only changes the theme.

Use a root whose height follows its content as controls wrap or rows change. PLynx provides outer padding and measures the body automatically. Use the iframe scrollbar when the content exceeds the host's height limit. Declare only `full` if essential controls or enough context cannot fit in a 128-pixel mini preview. [Widget styling and sizing](../UI_STYLE.md#pack-widget-styling-api-v1)

Inspect the packaged paths, supported versions, schema and defaults with `plynx ops clips/producer:Produce clips/consumer:consume --json`. A missing declaration invalidates the authored binding. An old run retains its JSON value if the renderer is unavailable. See the [protocol](../PROTOCOL.md#named-json-ports) and the [complete fixture](../../tests/fixtures/typed_ports).

### Variadic Inputs (`ALLOW_EXTRA_INPUTS`)

To accept arbitrary named inputs of a uniform type (for example, mixing an arbitrary number of audio tracks), enable `ALLOW_EXTRA_INPUTS = True` (or `@op(..., allow_extra_inputs=True)`) and declare a typed `**kwargs` parameter:

```python
"""Variadic directory bundling example."""

from pathlib import Path
from typing import Annotated, Literal, TypedDict

from plynx_sdk import Directory, Media, Op, Range

CustomText = Annotated[Path, Media("text/plain")]


class JoinFiles(Op):
    """Join an arbitrary number of named text files."""

    TITLE = "Join Files"
    CATEGORY = "Files"
    CACHEABLE = True
    ALLOW_EXTRA_INPUTS = True

    class Outputs(TypedDict):
        out_dir: Directory
        combined: CustomText

    def run(
        self,
        mode: Literal["concat", "numbered"] = "concat",
        max_lines: Annotated[int, Range(1, 10000, step=1)] = 1000,
        **files: CustomText,
    ) -> Outputs:
        """Merge all extra file inputs into one output file and directory."""
        out_dir = Path("bundle")
        out_dir.mkdir(parents=True, exist_ok=True)
        parts: list[str] = []
        for name, file_path in sorted(files.items()):
            lines = file_path.read_text(encoding="utf-8").splitlines()[:max_lines]
            if mode == "numbered":
                lines = [f"{i + 1}: {line}" for i, line in enumerate(lines)]
            chunk = "\n".join(lines)
            (out_dir / f"{name}.txt").write_text(chunk, encoding="utf-8")
            parts.append(chunk)
        combined = Path("combined.txt")
        combined.write_text("\n".join(parts), encoding="utf-8")
        return {"out_dir": out_dir, "combined": combined}
```

### Report progress

`plynx_sdk.progress` reports how far a long loop is. It copies the shape of tqdm, uses only the standard library and never calls tqdm.

```python
from pathlib import Path
from typing import TypedDict

from plynx_sdk import Directory, Op, TextFile, progress


class CountLines(Op):
    """Write the line count of each UTF-8 text file in a directory."""

    TITLE = "Count Lines"

    class Outputs(TypedDict):
        report: TextFile

    def run(self, folder: Directory) -> Outputs:
        files = sorted(path for path in folder.rglob("*") if path.is_file())
        rows = []
        for path in progress(files, desc="Counting lines", unit="file"):
            count = len(path.read_text(encoding="utf-8").splitlines())
            rows.append(f"{path.relative_to(folder).as_posix()}: {count}")
        report = Path("lines.txt")
        report.write_text("\n".join(rows), encoding="utf-8")
        return {"report": report}
```

For steps that are not one loop, update the bar yourself: open it with `with progress(total=28, desc="Fitting", unit="round") as bar:`, then call `bar.update(1)` after each round and `bar.set_postfix(loss=loss)` to show details.

`progress` takes `iterable`, `desc`, `total`, `unit` and `initial`. The bar has `update`, `set_description`, `set_postfix` and `close`. `total` is read from `len()` when possible and is otherwise unknown. `update()` also works from worker threads.

- Use it for loops over many items or steps that are expected to take more than about 10 seconds. Skip it for quick operations.
- Do not use tqdm in an operation. Each tqdm refresh becomes a separate log line and the UI shows no bar.
- When a library shows its own tqdm bar, turn it off if the library allows it. Report the outer loop with `progress`.
- For external tools, report progress only when their output gives a reliable count.
- Nested loops show only the outermost open bar. Close a bar you create without `for` or `with`.

PLynx also writes a log line at the start, at most every 30 seconds and at the end, such as `Reviewing videos: 120/400 (30%), 14m elapsed`. Outside a PLynx run, such as in a pack's unit tests, only these lines are written. Adding a bar changes the pack code, so the operation runs again once instead of using its cache.

A bar only displays a count. It does not make a retry continue from that count. For that, [save finished items](#save-finished-items).

### Save finished items

`plynx_sdk.saved_items` keeps the finished items of a batch operation, so a retry after a failure or cancel processes only the missing ones. Word counting is quick enough to need no saving. It stands here for a slow call for each item.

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

`saved_items(total=len(sources))` opens the folder of this operation. `items.key(...)` or `SavedItems.key(...)` hashes the parts that identify an item. `save_json` and `load_json` keep JSON values, `save_file` and `load_file` keep files. Give the bar `initial` to include the items of earlier attempts. See the [protocol](../PROTOCOL.md#saved-items-plynx_sdksaved_items).

When to use it:

- Use the helper for many independent items that are costly to redo: paid or rate-limited calls, or local work such as video decoding that takes more than about a minute in total. Without it, a retry starts again from item 0, even if files remain in `workdir/`. Do not use it for quick loops, dependent steps or external writes.
- Identify an item by its content and settings. Leave out run-specific text such as "batch 3/40". Leave out the provider and model, because the operation receives the resolved values and the folder hash already covers its own inputs.
- For source files too large to hash, identify the item by relative path, size and modification time.
- Save each item as soon as it finishes, not after the loop. With a thread pool, save in the worker or as each future completes.
- A key holds either JSON or a file. When an item has both, such as an image and its table row, use two keys, treat it as finished only when both exist, and count both in `total`.
- Save only real results, never fallback values.
- Stop at once on quota or login errors. For bad individual items, finish the rest, then fail or ask the user to accept the partial result.
- After acceptance, list the failed items in the output. Offer only "Accept". PLynx replays a stored "Stop" answer on every later resume.

Responsibilities: PLynx hashes every file of a `Directory` input, but only the path of a `DirectoryUri` or `FileUri`. With a `DirectoryUri`, deleting one broken file keeps the hash and the other saved items. Edited files are also not detected, unless the item keys cover their content or modification time. Detecting them is the job of the upstream operation, the pack and the user. The hash also does not cover external programs or a model changed by its provider. Fixing a bug in the operation changes the hash and redoes every item.

## 4. Authoring Rules & Invariants

The engine cannot enforce every rule below; breaking them can produce stale cache hits or broken runs.

1. **Never modify input files or directories.** Inputs are read-only CAS links. Copy into `workdir/` before editing.
2. **Write outputs only inside `workdir/` (the current working directory).** Return relative `Path` objects; never return absolute paths or `..`.
3. **Keep scalar/JSON outputs under 1 MiB.** Write larger data to a file.
4. **Stay cross-platform.** Use `pathlib.Path` instead of OS-specific shell commands (`rm`, `cp`, `grep`).
5. **Make `checkpoint()` calls replay-safe.** After a user answers a checkpoint, the engine replays the node from the start of `run()`. Keep work before `checkpoint()` cheap and side-effect-free, call checkpoints in a deterministic order, and never catch `BaseException` or use bare `except:` around `checkpoint()`.
6. **Know the cache key scope.** Cache keys include the op entrypoint and source, statically imported helpers within the pack, package initializers, bundled package data, `pyproject.toml`, `uv.lock` when present, input hashes, scalar parameters, and checkpoint answers.
   - Keep bundled data in the Python package, such as `src/my_pack/templates/`. Loose files in the pack root and unimported sibling Python modules do not affect the key.
   - Use `plynx run --no-cache` when a result depends on changes outside the hash, such as dynamic imports via `importlib`, host binaries, environment variables, system time, or network state.
   - Set `CACHEABLE = False` (or `cacheable=False`) for non-deterministic ops.
7. **Handle secrets via environment variables.** Read secrets from `.env` or host env (configured with `env_passthrough` in `plynx.yaml`). Never write secrets to outputs, files, or logs.
8. **Let exceptions propagate.** Log to stdout/stderr with `print` or `logging`. Do not call `sys.exit(2)` or `sys.exit(10)` manually.
9. **Develop ops detached from any single workflow, with 100% accurate descriptions.**
   - **Author & test in isolation first:** Design and unit-test each new op on **at least two distinct synthetic input structures** (e.g., a 2-column comma CSV and a 5-column semicolon CSV) *before* wiring it into `workflows/<name>.yaml`.
   - **Parameterize variable schemas & fail loudly:** For generic formats (CSV, JSON, text, files), pass dataset-specific column names, keys, delimiters, thresholds, or prompts via simple typed input ports (`SelectCsvColumns(csv_file, columns, delimiter)` rather than `ParseQ3Invoices`). Raise a clear `ValueError` listing available keys/headers when a configured field is missing—never silently fall back.
   - **Workflow-blind, accurate contracts:** Name ops and ports after the mechanism, and ensure `TITLE` and docstrings state concisely and accurately what the op handles on arbitrary inputs.
   - **Know the boundaries:** Do **not** invent untyped string/dict expression DSLs in `workflow.yaml` (e.g., `filter_expr: "total > 100"`), do **not** shatter one coherent step into 5 tiny micro-nodes (preserve 3–8 node Goldilocks granularity; use `AgentOp` for unpredictable unstructured inputs), and do **not** over-parameterize fixed vendor API schemas (`jira_pack` or `stripe_pack` ops should know Jira/Stripe's fixed payload keys directly).

## 5. Verifying Discovery

From your workspace root, inspect discovered ops and their exact schemas:

```bash
plynx ops
plynx ops --json
```

Ops appear as `<pack>/<module>:<Name>`. Any op that violates the static AST subset is reported with `"valid": false` and an `"error"` explanation. Validate workflows referencing your ops with:

```bash
plynx validate workflows/my_workflow.yaml
```
