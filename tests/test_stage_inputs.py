"""Tests for deferred stage inputs at stage completion."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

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
