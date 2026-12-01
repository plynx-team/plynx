"""Stage declarations through workflow validation, persistence, and execution."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner
from plynx.api_models import InputPortSpec, OpEntry, OutputPortSpec, StageFields
from plynx.cli import main as cli_main
from plynx.registry import PackRegistry
from plynx.server.app import create_app
from plynx.store import RunStore
from plynx.workflow.models import StagePortRef, parse_input_value, parse_workflow_yaml
from plynx.workflow.mutation import prepare_and_validate_patch
from plynx.workflow.validator import get_stage_fields, validate_workflow
from plynx_sdk.protocol import GraphPatchPayload, ResultManifest, ScalarValue

from tests.fakes import FakeRegistry

EXAMPLE = """\
version: 1
name: stage_example
stages:
  compose:
    title: Compose message
    inputs:
      - ref: $join.b  # Optional Python port.
        label: Suffix
    outputs:
      - ref: $join.text
        label: Message
nodes:
  join:
    op: standard_io/text:Concat
    stage: compose
"""


@pytest.mark.parametrize("stage_id", ["compose", "main"])
def test_stage_fields_rest_round_trip_and_draft_snapshot(tmp_path: Path, stage_id: str) -> None:
    """The documented example resolves from the registry and survives a Graph-style save and run."""
    path = "workflows/compose.yaml"
    file = tmp_path / path
    file.parent.mkdir()
    yaml = EXAMPLE
    if stage_id == "main":
        yaml = (
            yaml.replace("  compose:", "  main:")
            .replace("    title: Compose message\n", "")
            .replace("    stage: compose\n", "")
        )
    file.write_text(yaml, encoding="utf-8")
    app = create_app(tmp_path)

    async def scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            endpoint = f"/api/v1/workflows/{path}"
            response = await client.get(f"{endpoint}/stage-fields")
            assert response.status_code == 200, response.text
            (stage,) = [StageFields.model_validate(row) for row in response.json()]
            assert stage.stage_id == stage_id
            assert [(field.ref, field.label, field.source) for field in stage.inputs] == [
                ("$join.b", "Suffix", "declared"),
                ("$join.a", "a", "required"),
            ]
            assert stage.inputs[0].default == " " and not stage.inputs[0].required
            assert stage.inputs[1].required
            (output,) = stage.outputs
            assert (output.ref, output.label, output.type) == ("$join.text", "Message", "str")

            legacy_inputs = await client.get(f"{endpoint}/inputs")
            assert [(item["node_id"], item["name"]) for item in legacy_inputs.json()] == [
                ("join", "a")
            ]

            edit = (await client.get(endpoint)).json()
            declarations = edit["workflow"]["stages"][stage_id]
            assert declarations["inputs"] == [{"ref": "$join.b", "label": "Suffix"}]
            assert declarations["outputs"] == [{"ref": "$join.text", "label": "Message"}]
            edit["workflow"]["nodes"]["join"]["title"] = "Join strings"
            saved = await client.put(endpoint, json=edit)
            assert saved.status_code == 200, saved.text
            assert (await client.get(endpoint)).json() == edit
            assert "# Optional Python port." in file.read_text(encoding="utf-8")

            declarations["outputs"][0]["label"] = "Draft message"
            launch = await client.post(
                "/api/v1/runs",
                json={
                    "workflow_path": path,
                    "workflow": edit["workflow"],
                    "inputs": {"join.a": "hi"},
                },
            )
            assert launch.status_code == 201, launch.text
            run_id = launch.json()["run_id"]
            await asyncio.wait_for(asyncio.gather(*app.state.background_tasks), timeout=10)
            state = (await client.get(f"/api/v1/runs/{run_id}")).json()
            assert state["status"] == "SUCCESS"
            assert state["workflow_snapshot"]["stages"][stage_id] == declarations
            artifact = await client.get(
                f"/api/v1/runs/{run_id}/nodes/{output.node_id}/outputs/{output.name}"
            )
            assert artifact.status_code == 200, artifact.text
            assert artifact.json() == ScalarValue(value="hi ").to_dict()
            assert (await client.get(endpoint)).json()["workflow"]["stages"][stage_id][
                "outputs"
            ] == [{"ref": "$join.text", "label": "Message"}]

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("list_name", "ref", "reason", "bindings"),
    [
        ("inputs", "join.b", "expected '$node.port'", ""),
        ("outputs", "$gone.text", "missing node", ""),
        ("outputs", "$join.missing", "unknown output port", ""),
        ("inputs", "$join.missing", "unknown input port", ""),
        ("inputs", "$join.text", "wrong direction", ""),
        ("outputs", "$join.b", "wrong direction", ""),
        ("outputs", "$other.text", "belongs to stage 'later'", ""),
        ("inputs", "$join.b", "duplicate reference", ""),
        ("outputs", "$join.text", "duplicate reference", ""),
        ("inputs", "$join.a", "already fixed", "fixed"),
        ("inputs", "$join.a", "already wired", "$seed.text"),
    ],
)
def test_invalid_stage_references(
    tmp_path: Path, list_name: str, ref: str, reason: str, bindings: str
) -> None:
    workflow = parse_workflow_yaml(
        EXAMPLE
        + """\
  seed:
    op: standard_io/demo:Echo
    stage: compose
  other:
    op: standard_io/demo:Echo
    stage: later
"""
    )
    stage = workflow.stages["compose"]
    declarations = stage.inputs if list_name == "inputs" else stage.outputs
    if reason != "duplicate reference":
        declarations.clear()
    declarations.append(StagePortRef(ref=ref))
    if bindings:
        workflow.nodes["join"].inputs["a"] = parse_input_value(bindings)
    errors = [
        issue.message
        for issue in validate_workflow(workflow, PackRegistry(tmp_path))
        if issue.severity == "error"
    ]
    assert len(errors) == 1
    assert f"Stage 'compose' {list_name} {ref!r}" in errors[0]
    assert reason in errors[0]


def test_stage_fields_preserve_direction_order_and_registry_metadata() -> None:
    registry = FakeRegistry(
        [
            OpEntry(
                id="test/io:Fields",
                pack="test",
                module="io",
                name="Fields",
                kind="class",
                title="Fields",
                source="io.py",
                inputs=[
                    InputPortSpec(name="count", type="int", min=0, max=12, step=2),
                    InputPortSpec(name="text", type="str"),
                    InputPortSpec(
                        name="style",
                        type="str",
                        options=["one", "two"],
                        required=False,
                        default="one",
                    ),
                    InputPortSpec(name="file", type="file", media="text/plain", required=False),
                ],
                outputs=[
                    OutputPortSpec(name="text", type="str"),
                    OutputPortSpec(name="file", type="file", media="text/plain"),
                ],
            ),
            OpEntry(
                id="test/io:Validator",
                pack="test",
                module="io",
                name="Validator",
                kind="class",
                agent_role="validator",
                title="Validator",
                source="io.py",
                inputs=[InputPortSpec(name="folder", type="directory")],
            ),
        ]
    )
    workflow = parse_workflow_yaml("""\
version: 1
stages:
  main:
    inputs:
      - ref: $second.style
      - ref: $first.text
      - ref: $second.file
    outputs:
      - ref: $first.file
      - ref: $first.text
    validator:
      op: test/io:Validator
nodes:
  first:
    op: test/io:Fields
  second:
    op: test/io:Fields
  legacy:
    op: test/io:Fields
    stage: later
    inputs: {text: $first.text}
""")
    assert not [
        issue for issue in validate_workflow(workflow, registry) if issue.severity == "error"
    ]
    stage, legacy = get_stage_fields(workflow, registry)
    assert stage.stage_id == "main"
    assert [field.ref for field in stage.inputs] == [
        "$second.style",
        "$first.text",
        "$second.file",
        "$first.count",
        "$second.count",
        "$second.text",
        "$__stage_validator__main.folder",
    ]
    assert stage.inputs[0].options == ["one", "two"]
    assert stage.inputs[0].default == "one"
    assert stage.inputs[1].label == stage.outputs[1].label == "text"
    assert stage.inputs[2].media == stage.outputs[0].media == "text/plain"
    assert (stage.inputs[3].min, stage.inputs[3].max, stage.inputs[3].step) == (0, 12, 2)
    assert stage.inputs[-1].type == "directory"
    assert [field.ref for field in stage.outputs] == ["$first.file", "$first.text"]
    assert legacy.stage_id == "later"
    assert [field.ref for field in legacy.inputs] == ["$legacy.count"]
    assert legacy.outputs == []


def test_cli_label_only_edit_reuses_cache_and_accepts_overrides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    file = tmp_path / "compose.yaml"
    store = RunStore(tmp_path)
    runner = CliRunner()
    for yaml, cache_hit, suffix in (
        (EXAMPLE, False, "!"),
        (EXAMPLE.replace("Suffix", "Ending").replace("Message", "Result"), True, "!"),
        (EXAMPLE, False, "?"),
    ):
        file.write_text(yaml, encoding="utf-8")
        result = runner.invoke(
            cli_main,
            [
                "run",
                "--non-interactive",
                "--set",
                "join.a=hi",
                "--set",
                f"join.b={suffix}",
                str(file),
            ],
        )
        assert result.exit_code == 0, result.output
        run_id = result.output.strip().split("run_id: ")[-1]
        state = store.get_run_state(run_id)
        assert state is not None and state.workflow_snapshot is not None
        assert state.nodes["join"].cache_hit is cache_hit
        assert state.workflow_snapshot == parse_workflow_yaml(yaml)
        manifest = ResultManifest.from_json(
            (store.node_dir(run_id, "join") / "result.json").read_text(encoding="utf-8")
        )
        assert manifest.outputs["text"] == ScalarValue(value=f"hi{suffix}")


def test_cli_api_and_candidate_patch_reject_binding_a_declared_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    file = tmp_path / "compose.yaml"
    invalid = EXAMPLE + '    inputs: {b: "fixed"}\n'
    file.write_text(invalid, encoding="utf-8")
    expected = "Stage 'compose' inputs '$join.b': input is already fixed in YAML"

    runner = CliRunner()
    for command in ("validate", "run"):
        result = runner.invoke(cli_main, [command, str(file)])
        assert result.exit_code == 1
        assert expected in result.output

    app = create_app(tmp_path)

    async def scenario() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            for response in (
                await client.post("/api/v1/runs", json={"workflow_path": file.name}),
                await client.get(f"/api/v1/workflows/{file.name}/stage-fields"),
            ):
                assert response.status_code == 422
                assert response.json()["error"]["message"] == expected
            draft = parse_workflow_yaml(invalid).model_dump(mode="json")
            preview = await client.post("/api/v1/workflows/stage-fields", json={"workflow": draft})
            assert preview.status_code == 422
            error = preview.json()["error"]
            assert error["issues"] == [
                {"severity": "error", "stage_id": "compose", "message": expected}
            ]
            (stage,) = [StageFields.model_validate(row) for row in error["stage_fields"]]
            assert [field.ref for field in stage.inputs] == ["$join.a"]
            assert RunStore(tmp_path).list_runs() == []

    asyncio.run(scenario())

    mutation, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=EXAMPLE.encode(),
        old_snapshot=parse_workflow_yaml(EXAMPLE),
        patch=GraphPatchPayload(reason="Set suffix", rewire_inputs={"join": {"b": "fixed"}}),
        injected_by="supervisor",
        default_stage="compose",
        registry=PackRegistry(tmp_path),
    )
    assert not mutation.valid
    assert expected in [issue.message for issue in mutation.issues]
