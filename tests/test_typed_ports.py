"""Exercise named value discovery, CLI metadata and real harness manifests."""

from __future__ import annotations

import json
from pathlib import Path
from shutil import copytree, ignore_patterns
from typing import Any

import pytest
from click.testing import CliRunner
from plynx.cli import main
from plynx.registry.pack_registry import PackRegistry
from plynx.store import RunStore

FIXTURE = Path(__file__).parent / "fixtures/typed_ports"
CLIP = {"start_ms": 1200, "end_ms": 3400}


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    workspace = tmp_path / "tests/fixtures/typed_ports"
    copytree(FIXTURE, workspace, ignore=ignore_patterns(".plynx", "__pycache__"))
    monkeypatch.chdir(workspace)
    return workspace


def test_typed_workflow(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PLYNX_TEST_NO_IMPORT", "1")
    runner = CliRunner()
    result = runner.invoke(
        main, ["ops", "clips/producer:Produce", "clips/consumer:consume", "--json"]
    )
    assert result.exit_code == 0, result.output
    producer, consumer = json.loads(result.output)
    assert producer["valid"] and consumer["valid"], (producer, consumer)
    legacy = PackRegistry(workspace).get("standard_io/http:HttpGetJson")
    assert legacy and [(port.name, port.type) for port in legacy.outputs] == [
        ("status_code", "int"),
        ("data", "json"),
        ("response_file", "file"),
    ]
    (clip,) = producer["outputs"]
    assert (clip["name"], clip["type"]) == ("clip", "json")
    assert clip["value_type"] == {
        "id": "clips:ClipRange",
        "version": 1,
        "validator": "clips.types:validate_clip",
        "example": CLIP,
        "json_schema": {
            "type": "object",
            "additionalProperties": False,
            "required": list(CLIP),
            "properties": {k: {"type": "integer"} for k in CLIP},
        },
    }
    assert clip["widget"] == {
        "id": "clips:clip_editor",
        "value_id": "clips:ClipRange",
        "versions": [1],
        "context": {},
        "views": {
            "mini": {
                "html": "assets/mini.html",
                "editable": False,
                "confirm_edits": False,
                "css": None,
                "js": None,
            },
            "full": {
                "html": "assets/full.html",
                "css": "assets/view.css",
                "js": "assets/view.js",
                "editable": True,
                "confirm_edits": False,
            },
        },
    }
    (field,) = consumer["inputs"]
    assert field["value_type"] == clip["value_type"] and field["widget"] is None
    assert field["default"] == {"start_ms": 0, "end_ms": 1}
    result = runner.invoke(main, ["validate", "workflow.yaml"])
    assert result.exit_code == 0, result.output
    monkeypatch.delenv("PLYNX_TEST_NO_IMPORT")
    # Preserve the fixture lockfile's relative dependency on the checkout SDK.
    sdk = Path(__file__).resolve().parents[1] / "packages/plynx-sdk"
    copytree(
        sdk,
        workspace.parents[2] / "packages/plynx-sdk",
        ignore=ignore_patterns("__pycache__", "dist", ".venv"),
    )
    result = runner.invoke(main, ["run", "--no-cache", "--non-interactive", "workflow.yaml"])
    assert result.exit_code == 0, result.output
    store = RunStore(workspace)
    (run,) = store.list_runs()
    for node in ("wired", "inline"):
        directory = store.node_dir(run.id, node)
        expected = {"kind": "scalar", "value": CLIP}
        assert json.loads((directory / "inputs.json").read_text())["inputs"] == {"clip": expected}
        assert json.loads((directory / "outputs.json").read_text())["outputs"] == {
            "result": expected
        }

    empty_result = store.node_dir(run.id, "emptied") / "result.json"
    assert json.loads(empty_result.read_text())["outputs"]["result"] == {
        "kind": "scalar",
        "value": {"clips": []},
    }


def test_invalid_declaration_after_cached_discovery(workspace: Path) -> None:
    registry = PackRegistry(workspace)
    entry = registry.get("clips/producer:Produce")
    assert entry and entry.valid
    path = workspace / "custom_packs/clips/src/clips/types.py"
    path.write_text(path.read_text().replace("end_ms: int", "end_ms: Missing"))
    registry.refresh()
    error = registry.get("clips/types:<declaration_error>")
    assert error and not error.valid
    assert "clips.types.ClipRange" in str(error.error) and "end_ms" in str(error.error)
    entry = registry.get("clips/producer:Produce")
    assert entry and not entry.valid and "clip" in str(entry.error)


def test_old_renderer_lookup(workspace: Path) -> None:
    registry = PackRegistry(workspace)
    assert registry.resolve_widget("clips:clip_editor", "clips:ClipRange", 1)
    assert registry.resolve_widget("clips:clip_editor", "clips:ClipRange", 2) is None
    (workspace / "custom_packs/clips/src/clips/assets/mini.html").unlink()
    registry.refresh()
    assert registry.resolve_widget("clips:clip_editor", "clips:ClipRange", 1) is None
    producer = registry.get("clips/producer:Produce")
    assert producer and not producer.valid and "mini.html" in str(producer.error)
    consumer = registry.get("clips/consumer:consume")
    assert consumer and consumer.valid
    error = registry.get("clips/types:<declaration_error>")
    assert error and "mini.html" in str(error.error)


@pytest.mark.parametrize(
    ("fixture", "op_id", "port_name", "direction", "widget_name", "context"),
    [
        ("typed_ports", "clips/producer:Produce", "clip", "outputs", "clip_editor", {"unit": "ms"}),
        (
            "color_widgets",
            "palette/ops:VariantShowcase",
            "mini_only",
            "inputs",
            "color_mini_only",
            {"channels": ["red", "green", "blue"]},
        ),
    ],
)
def test_declared_widget_context(
    tmp_path: Path,
    fixture: str,
    op_id: str,
    port_name: str,
    direction: str,
    widget_name: str,
    context: dict[str, Any],
) -> None:
    workspace = tmp_path / fixture
    copytree(FIXTURE.parent / fixture, workspace, ignore=ignore_patterns(".plynx", "__pycache__"))
    pack = op_id.split("/")[0]
    path = workspace / f"custom_packs/{pack}/src/{pack}/types.py"
    declaration = f"{widget_name} = Widget(\n"
    source = path.read_text()
    assert declaration in source
    path.write_text(source.replace(declaration, f"{declaration}    context={context!r},\n"))

    registry = PackRegistry(workspace)
    entry = registry.get(op_id)
    assert entry and entry.valid, entry
    port = next(port for port in getattr(entry, direction) if port.name == port_name)
    assert port.widget and port.widget.model_dump()["context"] == context
    assert port.value_type and "context" not in port.value_type.json_schema["properties"]


@pytest.mark.parametrize(
    "edit,expected",
    [
        ("clip_editor = Widget(value=ClipRange, versions=[1], views={})", "duplicate declaration"),
        (
            "@value_type(version=1, validator=unknown, example={})\nclass Broken(TypedDict):\n    i: int",
            "validator",
        ),
    ],
)
def test_bad_declarations(workspace: Path, edit: str, expected: str) -> None:
    path = workspace / "custom_packs/clips/src/clips/types.py"
    with path.open("a", encoding="utf-8") as f:
        f.write("\n" + edit)
    error = PackRegistry(workspace).get("clips/types:<declaration_error>")
    assert error and not error.valid and expected in str(error.error)


def test_invalid_literal(workspace: Path) -> None:
    path = workspace / "workflow.yaml"
    path.write_text(path.read_text().replace("end_ms: 3400", "end_ms: true"))
    result = CliRunner().invoke(main, ["validate", "workflow.yaml"])
    assert result.exit_code == 1 and "clip.end_ms" in result.output


def test_port_local_editor_and_version_compatibility(workspace: Path) -> None:
    src = workspace / "custom_packs/clips/src/clips"
    types = src / "types.py"
    with types.open("a", encoding="utf-8") as f:
        f.write(
            '\nother = Widget(value=ClipRange, versions=[1, 2], views={"mini": {"html": "assets/mini.html", "editable": True}})\n'
        )
    consumer = src / "consumer.py"
    consumer.write_text(
        "from typing import Annotated\nfrom clips.types import other as editor\n"
        + consumer.read_text().replace("clip: ClipRange =", "clip: Annotated[ClipRange, editor] =")
    )
    registry = PackRegistry(workspace)
    entry = registry.get("clips/consumer:consume")
    assert entry and entry.valid and entry.inputs[0].widget
    assert entry.inputs[0].widget.id == "clips:other"
    assert entry.outputs[0].widget is None
    types.write_text(types.read_text().replace("versions=[1, 2]", "versions=[2]"))
    registry.refresh()
    entry = registry.get("clips/consumer:consume")
    assert entry and not entry.valid and "clip: Incompatible" in str(entry.error)
    producer = registry.get("clips/producer:Produce")
    assert producer and producer.valid


@pytest.fixture
def review_workspace(workspace: Path) -> Path:
    sdk = Path(__file__).resolve().parents[1] / "packages/plynx-sdk"
    copytree(
        sdk,
        workspace.parents[2] / "packages/plynx-sdk",
        ignore=ignore_patterns("__pycache__", "dist"),
    )
    (workspace / "workflow.yaml").write_text("""version: 1
name: review
nodes:
  producer:
    op: clips/producer:Produce
  review:
    op: clips/review:review
    inputs:
      duration_ms: 5000
      clip: $producer.clip
  consume:
    op: clips/consumer:consume
    inputs:
      clip: $review.result
""")
    return workspace


def test_checkpoint_review_cli(review_workspace: Path) -> None:
    workspace = review_workspace
    import subprocess
    import sys

    cli = Path(sys.executable).with_name("plynx.exe" if sys.platform == "win32" else "plynx")

    def invoke(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(cli), *args], cwd=workspace, capture_output=True, text=True, check=False
        )

    result = invoke("run", "--non-interactive", "workflow.yaml")
    assert result.returncode == 2, result.stderr
    store = RunStore(workspace)
    (run,) = store.list_runs()
    for start, end, expected in [(3400, 1200, 2), (1200, 5001, 2), (1200, 3400, 0)]:
        (workspace / "answers.json").write_text(
            json.dumps({"review.cp_0": {"$typed": {"start_ms": start, "end_ms": end}}})
        )
        result = invoke("resume", run.id, "--non-interactive", "--answers", "answers.json")
        assert result.returncode == expected, result.stderr
        cp = store.get_checkpoint(run.id, "review", "cp_0")
        assert cp and cp.typed and cp.typed["context"] == {"duration_ms": 5000}
        if expected:
            assert cp.answer is None and "value.end_ms" in result.stderr
    output = json.loads((store.node_dir(run.id, "consume") / "outputs.json").read_text())
    assert output["outputs"]["result"]["value"] == CLIP


def test_changed_review_and_http_race(
    review_workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio
    from unittest.mock import AsyncMock

    import httpx
    from plynx.server import create_app
    from plynx.server.state import ServerState

    workspace = review_workspace
    runner = CliRunner()
    result = runner.invoke(main, ["run", "--non-interactive", "workflow.yaml"])
    assert result.exit_code == 2
    store = RunStore(workspace)
    (run,) = store.list_runs()
    cp = store.get_checkpoint(run.id, "review", "cp_0")
    assert cp and cp.typed
    source = workspace / "custom_packs/clips/src/clips/review.py"
    source.write_text(source.read_text() + "\n# revised review\n")
    producer = store.node_dir(run.id, "producer") / "result.json"
    before = producer.stat().st_mtime_ns
    result = runner.invoke(main, ["resume", run.id, "--non-interactive"])
    assert result.exit_code == 2, (result.output, result.exception)
    new = store.get_checkpoint(run.id, "review", "cp_0")
    assert new and new.typed and new.occurrence_id != cp.occurrence_id
    assert new.typed["revision"] != cp.typed["revision"]
    assert before == producer.stat().st_mtime_ns
    assert list((store.node_dir(run.id, "review") / "attempts").glob("*/checkpoint.json"))
    state = store.get_run_state(run.id)
    assert state and any(
        d.occurrence_id == cp.occurrence_id and d.outcome == "superseded" for d in state.decisions
    )

    monkeypatch.setattr(ServerState, "auto_resume_if_unowned", AsyncMock())

    async def submit() -> None:
        transport = httpx.ASGITransport(app=create_app(workspace))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            path = f"/api/v1/runs/{run.id}/checkpoints/review/cp_0/answer"
            old = await client.post(path, json={"typed": CLIP, "occurrence_id": cp.occurrence_id})
            assert old.status_code == 409
            body = {"occurrence_id": new.occurrence_id, "typed": CLIP}
            bad = await client.post(path, json=dict(body, typed=dict(CLIP, end_ms=5001)))
            assert bad.status_code == 422 and "value.end_ms" in bad.json()["error"]["fields"]
            alternatives = [body, dict(body, typed=dict(CLIP, end_ms=4200))]
            responses = await asyncio.gather(*(client.post(path, json=b) for b in alternatives))
            assert sorted(r.status_code for r in responses) == [200, 409]
            winner = next(
                b for b, r in zip(alternatives, responses, strict=True) if r.status_code == 200
            )
            assert (await client.post(path, json=winner)).status_code == 200

    asyncio.run(submit())
    result = runner.invoke(main, ["resume", run.id, "--non-interactive"])
    assert result.exit_code == 0, (result.output, result.exception)


def test_reset_during_validation(review_workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from plynx.engine import typed_reviews
    from plynx.engine.reset import apply_reset, plan_reset

    runner = CliRunner()
    assert runner.invoke(main, ["run", "--non-interactive", "workflow.yaml"]).exit_code == 2
    store = RunStore(review_workspace)
    (run,) = store.list_runs()
    cp = store.get_checkpoint(run.id, "review", "cp_0")
    assert cp
    registry = PackRegistry(review_workspace)
    plan = plan_reset(store, registry, run.id, ["review"])
    validated, release = threading.Event(), threading.Event()
    validate = typed_reviews.validate_review

    def paused(root: Path, request: dict[str, Any], encoded: str) -> PackRegistry:
        result = validate(root, request, encoded)
        validated.set()
        assert release.wait(10)
        return result

    monkeypatch.setattr(typed_reviews, "validate_review", paused)
    with ThreadPoolExecutor() as pool:
        attempt = pool.submit(
            store.answer_checkpoint,
            run.id,
            "review",
            "cp_0",
            json.dumps({"$typed": CLIP}),
            occurrence_id=cp.occurrence_id,
        )
        try:
            assert validated.wait(10)
            apply_reset(store, registry, run.id, ["review"], plan.plan_id)
        finally:
            release.set()
        assert not attempt.result()
    assert runner.invoke(main, ["resume", run.id, "--non-interactive"]).exit_code == 2
    fresh = store.get_checkpoint(run.id, "review", "cp_0")
    assert fresh and fresh.occurrence_id != cp.occurrence_id and fresh.answer is None


def test_review_cache_history_and_agent_answer(review_workspace: Path) -> None:
    from plynx.engine.reset import apply_reset, plan_reset

    workspace = review_workspace
    store = RunStore(workspace)
    registry = PackRegistry(workspace)
    runner = CliRunner()
    keys = []
    for index, end in enumerate((3400, 3401)):
        value = dict(CLIP, end_ms=end)
        answers = workspace / "answers.json"
        answers.write_text(json.dumps({"review.cp_0": {"$typed": value}}))
        if index == 0:
            command = ["run", "workflow.yaml"]
        else:
            (run,) = store.list_runs()
            plan = plan_reset(store, registry, run.id, ["review"])
            apply_reset(store, registry, run.id, ["review"], plan.plan_id)
            command = ["resume", run.id]
        result = runner.invoke(main, [*command, "--non-interactive", "--answers", str(answers)])
        assert result.exit_code == 0, (result.output, result.exception)
        (run,) = store.list_runs()
        state = store.get_run_state(run.id)
        assert state and state.decisions[-1].answer == {"$typed": value}
        keys.append(state.nodes["review"].cache_key)
        if index:
            assert state.decisions[0].answer == {"$typed": CLIP}
            assert state.decisions[0].outcome == "superseded"
    assert all(keys) and len(set(keys)) == 2


@pytest.mark.parametrize("failure", ["crash", "timeout"])
def test_validator_failure_leaves_review_open(
    review_workspace: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    from plynx.engine import typed_reviews

    workspace = review_workspace
    types = workspace / "custom_packs/clips/src/clips/types.py"
    statement = (
        "raise RuntimeError('unavailable')" if failure == "crash" else "__import__('time').sleep(2)"
    )
    types.write_text(
        types.read_text().replace(
            "    if not 0 <=", f'    if context.get("fail"):\n        {statement}\n    if not 0 <='
        )
    )
    source = types.with_name("review.py")
    source.write_text(
        source.read_text().replace(
            'context={"duration_ms": duration_ms}',
            'context={"duration_ms": duration_ms, "fail": True}',
        )
    )
    monkeypatch.setattr(typed_reviews, "VALIDATOR_TIMEOUT_SECONDS", 0.5)
    runner = CliRunner()
    answers = workspace / "answers.json"
    answers.write_text(json.dumps({"review.cp_0": {"$typed": CLIP}}))
    result = runner.invoke(
        main, ["run", "workflow.yaml", "--non-interactive", "--answers", str(answers)]
    )
    assert result.exit_code == 2, result.output
    assert ("Validator crashed" if failure == "crash" else "Validator timed out") in result.output
    store = RunStore(workspace)
    (run,) = store.list_runs()
    cp = store.get_checkpoint(run.id, "review", "cp_0")
    assert cp and cp.answer is None


@pytest.mark.parametrize("dependency", ["review.py", "uv.lock"])
def test_revision_restarts_prior_questions(review_workspace: Path, dependency: str) -> None:
    workspace = review_workspace
    pack = workspace / "custom_packs/clips"
    source = pack / "src/clips/review.py"
    source.write_text(
        source.read_text()
        .replace("import checkpoint_typed", "import checkpoint, checkpoint_typed")
        .replace(
            "    return checkpoint_typed(",
            '    checkpoint("Confirm")\n    return checkpoint_typed(',
        )
    )
    runner = CliRunner()
    result = runner.invoke(main, ["run", "workflow.yaml", "--non-interactive"])
    assert result.exit_code == 2, result.output
    store = RunStore(workspace)
    (run,) = store.list_runs()
    result = runner.invoke(
        main, ["resume", run.id, "--non-interactive", "--answer", "review.cp_0=ok"]
    )
    assert result.exit_code == 2, result.output
    old = store.get_checkpoint(run.id, "review", "cp_1")
    assert old and old.typed
    if dependency == "uv.lock":
        lock = pack / dependency
        lock.write_text(lock.read_text() + "\n# dependency revision\n")
    else:
        source.write_text(
            source.read_text().replace('checkpoint("Confirm")', 'checkpoint("Confirm revision")')
        )
    result = runner.invoke(main, ["resume", run.id, "--non-interactive"])
    assert result.exit_code == 2, (result.output, result.exception)
    fresh = store.get_checkpoint(run.id, "review", "cp_0")
    assert fresh and fresh.answer is None and fresh.occurrence_id != "review.cp_0"
    if dependency == "review.py":
        assert fresh.question == "Confirm revision"
    assert store.get_checkpoint(run.id, "review", "cp_1") is None
    state = store.get_run_state(run.id)
    assert (
        state and state.decisions[0].answer == "ok" and state.decisions[0].outcome == "superseded"
    )
    assert "review" in store.reset_execution_state(run.id)[0]


@pytest.mark.parametrize("binding", ["$producer.clip", "{start_ms: 1200, end_ms: 3400}"])
def test_bound_input_domain_validation(review_workspace: Path, binding: str) -> None:
    workflow = review_workspace / "workflow.yaml"
    workflow.write_text(
        workflow.read_text()
        .replace("clip: $producer.clip", f"clip: {binding}")
        .replace("duration_ms: 5000", "duration_ms: 3000")
    )
    result = CliRunner().invoke(main, ["run", "workflow.yaml", "--non-interactive"])
    assert result.exit_code == 1
    store = RunStore(review_workspace)
    (run,) = store.list_runs()
    assert "exceeds duration" in (store.run_dir(run.id) / "logs" / "review.stderr.log").read_text()
    assert store.get_checkpoint(run.id, "review", "cp_0") is None


def test_review_artifact_identity(review_workspace: Path) -> None:
    from plynx_sdk.protocol import CheckpointManifest, InputsManifest

    source = review_workspace / "custom_packs/clips/src/clips/review.py"
    source.write_text(
        "from pathlib import Path\n"
        + source.read_text()
        .replace("duration_ms: int)", "duration_ms: int, media: Path)")
        .replace("suggestion=clip", 'sources=["media"], suggestion=clip')
    )
    media = review_workspace / "input.txt"
    media.write_text("recorded source")
    workflow = review_workspace / "workflow.yaml"
    workflow.write_text(
        workflow.read_text().replace(
            "duration_ms: 5000", "duration_ms: 5000\n      media: input.txt"
        )
    )
    result = CliRunner().invoke(main, ["run", "workflow.yaml", "--non-interactive"])
    assert result.exit_code == 2, result.output
    store = RunStore(review_workspace)
    (run,) = store.list_runs()
    cp = store.get_checkpoint(run.id, "review", "cp_0")
    assert cp and cp.typed
    directory = store.node_dir(run.id, "review")
    manifest = InputsManifest.from_json((directory / "inputs.json").read_bytes())
    assert cp.typed["sources"]["media"] == manifest.inputs["media"].to_dict()
    assert cp.typed["suggestion"] == CLIP and cp.answer is None
    request = CheckpointManifest.from_json((directory / "checkpoint.json").read_bytes())
    assert request.typed and request.typed["sources"] == ["media"]


def test_core_and_external_color_widget_bundles_and_checkpoint_binding(
    tmp_path: Path,
) -> None:
    """Core standard_io and external palette pack resolve widget bundles through one contract."""
    import asyncio
    from typing import Annotated

    import httpx
    from plynx.server import create_app
    from plynx_sdk import checkpoint_context, checkpoint_typed
    from plynx_sdk.checkpoint import CheckpointInterrupt
    from standard_io.color import AskRgbColor, RgbToHex
    from standard_io.types import RgbColor, rgb_color_picker

    color_fixture = Path(__file__).parent / "fixtures/color_widgets"
    ws = tmp_path / "tests/fixtures/color_widgets"
    copytree(color_fixture, ws, ignore=ignore_patterns(".plynx", "__pycache__"))
    sdk = Path(__file__).resolve().parents[1] / "packages/plynx-sdk"
    copytree(
        sdk,
        ws.parents[2] / "packages/plynx-sdk",
        ignore=ignore_patterns("__pycache__", "dist", ".venv"),
    )

    # Unit-test RgbToHex and AskRgbColor on >= 2 distinct input shapes
    formatter = RgbToHex()
    assert formatter.run({"r": 0, "g": 128, "b": 255}) == {
        "color": {"r": 0, "g": 128, "b": 255},
        "hex": "#0080FF",
    }
    assert formatter.run({"r": 12, "g": 34, "b": 56}) == {
        "color": {"r": 12, "g": 34, "b": 56},
        "hex": "#0C2238",
    }

    asker = AskRgbColor()
    with pytest.raises(CheckpointInterrupt) as exc_info, checkpoint_context({}):
        asker.run(
            question="Pick accent",
            initial={"r": 10, "g": 20, "b": 30},
            max_channel=200,
        )
    assert exc_info.value.manifest.typed is not None
    assert exc_info.value.manifest.typed["widget_id"] == "standard_io:rgb_color_picker"
    assert exc_info.value.manifest.typed["context"] == {"max_channel": 200}

    with checkpoint_context({"cp_0": {"$typed": {"r": 180, "g": 90, "b": 45}}}):
        assert asker.run() == {
            "color": {"r": 180, "g": 90, "b": 45},
            "hex": "#B45A2D",
        }

    # Explicit keyword widget= and string widget= also bind cleanly; duplicate raises
    with pytest.raises(CheckpointInterrupt) as kw_exc, checkpoint_context({}):
        checkpoint_typed("Pick", RgbColor, widget=rgb_color_picker)
    assert kw_exc.value.manifest.typed is not None
    assert kw_exc.value.manifest.typed["widget_id"] == "standard_io:rgb_color_picker"

    with pytest.raises(ValueError, match="Duplicate widget binding"), checkpoint_context({}):
        checkpoint_typed(
            "Pick",
            Annotated[RgbColor, rgb_color_picker],
            widget=rgb_color_picker,
        )

    async def exercise_routes() -> None:
        transport = httpx.ASGITransport(app=create_app(ws))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            core_mini = await client.get(
                "/api/v1/widgets/standard_io/rgb_color_picker/mini",
                params={"value_id": "standard_io:RgbColor", "version": 1},
            )
            assert core_mini.status_code == 200
            core_bundle = core_mini.json()
            assert core_bundle["widget_id"] == "standard_io:rgb_color_picker"
            assert core_bundle["editable"] is True
            assert "rgb-widget-root" in core_bundle["html"]
            assert core_bundle["css"] and core_bundle["js"]

            ext_full = await client.get(
                "/api/v1/widgets/palette/color_full_only/full",
                params={"value_id": "palette:RgbColor", "version": 1},
            )
            assert ext_full.status_code == 200
            assert ext_full.json()["view"] == "full"

            # Unsupported view on full-only / mini-only returns 404
            no_mini = await client.get(
                "/api/v1/widgets/palette/color_full_only/mini",
                params={"value_id": "palette:RgbColor", "version": 1},
            )
            assert no_mini.status_code == 404

            # Incompatible version and missing widget return 404
            bad_ver = await client.get(
                "/api/v1/widgets/palette/color_both/mini",
                params={"value_id": "palette:RgbColor", "version": 2},
            )
            assert bad_ver.status_code == 404

            missing = await client.get(
                "/api/v1/widgets/palette/does_not_exist/mini",
                params={"value_id": "palette:RgbColor", "version": 1},
            )
            assert missing.status_code == 404

            # Removing asset on disk invalidates lookup cleanly (404 fallback)
            (ws / "custom_packs/palette/src/palette/assets/mini.html").unlink()
            removed = await client.get(
                "/api/v1/widgets/palette/color_mini_only/mini",
                params={"value_id": "palette:RgbColor", "version": 1},
            )
            assert removed.status_code == 404

    asyncio.run(exercise_routes())
