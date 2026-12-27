"""Tests for deferred stage inputs at stage completion."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
from plynx.api_models import NodeStatus, RunStatus, StageGateStatus
from plynx.engine import Scheduler, SchedulerOptions
from plynx.server.app import create_app
from plynx.store import RunStore
from plynx.workflow.models import Workflow

from tests.fakes import FakeExecutor


def _two_stage_input_workflow() -> Workflow:
    return Workflow.model_validate(
        {
            "version": 1,
            "name": "deferred_input_workflow",
            "stages": {
                "prepare": {"title": "1. Prepare", "require_approval": False},
                "process": {"title": "2. Process", "require_approval": False},
            },
            "nodes": {
                "s1_echo": {
                    "op": "standard_io/demo:Echo",
                    "stage": "prepare",
                    "inputs": {"text": "hello_"},
                },
                "s2_concat": {
                    "op": "standard_io/text:Concat",
                    "stage": "process",
                    "inputs": {"b": "world"},
                },
            },
        }
    )


def test_stage_inputs_deferred_until_previous_stage_completes(tmp_path: Path) -> None:
    """Stage 2 with unbound required input pauses execution until user provides input."""
    store = RunStore(tmp_path)
    executor = FakeExecutor()
    scheduler = Scheduler(store, executor)
    wf = _two_stage_input_workflow()

    async def _run_and_provide_input() -> str:
        run_task = asyncio.create_task(
            scheduler.run(
                wf,
                options=SchedulerOptions(concurrency=2, no_cache=True, poll_interval=0.01),
            )
        )

        run_id: str | None = None
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            runs = store.list_runs()
            if runs:
                run_id = runs[0].id
                state = store.get_run_state(run_id)
                if (
                    state is not None
                    and "process" in state.stage_gates
                    and state.stage_gates["process"].status == StageGateStatus.WAITING
                    and state.status == RunStatus.WAITING_FOR_USER
                ):
                    break
            await asyncio.sleep(0.01)

        assert run_id is not None
        mid_state = store.get_run_state(run_id)
        assert mid_state is not None
        assert mid_state.status == RunStatus.WAITING_FOR_USER
        # Stage 1 finished successfully
        assert mid_state.nodes["s1_echo"].status == NodeStatus.SUCCESS
        # Stage 2 node has not started because input 'a' is missing
        assert mid_state.nodes["s2_concat"].status == NodeStatus.PENDING

        # Now user provides the input for stage 2 and approves the gate
        gate = mid_state.stage_gates["process"]
        assert (
            store.approve_stage_gate(
                run_id,
                "process",
                kind=gate.kind,
                occurrence_id=gate.occurrence_id,
                inputs={"s2_concat.a": "hello_"},
            )
            is True
        )

        final_state = await run_task
        assert final_state.status == RunStatus.SUCCESS
        assert final_state.nodes["s2_concat"].status == NodeStatus.SUCCESS
        return run_id

    run_id = asyncio.run(_run_and_provide_input())
    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.run_inputs.get("s2_concat.a") == "hello_"


def test_stage_inputs_via_rest_api(tmp_path: Path) -> None:
    """POST /runs/{id}/stages/{stage_id}/inputs injects inputs and unblocks stage."""
    # Write workflow file to workspace
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True, exist_ok=True)
    wf_file = wf_dir / "test_pipe.yaml"
    wf_file.write_text(
        """version: 1
name: pipe
stages:
  stage1:
    title: "Stage 1"
  stage2:
    title: "Stage 2"
nodes:
  n1:
    op: standard_io/demo:Echo
    stage: stage1
    inputs:
      text: hello_
  n2:
    op: standard_io/text:Concat
    stage: stage2
    inputs:
      b: world
""",
        encoding="utf-8",
    )

    app = create_app(tmp_path, executor_factory=lambda _: FakeExecutor())

    async def _test() -> None:
        import httpx

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Start run with empty inputs (stage 2 input deferred)
            res = await client.post(
                "/runs", json={"workflow_path": "workflows/test_pipe.yaml", "inputs": {}}
            )
            assert res.status_code == 201
            run_id = res.json()["run_id"]

            # 2. Wait until Stage 1 completes and Stage 2 is waiting for input
            deadline = time.monotonic() + 10.0
            waiting = False
            while time.monotonic() < deadline:
                st_res = await client.get(f"/runs/{run_id}")
                assert st_res.status_code == 200
                state = st_res.json()
                if (
                    state["status"] == "WAITING_FOR_USER"
                    and "stage2" in state["stage_gates"]
                    and state["stage_gates"]["stage2"]["status"] == "WAITING"
                ):
                    waiting = True
                    break
                await asyncio.sleep(0.02)

            assert waiting is True

            # 3. Submit inputs for stage 2 via POST /stages/{stage_id}/inputs
            inp_res = await client.post(
                f"/runs/{run_id}/stages/stage2/inputs",
                json={
                    "occurrence_id": state["stage_gates"]["stage2"]["occurrence_id"],
                    "inputs": {"n2.a": "hello_"},
                },
            )
            assert inp_res.status_code == 200

            # 4. Wait for run to finish with SUCCESS
            deadline = time.monotonic() + 10.0
            success = False
            while time.monotonic() < deadline:
                st_res = await client.get(f"/runs/{run_id}")
                state = st_res.json()
                if state["status"] == "SUCCESS":
                    success = True
                    break
                await asyncio.sleep(0.02)

            assert success is True

    asyncio.run(_test())


def test_reviewed_launch_and_atomic_later_form(tmp_path: Path) -> None:
    """Exercise the browser contract with real uploaded bytes and real node processes."""
    import httpx

    path = tmp_path / "review.yaml"
    path.write_text(
        """\
version: 1
stages:
  compose:
    inputs: [{ref: $join.b, label: Suffix}]
  inspect:
    inputs: [{ref: $files.recursive}, {ref: $extract.json_file}]
    outputs: [{ref: $read.text}]
nodes:
  join: {op: 'standard_io/text:Concat', stage: compose}
  read: {op: 'standard_io/demo:ReadText', stage: inspect}
  number: {op: 'standard_io/data:MathOp', stage: inspect}
  files: {op: 'standard_io/files:ListDirectory', stage: inspect}
  extract: {op: 'standard_io/data:JsonExtract', stage: inspect}
  echo: {op: 'standard_io/demo:Echo', stage: inspect, inputs: {text: $join.text}}
""",
        encoding="utf-8",
    )
    (tmp_path / "folder").mkdir()
    app = create_app(tmp_path)

    async def scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            desc = (await client.get("/workflows/review.yaml/stage-fields")).json()
            doc = (await client.get("/workflows/review.yaml")).json()
            assert (
                await client.post("/workflows/stage-fields", json={"workflow": doc["workflow"]})
            ).json() == desc
            launch = {
                "workflow_path": "review.yaml",
                "input_review_mode": "review",
                "reviewed_stage": "compose",
                "occurrence_id": "launch-form-1",
            }
            bad = await client.post(
                "/runs", json={**launch, "inputs": {"read.path": "foreign.txt"}}
            )
            assert bad.status_code == 422
            assert set(bad.json()["error"]["fields"]) == {"join.a", "read.path"}
            assert not app.state.server.store.list_runs()

            launches = await asyncio.gather(
                *(client.post("/runs", json={**launch, "inputs": {"join.a": ""}}) for _ in range(2))
            )
            assert sorted(resp.status_code for resp in launches) == [201, 201]
            assert launches[0].json() == launches[1].json()
            assert len(app.state.server.store.list_runs()) == 1
            created = next(resp for resp in launches if resp.status_code == 201)
            run_url = "/runs/" + created.json()["run_id"]
            async with asyncio.timeout(10):
                while True:
                    state = (await client.get(run_url)).json()
                    if state["status"] == "WAITING_FOR_USER":
                        break
                    await asyncio.sleep(0.02)
            assert state["nodes"]["join"]["status"] == "SUCCESS"
            assert state["nodes"]["read"]["attempt"] == 0
            assert state["run_inputs"]["join.a"] == ""
            assert state["input_sources"]["join.b"] == "default"
            assert state["stage_gates"]["compose"]["status"] == "APPROVED"
            assert state["stage_gates"]["compose"]["occurrence_id"] == "launch-form-1"
            assert [d["outcome"] for d in state["decisions"]] == ["answered", "open"]
            assert any(
                p["status"] == "never_produced" and p["node_id"] == "read"
                for p in state["recorded_ports"]
            )
            conflict = await client.post(
                "/runs", json={**launch, "inputs": {"join.a": "different"}}
            )
            assert conflict.status_code == 409
            gate = state["stage_gates"]["inspect"]
            assert gate["fields"] == desc[1]["inputs"]
            assert gate["kind"] == "input"
            occurrence = {"occurrence_id": gate["occurrence_id"]}
            endpoint = run_url + "/stages/inspect/inputs"
            uploaded = await client.post(
                "/uploads", files={"file": ("data.txt", b"hello", "text/plain")}
            )
            inputs = {
                "read.path": uploaded.json()["path"],
                "number.a": 0,
                "files.directory": "folder",
                "files.recursive": False,
                "extract.json_file": None,
            }
            invalid = await client.post(
                endpoint,
                json={**occurrence, "inputs": {**inputs, "number.a": False, "echo.text": "wired"}},
            )
            assert invalid.status_code == 422
            assert set(invalid.json()["error"]["fields"]) == {"number.a", "echo.text"}
            unchanged = (await client.get(run_url)).json()
            assert unchanged["run_inputs"] == state["run_inputs"]
            assert unchanged["stage_gates"] == state["stage_gates"]
            assert (tmp_path / inputs["read.path"]).read_bytes() == b"hello"

            replies = await asyncio.gather(
                *(client.post(endpoint, json={**occurrence, "inputs": inputs}) for _ in range(2))
            )
            assert sorted(r.status_code for r in replies) == [200, 200]
            assert replies[0].json() == replies[1].json()
            await asyncio.wait_for(asyncio.gather(*app.state.background_tasks), timeout=10)
            final = (await client.get(run_url)).json()
            assert final["status"] == "SUCCESS"
            assert all(node["attempt"] == 1 for node in final["nodes"].values())
            for key, value in inputs.items():
                assert final["run_inputs"][key] == value
                assert final["input_sources"][key] == "stage"

            first, later = final["decisions"]
            assert first["fields"] == desc[0]["inputs"]
            assert first["answer"] == {"join.a": "", "join.b": " "}
            assert later["outcome"] == "answered" and later["input_sources"]["read.path"] == "stage"
            artifact = next(
                p
                for p in final["recorded_ports"]
                if p["node_id"] == "read" and p["direction"] == "input" and p["port"] == "path"
            )
            assert artifact["status"] == "consumed"
            from plynx.cas.blob_store import make_writable

            digest = artifact["value"]["sha256"]
            blob_path = tmp_path / ".plynx" / "cache" / "blobs" / digest[:2] / digest
            make_writable(blob_path)
            blob_path.unlink()
            (tmp_path / inputs["read.path"]).unlink()
            retry = await client.post(endpoint, json={**occurrence, "inputs": inputs})
            assert retry.json() == replies[0].json() and retry.status_code == 200
            after = (await client.get(run_url)).json()
            assert after["decisions"] == final["decisions"]
            assert {**artifact, "status": "cleaned_up"} in after["recorded_ports"]

    asyncio.run(scenario())


def test_stage_form_preserves_choices_bounds_and_nullable_required(tmp_path: Path) -> None:
    import pytest
    from plynx.api_models import StageInputField
    from plynx.workflow.stage_inputs import StageInputError, resolve_stage_inputs

    number = StageInputField(
        ref="$n.count",
        node_id="n",
        name="count",
        label="Count",
        source="required",
        type="int",
        min=0,
        max=12,
        step=2,
        nullable=True,
    )
    choice = StageInputField(
        ref="$n.mode",
        node_id="n",
        name="mode",
        label="Mode",
        source="declared",
        type="str",
        options=["a", "b"],
        default="a",
        required=False,
    )
    for bad in ({"n.count": False, "n.mode": ""}, {"n.count": 13}, {"n.count": 3}, {}):
        with pytest.raises(StageInputError) as exc:
            resolve_stage_inputs([number, choice], bad, {}, tmp_path, source="stage")
        assert "n.count" in exc.value.fields

    values, sources = resolve_stage_inputs(
        [number, choice], {"n.count": None}, {}, tmp_path, source="stage"
    )
    assert values == {"n.count": None, "n.mode": "a"}
    assert sources == {"n.count": "stage", "n.mode": "default"}


def test_exposing_nullable_default_keeps_cache_key(tmp_path: Path) -> None:
    from plynx.engine import LocalExecutor
    from plynx.workflow.models import parse_workflow_yaml

    scheduler = Scheduler(RunStore(tmp_path), LocalExecutor(tmp_path))
    nodes = "nodes:\n  read: {op: 'standard_io/data:JsonExtract'}\n"
    original = parse_workflow_yaml("version: 1\n" + nodes)
    exposed = parse_workflow_yaml(
        "version: 1\nstages:\n  main: {inputs: [{ref: $read.json_file}]}\n" + nodes
    )
    assert asyncio.run(scheduler.run(original)).status == RunStatus.SUCCESS
    run = asyncio.run(scheduler.run(exposed))
    assert run.status == RunStatus.SUCCESS
    assert run.run_inputs["read.json_file"] is None
    assert run.input_sources["read.json_file"] == "default"
    assert run.nodes["read"].cache_hit


def test_preset_precedence_overrides_deferred_gates_and_file_materialization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify CLI/API/stage/preset/default precedence at launch and later gates with workspace-relative files."""
    import json

    import httpx
    from click.testing import CliRunner
    from plynx.cli import main as cli_main
    from plynx_sdk.protocol import ResultManifest, ScalarValue

    monkeypatch.chdir(tmp_path)
    (tmp_path / "plynx.yaml").write_text("workflows: workflows\n", encoding="utf-8")
    samples = tmp_path / "samples"
    samples.mkdir()
    preset_rel = "samples/source.txt"
    override_rel = "samples/override.txt"
    (tmp_path / preset_rel).write_text("from_preset", encoding="utf-8")
    (tmp_path / override_rel).write_text("from_override", encoding="utf-8")

    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir()
    wf_file = wf_dir / "precedence.yaml"
    wf_file.write_text(
        """\
version: 1
name: precedence
stages:
  s1:
    title: "1. Launch Stage"
    inputs:
      - ref: $read.path
        label: Source File
      - ref: $math.a
        label: Tempo BPM
      - ref: $join.b
        label: Delimiter
  s2:
    title: "2. Deferred Stage"
    inputs:
      - ref: $s2_join.a
        label: Prefix
      - ref: $s2_join.b
        label: Falsy Empty Suffix
nodes:
  read:
    op: standard_io/demo:ReadText
    stage: s1
    inputs:
      path: samples/source.txt
  math:
    op: standard_io/data:MathOp
    stage: s1
    inputs:
      a: 84
  join:
    op: standard_io/text:Concat
    stage: s1
  s2_join:
    op: standard_io/text:Concat
    stage: s2
    inputs:
      a: "preset:"
      b: ""
  s2_req:
    op: standard_io/text:Concat
    stage: s2
    inputs:
      b: $s2_join.text
""",
        encoding="utf-8",
    )

    store = RunStore(tmp_path)
    runner = CliRunner()

    # 1. Unattended CLI run: presets & defaults resolve without opening gates; file path stays workspace-relative.
    res1 = runner.invoke(
        cli_main,
        [
            "run",
            "--non-interactive",
            "--set",
            "join.a=go",
            "--set",
            "s2_req.a=done_",
            str(wf_file),
        ],
    )
    assert res1.exit_code == 0, res1.output
    run1_id = res1.output.strip().split("run_id: ")[-1]
    run1 = store.get_run_state(run1_id)
    assert run1 is not None and run1.status == RunStatus.SUCCESS
    assert not run1.stage_gates
    assert run1.run_inputs == {
        "join.a": "go",
        "s2_req.a": "done_",
        "read.path": preset_rel,
        "math.a": 84,
        "join.b": " ",
        "s2_join.a": "preset:",
        "s2_join.b": "",
    }
    assert not Path(run1.run_inputs["read.path"]).is_absolute()
    assert run1.input_sources == {
        "join.a": "cli",
        "s2_req.a": "cli",
        "read.path": "preset",
        "math.a": "preset",
        "join.b": "default",
        "s2_join.a": "preset",
        "s2_join.b": "preset",
    }
    manifest1 = json.loads((store.run_dir(run1_id) / "run_manifest.json").read_text("utf-8"))
    assert manifest1["run_inputs"]["read.path"] == preset_rel
    assert manifest1["input_sources"] == run1.input_sources
    assert ResultManifest.from_json(
        (store.node_dir(run1_id, "read") / "result.json").read_text("utf-8")
    ).outputs["text"] == ScalarValue(value="from_preset")
    assert ResultManifest.from_json(
        (store.node_dir(run1_id, "math") / "result.json").read_text("utf-8")
    ).outputs["result"] == ScalarValue(value=84.0)
    assert ResultManifest.from_json(
        (store.node_dir(run1_id, "s2_req") / "result.json").read_text("utf-8")
    ).outputs["text"] == ScalarValue(value="done_preset:")

    # 2. Explicit CLI overrides (including falsy 0 over 84 and overriding file preset even when preset file is removed).
    (tmp_path / preset_rel).unlink()
    res2 = runner.invoke(
        cli_main,
        [
            "run",
            "--non-interactive",
            "--input",
            f"read.path={override_rel}",
            "--set",
            "math.a=0",
            "--set",
            "join.a=go",
            "--set",
            "join.b=!",
            "--set",
            "s2_req.a=done_",
            str(wf_file),
        ],
    )
    assert res2.exit_code == 0, res2.output
    run2_id = res2.output.strip().split("run_id: ")[-1]
    run2 = store.get_run_state(run2_id)
    assert run2 is not None and run2.status == RunStatus.SUCCESS
    assert run2.run_inputs["read.path"] == override_rel
    assert run2.run_inputs["math.a"] == 0
    assert run2.input_sources["read.path"] == "cli"
    assert run2.input_sources["math.a"] == "cli"
    assert run2.input_sources["join.b"] == "cli"
    materialized_files = list((store.node_dir(run2_id, "read") / "inputs" / "path").iterdir())
    assert [p.name for p in materialized_files] == ["override.txt"]
    assert ResultManifest.from_json(
        (store.node_dir(run2_id, "read") / "result.json").read_text("utf-8")
    ).outputs["text"] == ScalarValue(value="from_override")
    assert ResultManifest.from_json(
        (store.node_dir(run2_id, "math") / "result.json").read_text("utf-8")
    ).outputs["result"] == ScalarValue(value=0.0)

    # Restore preset file for Stage 2 deferred gate tests via CLI resume and REST review mode.
    (tmp_path / preset_rel).write_text("from_preset", encoding="utf-8")

    # 3. Deferred Stage 2 input gate in missing mode + `plynx resume --set`
    res3_pause = runner.invoke(
        cli_main,
        ["run", "--non-interactive", "--set", "join.a=go", str(wf_file)],
    )
    assert res3_pause.exit_code == 2, res3_pause.output
    run3_id = res3_pause.output.strip().split("run_id: ")[-1]
    paused3 = store.get_run_state(run3_id)
    assert paused3 is not None and paused3.status == RunStatus.WAITING_FOR_USER
    assert paused3.nodes["read"].status == NodeStatus.SUCCESS
    assert paused3.stage_gates["s2"].status == StageGateStatus.WAITING

    res3_resume = runner.invoke(
        cli_main,
        ["resume", run3_id, "--non-interactive", "--set", "s2_req.a=resumed_"],
    )
    assert res3_resume.exit_code == 0, res3_resume.output
    done3 = store.get_run_state(run3_id)
    assert done3 is not None and done3.status == RunStatus.SUCCESS
    assert done3.input_sources["read.path"] == "preset"
    assert done3.input_sources["s2_join.a"] == "preset"
    assert done3.input_sources["s2_join.b"] == "preset"
    assert done3.input_sources["s2_req.a"] == "cli"

    # 4. REST API `review` launch + deferred Stage 2 gate with untouched presets and falsy stage override
    app = create_app(tmp_path)

    async def api_scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            launch = await client.post(
                "/api/v1/runs",
                json={
                    "workflow_path": "workflows/precedence.yaml",
                    "input_review_mode": "review",
                    "reviewed_stage": "s1",
                    "occurrence_id": "review-launch-1",
                    "inputs": {"join.a": "api_go"},
                },
            )
            assert launch.status_code == 201, launch.text
            api_run_id = launch.json()["run_id"]
            async with asyncio.timeout(10):
                while True:
                    st = (await client.get(f"/api/v1/runs/{api_run_id}")).json()
                    if st["status"] == "WAITING_FOR_USER":
                        break
                    await asyncio.sleep(0.02)
            assert st["run_inputs"]["read.path"] == preset_rel
            assert st["run_inputs"]["math.a"] == 84
            assert st["input_sources"] == {
                "join.a": "stage",
                "read.path": "preset",
                "math.a": "preset",
                "join.b": "default",
            }
            gate_s2 = st["stage_gates"]["s2"]
            by_ref = {f["ref"]: f for f in gate_s2["fields"]}
            assert by_ref["$s2_join.a"]["has_preset"] is True
            assert by_ref["$s2_join.a"]["preset"] == "preset:"
            assert by_ref["$s2_join.b"]["has_preset"] is True
            assert by_ref["$s2_join.b"]["preset"] == ""
            assert by_ref["$s2_req.a"]["has_preset"] is False

            submit_s2 = await client.post(
                f"/api/v1/runs/{api_run_id}/stages/s2/inputs",
                json={
                    "occurrence_id": gate_s2["occurrence_id"],
                    "inputs": {"s2_join.a": "", "s2_req.a": "api_done"},
                },
            )
            assert submit_s2.status_code == 200, submit_s2.text
            await asyncio.wait_for(asyncio.gather(*app.state.background_tasks), timeout=10)
            final = (await client.get(f"/api/v1/runs/{api_run_id}")).json()
            assert final["status"] == "SUCCESS"
            assert final["run_inputs"]["s2_join.a"] == ""
            assert final["run_inputs"]["s2_join.b"] == ""
            assert final["input_sources"]["s2_join.a"] == "stage"
            assert final["input_sources"]["s2_join.b"] == "preset"
            assert final["input_sources"]["s2_req.a"] == "stage"
            d1, d2 = final["decisions"]
            assert d1["input_sources"] == {
                "join.a": "stage",
                "read.path": "preset",
                "math.a": "preset",
                "join.b": "default",
            }
            assert d2["input_sources"] == {
                "s2_join.a": "stage",
                "s2_join.b": "preset",
                "s2_req.a": "stage",
            }

    asyncio.run(api_scenario())


def test_reset_with_new_required_and_defaulted_ports(tmp_path: Path) -> None:
    from plynx.api_models import InputPortSpec
    from plynx.engine.reset import apply_reset, plan_reset
    from plynx_sdk.protocol import ScalarValue

    from tests.fakes.fake_registry import FakeRegistry

    store = RunStore(tmp_path)
    registry = FakeRegistry()
    op = registry.get("standard_io/demo:Echo")
    assert op
    op.inputs.append(InputPortSpec(name="speed", type="float", required=False, default=1.0))
    executor = FakeExecutor()
    scheduler = Scheduler(store, executor, registry)
    workflow = Workflow.model_validate(
        {
            "stages": {"main": {"inputs": [{"ref": "$render.speed"}]}},
            "nodes": {"render": {"op": op.id, "inputs": {"text": "hello"}}},
        }
    )
    opts = SchedulerOptions(non_interactive=True)
    first = asyncio.run(scheduler.run(workflow, options=opts))
    assert first.status == RunStatus.SUCCESS
    assert executor.executions[0].inputs.inputs["speed"] == ScalarValue(value=1.0)

    op.inputs.extend(
        [
            InputPortSpec(name="quality", type="int"),
            InputPortSpec(name="mute", type="bool", required=False, default=False),
        ]
    )
    edits = {"render.speed": 0.8}
    plan = plan_reset(store, registry, first.id, ["render"], overrides=edits)
    assert plan.prefill == {"render.text": "hello", "render.speed": 1.0, "render.mute": False}
    assert plan.editable_inputs["render.quality"].required
    apply_reset(store, registry, first.id, plan.roots, plan.plan_id, overrides=edits)
    saved = store.get_run_state(first.id)
    assert saved and saved.status == RunStatus.PENDING and saved.run_inputs == edits
    waiting = asyncio.run(scheduler.resume(first.id, options=opts))
    assert waiting.status == RunStatus.WAITING_FOR_USER and len(executor.executions) == 1
    gate = waiting.stage_gates["main"]
    assert [f.name for f in gate.fields] == ["speed", "quality"]
    done = asyncio.run(
        scheduler.resume(
            first.id,
            gates=[gate],
            options=SchedulerOptions(non_interactive=True, run_inputs={"render.quality": 0}),
        )
    )
    assert done.status == RunStatus.SUCCESS
    assert executor.executions[-1].inputs.inputs["speed"] == ScalarValue(value=0.8)
    assert executor.executions[-1].inputs.inputs["mute"] == ScalarValue(value=False)
    assert done.input_sources["render.speed"] == "api"
    again = plan_reset(store, registry, first.id, ["render"])
    assert again.prefill["render.speed"] == 0.8
    assert again.prefill["render.quality"] == 0
