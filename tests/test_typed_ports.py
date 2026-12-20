"""Exercise named value discovery, CLI metadata and real harness manifests."""

from __future__ import annotations

import json
from pathlib import Path
from shutil import copytree, ignore_patterns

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
        "views": {
            "mini": {"html": "assets/mini.html", "editable": False, "css": None, "js": None},
            "full": {
                "html": "assets/full.html",
                "css": "assets/view.css",
                "js": "assets/view.js",
                "editable": True,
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
