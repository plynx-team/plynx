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
from plynx.workflow.models import (
    StagePortRef,
    Workflow,
    load_workflow,
    parse_input_value,
    parse_workflow_yaml,
)
from plynx.workflow.mutation import prepare_and_validate_patch
from plynx.workflow.validator import (
    STAGE_MAX_RECOMMENDED_INPUTS,
    STAGE_MAX_RECOMMENDED_LABEL_LEN,
    STAGE_MAX_RECOMMENDED_OUTPUTS,
    get_stage_fields,
    get_unbound_run_inputs,
    validate_workflow,
)
from plynx_sdk.protocol import GraphPatchPayload, ResultManifest, ScalarValue

from tests.fakes import FakeRegistry
from tests.test_docs_snippets import DOC_FILES, _extract_code_blocks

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


def test_cli_api_and_candidate_patch_reject_wiring_a_declared_input_and_allow_preset(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    file = tmp_path / "compose.yaml"
    with_seed = (
        EXAMPLE
        + """\
  seed:
    op: standard_io/demo:Echo
    stage: compose
    inputs:
      text: fixed
"""
    )
    invalid = with_seed.replace("  seed:\n", '    inputs: {b: "$seed.text"}\n  seed:\n')
    file.write_text(invalid, encoding="utf-8")
    expected = "Stage 'compose' inputs '$join.b': input is already wired in YAML"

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

            # A YAML literal on a declared input is valid and surfaces as a stage preset.
            preset_draft = parse_workflow_yaml(EXAMPLE + '    inputs: {b: "fixed"}\n').model_dump(
                mode="json"
            )
            ok_preview = await client.post(
                "/api/v1/workflows/stage-fields", json={"workflow": preset_draft}
            )
            assert ok_preview.status_code == 200, ok_preview.text
            (ok_stage,) = [StageFields.model_validate(row) for row in ok_preview.json()]
            assert ok_stage.inputs[0].ref == "$join.b"
            assert ok_stage.inputs[0].has_preset is True
            assert ok_stage.inputs[0].preset == "fixed"

    asyncio.run(scenario())

    mutation, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=with_seed.encode(),
        old_snapshot=parse_workflow_yaml(with_seed),
        patch=GraphPatchPayload(reason="Wire suffix", rewire_inputs={"join": {"b": "$seed.text"}}),
        injected_by="supervisor",
        default_stage="compose",
        registry=PackRegistry(tmp_path),
    )
    assert not mutation.valid
    assert expected in [issue.message for issue in mutation.issues]

    preset_mutation, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=EXAMPLE.encode(),
        old_snapshot=parse_workflow_yaml(EXAMPLE),
        patch=GraphPatchPayload(reason="Set suffix preset", rewire_inputs={"join": {"b": "fixed"}}),
        injected_by="supervisor",
        default_stage="compose",
        registry=PackRegistry(tmp_path),
    )
    assert preset_mutation.valid, preset_mutation.issues


def test_bach_midi_and_falsy_presets_pin_save_reload_unpin(tmp_path: Path) -> None:
    """Pin, relabel, save, reload, and unpin preserve Bach's 84 BPM, MIDI path, and falsy presets."""
    import shutil

    root = Path(__file__).resolve().parent.parent
    (tmp_path / "plynx.yaml").write_text(
        f"workflows: workflows\npacks:\n  - {(root / 'examples' / 'custom_packs').as_posix()}\n",
        encoding="utf-8",
    )
    sample_rel = "examples/samples/bwv_846_prelude_c_major.mid"
    dst_sample = tmp_path / sample_rel
    dst_sample.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(root / sample_rel, dst_sample)

    wf_rel = "workflows/bach_prelude_c_major.yaml"
    wf_file = tmp_path / wf_rel
    wf_file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(root / "examples" / "workflows" / "bach_prelude_c_major.yaml", wf_file)

    app = create_app(tmp_path)

    async def scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            endpoint = f"/api/v1/workflows/{wf_rel}"
            doc = (await client.get(endpoint)).json()
            midi_inputs = doc["workflow"]["nodes"]["midi"]["inputs"]
            assert midi_inputs["midi"] == sample_rel
            assert midi_inputs["tempo_bpm"] == 84
            midi_inputs["transpose_semitones"] = 0

            # Pin MIDI path, 84 BPM, and falsy 0 transpose
            doc["workflow"]["stages"]["arrangement"]["inputs"] = [
                {"ref": "$midi.midi", "label": "MIDI File"},
                {"ref": "$midi.tempo_bpm", "label": "Tempo (BPM)"},
                {"ref": "$midi.transpose_semitones", "label": "Transpose"},
            ]
            saved = await client.put(endpoint, json=doc)
            assert saved.status_code == 200, saved.text

            reloaded = (await client.get(endpoint)).json()
            assert reloaded["workflow"]["nodes"]["midi"]["inputs"] == {
                "midi": sample_rel,
                "tempo_bpm": 84,
                "transpose_semitones": 0,
            }
            fields_res = await client.get(f"{endpoint}/stage-fields")
            assert fields_res.status_code == 200, fields_res.text
            arrangement = StageFields.model_validate(fields_res.json()[0])
            assert [
                (f.ref, f.label, f.has_preset, f.preset, f.default, f.required)
                for f in arrangement.inputs
            ] == [
                ("$midi.midi", "MIDI File", True, sample_rel, None, True),
                ("$midi.tempo_bpm", "Tempo (BPM)", True, 84, 120.0, False),
                ("$midi.transpose_semitones", "Transpose", True, 0, 0, False),
            ]
            assert (await client.get(f"{endpoint}/inputs")).json() == []

            # Edit label and save -> literal preset stays intact
            reloaded["workflow"]["stages"]["arrangement"]["inputs"][1]["label"] = "Concert Tempo"
            assert (await client.put(endpoint, json=reloaded)).status_code == 200
            after_label = (await client.get(endpoint)).json()
            assert after_label["workflow"]["nodes"]["midi"]["inputs"]["tempo_bpm"] == 84
            assert (
                after_label["workflow"]["stages"]["arrangement"]["inputs"][1]["label"]
                == "Concert Tempo"
            )

            # Unpin tempo_bpm and save -> 84 BPM literal stays on the node
            after_label["workflow"]["stages"]["arrangement"]["inputs"] = [
                item
                for item in after_label["workflow"]["stages"]["arrangement"]["inputs"]
                if item["ref"] != "$midi.tempo_bpm"
            ]
            assert (await client.put(endpoint, json=after_label)).status_code == 200
            after_unpin = (await client.get(endpoint)).json()
            assert after_unpin["workflow"]["nodes"]["midi"]["inputs"] == {
                "midi": sample_rel,
                "tempo_bpm": 84,
                "transpose_semitones": 0,
            }

    asyncio.run(scenario())

    # Verify all falsy scalar presets (0, 0.0, False, "", [], {}, None on nullable)
    falsy_reg = FakeRegistry(
        [
            OpEntry(
                id="test/io:FalsyOp",
                pack="test",
                module="io",
                name="FalsyOp",
                kind="class",
                title="Falsy Op",
                source="io.py",
                inputs=[
                    InputPortSpec(name="zero_int", type="int", required=False, default=5),
                    InputPortSpec(name="zero_float", type="float", required=False, default=1.5),
                    InputPortSpec(name="flag", type="bool", required=False, default=True),
                    InputPortSpec(name="empty_str", type="str", required=False, default="x"),
                    InputPortSpec(name="empty_list", type="json", required=False, default=[1]),
                    InputPortSpec(name="empty_dict", type="json", required=False, default={"k": 1}),
                    InputPortSpec(
                        name="null_opt", type="str", nullable=True, required=True, default=None
                    ),
                ],
                outputs=[],
            )
        ]
    )
    falsy_presets = {
        "zero_int": 0,
        "zero_float": 0.0,
        "flag": False,
        "empty_str": "",
        "empty_list": [],
        "empty_dict": {},
        "null_opt": None,
    }
    falsy_wf = Workflow.model_validate(
        {
            "version": 1,
            "stages": {"main": {"inputs": [{"ref": f"$n.{k}"} for k in falsy_presets]}},
            "nodes": {"n": {"op": "test/io:FalsyOp", "inputs": falsy_presets}},
        }
    )
    assert validate_workflow(falsy_wf, falsy_reg) == []
    (falsy_stage,) = get_stage_fields(falsy_wf, falsy_reg)
    assert {f.name: (f.has_preset, f.preset) for f in falsy_stage.inputs} == {
        k: (True, v) for k, v in falsy_presets.items()
    }

    # Non-nullable port with a default rejects null literal at validation time
    null_bad_wf = Workflow.model_validate(
        {
            "version": 1,
            "stages": {"main": {"inputs": [{"ref": "$n.zero_int"}]}},
            "nodes": {"n": {"op": "test/io:FalsyOp", "inputs": {"zero_int": None}}},
        }
    )
    null_errors = [i for i in validate_workflow(null_bad_wf, falsy_reg) if i.severity == "error"]
    assert len(null_errors) == 1
    assert "cannot be null" in null_errors[0].message


def _make_wide_stage_registry() -> FakeRegistry:
    return FakeRegistry(
        [
            OpEntry(
                id="test/io:WideOp",
                pack="test",
                module="io",
                name="WideOp",
                kind="class",
                title="Wide Op",
                source="io.py",
                inputs=[
                    InputPortSpec(
                        name=f"in_{idx}",
                        type="str",
                        required=False,
                        default=f"d{idx}",
                    )
                    for idx in range(STAGE_MAX_RECOMMENDED_INPUTS + 2)
                ],
                outputs=[
                    OutputPortSpec(name=f"out_{idx}", type="str")
                    for idx in range(STAGE_MAX_RECOMMENDED_OUTPUTS + 2)
                ],
            )
        ]
    )


def test_stage_field_hygiene_thresholds_and_warnings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage hygiene checks warn (non-blocking) on >6 inputs, >3 outputs, and >40-char/multiline labels."""
    reg = _make_wide_stage_registry()

    # Exact thresholds (6 inputs, 3 outputs, 40-char single-line labels) emit 0 warnings.
    at_limit_wf = Workflow.model_validate(
        {
            "version": 1,
            "stages": {
                "compose": {
                    "inputs": [
                        {
                            "ref": f"$wide.in_{idx}",
                            "label": "x" * STAGE_MAX_RECOMMENDED_LABEL_LEN if idx == 0 else None,
                        }
                        for idx in range(STAGE_MAX_RECOMMENDED_INPUTS)
                    ],
                    "outputs": [
                        {
                            "ref": f"$wide.out_{idx}",
                            "label": "y" * STAGE_MAX_RECOMMENDED_LABEL_LEN if idx == 0 else None,
                        }
                        for idx in range(STAGE_MAX_RECOMMENDED_OUTPUTS)
                    ],
                }
            },
            "nodes": {"wide": {"op": "test/io:WideOp", "stage": "compose"}},
        }
    )
    assert validate_workflow(at_limit_wf, reg) == []

    # Exceeding input count (>6) and output count (>3) emits non-blocking stage warnings.
    over_count_wf = Workflow.model_validate(
        {
            "version": 1,
            "stages": {
                "compose": {
                    "inputs": [
                        {"ref": f"$wide.in_{idx}"}
                        for idx in range(STAGE_MAX_RECOMMENDED_INPUTS + 1)
                    ],
                    "outputs": [
                        {"ref": f"$wide.out_{idx}"}
                        for idx in range(STAGE_MAX_RECOMMENDED_OUTPUTS + 1)
                    ],
                }
            },
            "nodes": {"wide": {"op": "test/io:WideOp", "stage": "compose"}},
        }
    )
    count_issues = validate_workflow(over_count_wf, reg)
    assert not [i for i in count_issues if i.severity == "error"]
    assert [(i.severity, i.stage_id, i.message) for i in count_issues] == [
        (
            "warning",
            "compose",
            "Stage 'compose' exposes 7 stage inputs (> 6); keep 1-4 primary run inputs in "
            "stages.compose.inputs and assign defaults on node ports for optional knobs",
        ),
        (
            "warning",
            "compose",
            "Stage 'compose' features 4 stage outputs (> 3); feature 1-2 primary deliverables in "
            "stages.compose.outputs (secondary outputs remain available under 'View all outputs')",
        ),
    ]

    # Labels >40 chars or containing \n / \r on either inputs or outputs emit warnings.
    long_label = "z" * (STAGE_MAX_RECOMMENDED_LABEL_LEN + 1)
    bad_labels_wf = Workflow.model_validate(
        {
            "version": 1,
            "stages": {
                "compose": {
                    "inputs": [
                        {"ref": "$wide.in_0", "label": long_label},
                        {"ref": "$wide.in_1", "label": "Line 1\nLine 2"},
                    ],
                    "outputs": [
                        {"ref": "$wide.out_0", "label": "Line 1\rLine 2"},
                    ],
                }
            },
            "nodes": {"wide": {"op": "test/io:WideOp", "stage": "compose"}},
        }
    )
    label_issues = validate_workflow(bad_labels_wf, reg)
    assert not [i for i in label_issues if i.severity == "error"]
    assert [(i.severity, i.stage_id, i.message) for i in label_issues] == [
        (
            "warning",
            "compose",
            f"Stage 'compose' label for '$wide.in_0' is {len(long_label)} chars (or multiline); "
            "use a concise 2-4 word label (<= 28 chars)",
        ),
        (
            "warning",
            "compose",
            "Stage 'compose' label for '$wide.in_1' is 13 chars (or multiline); "
            "use a concise 2-4 word label (<= 28 chars)",
        ),
        (
            "warning",
            "compose",
            "Stage 'compose' label for '$wide.out_0' is 13 chars (or multiline); "
            "use a concise 2-4 word label (<= 28 chars)",
        ),
    ]

    # CLI `plynx validate` treats stage hygiene issues as non-blocking warnings (exit 0).
    monkeypatch.chdir(tmp_path)
    wf_file = tmp_path / "long_label.yaml"
    wf_file.write_text(
        EXAMPLE.replace("label: Suffix", f"label: {long_label}"),
        encoding="utf-8",
    )
    cli_res = CliRunner().invoke(cli_main, ["validate", str(wf_file)])
    assert cli_res.exit_code == 0, cli_res.output
    assert "warning:" in cli_res.output
    assert "label for '$join.b'" in cli_res.output


def test_example_and_doc_workflows_emit_zero_stage_hygiene_warnings() -> None:
    """All examples/workflows/*.yaml and docs workflow snippets emit zero stage hygiene warnings."""
    from ruamel.yaml import YAML

    root = Path(__file__).resolve().parent.parent
    reg = PackRegistry(root)

    example_files = sorted((root / "examples" / "workflows").glob("*.yaml"))
    assert example_files

    for wf_path in example_files:
        wf = load_workflow(wf_path)
        dummy_inputs = {f"{u.node_id}.{u.name}": "sample" for u in get_unbound_run_inputs(wf, reg)}
        issues = validate_workflow(wf, reg, run_inputs=dummy_inputs)
        non_lock_issues = [i for i in issues if "missing 'uv.lock'" not in i.message]
        assert non_lock_issues == [], f"{wf_path.name} emitted unexpected issues: {non_lock_issues}"

    yaml_loader = YAML(typ="safe")
    for doc_path in DOC_FILES:
        for idx, (lang, code) in enumerate(_extract_code_blocks(doc_path)):
            if lang not in ("yaml", "yml"):
                continue
            parsed = yaml_loader.load(code)
            if isinstance(parsed, dict) and "version" in parsed and "nodes" in parsed:
                wf = Workflow.model_validate(parsed)
                dummy_inputs = {
                    f"{u.node_id}.{u.name}": "sample" for u in get_unbound_run_inputs(wf, reg)
                }
                issues = validate_workflow(wf, reg, run_inputs=dummy_inputs)
                non_lock_issues = [i for i in issues if "missing 'uv.lock'" not in i.message]
                assert non_lock_issues == [], (
                    f"{doc_path.name} snippet #{idx} emitted unexpected issues: {non_lock_issues}"
                )
