"""Reset confirmation across CLI and HTTP boundaries."""

import json
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from plynx.api_models import NodeStatus, RunStatus
from plynx.cli import main
from plynx.server import create_app
from plynx.store import RunOwnershipError, RunStore

FLOW = b"""
nodes:
  pick: {op: 'standard_io/interactive:AskChoice'}
  deliver: {op: 'standard_io/http:HttpPostJson', inputs: {url: $pick.choice, payload: {}}}
"""


@pytest.fixture
def waiting(tmp_path: Path) -> tuple[RunStore, str]:
    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="flow.yaml", workflow_bytes=FLOW, node_ids=["pick", "deliver"]
    )
    store.create_checkpoint(rid, "pick", "cp_0", "Destination?")
    store.update_node_status(rid, "pick", NodeStatus.WAITING_FOR_USER, attempt=1)
    store.update_run_status(rid, RunStatus.WAITING_FOR_USER)
    (store.node_dir(rid, "pick") / "workdir" / "prior.txt").write_text("prior attempt")
    return store, rid


def files(store: RunStore, rid: str) -> dict[Path, bytes]:
    return {p: p.read_bytes() for p in store.run_dir(rid).rglob("*") if p.is_file()}


def test_cli_preview_decline_apply_and_explicit_resume(
    tmp_path: Path, waiting: tuple[RunStore, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, rid = waiting
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CI", raising=False)
    runner = CliRunner()
    cmd = ["reset", rid[:12], "pick"]
    before = store.get_run_state(rid)
    original = files(store, rid)
    for args, answer in [([*cmd, "--preview"], ""), (cmd, "n\n"), (cmd, "y\nn\n")]:
        result = runner.invoke(main, args, input=answer)
        assert result.exit_code == 0, result.output
        assert "Selected roots: pick" in result.output
        assert "Affected consumers: deliver" in result.output
        assert "deliver (standard_io/http:HttpPostJson)" in result.output
        assert store.get_run_state(rid) == before
        assert files(store, rid) == original
    applied = runner.invoke(main, cmd, input="y\ny\n")
    assert applied.exit_code == 0, applied.output
    state = store.get_run_state(rid)
    assert state and state.status == RunStatus.PENDING
    assert state.decisions[-1].occurrence_id in applied.output
    assert not state.checkpoints
    resumed = runner.invoke(main, ["resume", rid, "--non-interactive"])
    assert resumed.exit_code == 2, resumed.output
    state = store.get_run_state(rid)
    assert state and state.status == RunStatus.WAITING_FOR_USER
    assert before and state.checkpoints[0].occurrence_id != before.checkpoints[0].occurrence_id


def test_api_checks_exact_writes_and_preview_before_commit(
    tmp_path: Path, waiting: tuple[RunStore, str]
) -> None:
    store, rid = waiting
    base = f"/api/v1/runs/{rid}/reset"
    with TestClient(create_app(tmp_path)) as client:

        def preview() -> dict[str, str | list[str]]:
            response = client.post(f"{base}/preview", json={"roots": ["pick"]})
            assert response.status_code == 200
            return {"roots": ["pick"], "plan_id": response.json()["plan_id"]}

        body = preview()
        store.update_node_status(rid, "pick", NodeStatus.WAITING_FOR_USER, attempt=2)
        writes = [{"node_id": "deliver", "op": "standard_io/http:HttpPostJson"}]
        assert (
            client.post(f"{base}/apply", json={**body, "acknowledged_writes": writes}).status_code
            == 409
        )
        body = preview()
        original = files(store, rid)
        before = store.get_run_state(rid)
        invalid_acks: list[dict[str, object]] = [
            {},
            {"acknowledged_writes": []},
            {"acknowledged_writes": [{**writes[0], "op": "other"}]},
        ]
        for ack in invalid_acks:
            rejected = client.post(f"{base}/apply", json={**body, **ack})
            assert rejected.status_code == 422
            assert rejected.json()["error"]["code"] == "invalid_write_acknowledgement"
        assert store.get_run_state(rid) == before
        assert files(store, rid) == original
        confirmed = {**body, "acknowledged_writes": writes}
        applied = client.post(f"{base}/apply", json=confirmed)
        assert applied.status_code == 200
        data = applied.json()
        assert data["run"]["status"] == "PENDING"
        assert data["run"]["decisions"][-1] == data["receipt"]
        assert data["receipt"]["reset"]["external_writes"] == writes
        assert client.post(f"{base}/apply", json=body).status_code == 422
        assert client.post(f"{base}/apply", json=confirmed).json() == data


def test_stream_retries_unread_notifications_during_reset(
    tmp_path: Path, waiting: tuple[RunStore, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, rid = waiting
    store.update_run_status(rid, RunStatus.SUCCESS)
    store.event_log(rid).append("run_status", {"run_id": rid, "status": "SUCCESS"})
    app = create_app(tmp_path)
    busy = True

    def status(run_id: str) -> RunStatus | None:
        nonlocal busy
        if busy:
            busy = False
            raise RunOwnershipError("reset in progress")
        return store.get_run_status(run_id)

    monkeypatch.setattr(app.state.store, "get_run_status", status)
    with TestClient(app) as client:
        stream = client.get(f"/runs/{rid}/stream")
    assert stream.status_code == 200
    assert stream.text.count("event: run_status") == 1


def test_cli_non_interactive_reset_and_parent_lineage_output(
    tmp_path: Path, waiting: tuple[RunStore, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, rid = waiting
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    before = store.get_run_state(rid)
    original = files(store, rid)

    blocked = runner.invoke(main, ["reset", rid, "pick", "--non-interactive"])
    assert blocked.exit_code != 0
    assert "--plan-id" in blocked.output

    preview = runner.invoke(main, ["reset", rid[:12], "pick", "--preview", "--json"])
    assert preview.exit_code == 0, preview.output
    plan = json.loads(preview.output)
    assert plan["roots"] == ["pick"]
    assert plan["external_writes"] == [
        {"node_id": "deliver", "op": "standard_io/http:HttpPostJson"}
    ]

    missing_ack = runner.invoke(main, ["reset", rid, "pick", "--plan-id", plan["plan_id"]])
    assert missing_ack.exit_code != 0
    assert "external writes" in missing_ack.output

    wrong_ack = runner.invoke(
        main,
        ["reset", rid, "pick", "--plan-id", plan["plan_id"], "--acknowledge-write", "other"],
    )
    assert wrong_ack.exit_code != 0
    assert store.get_run_state(rid) == before
    assert files(store, rid) == original

    store.update_node_status(rid, "pick", NodeStatus.WAITING_FOR_USER, attempt=2)
    stale = runner.invoke(
        main,
        ["reset", rid, "pick", "--plan-id", plan["plan_id"], "--acknowledge-write", "deliver"],
    )
    assert stale.exit_code != 0
    assert "Reset plan changed" in stale.output

    fresh_plan = json.loads(
        runner.invoke(main, ["reset", rid, "pick", "--preview", "--json"]).output
    )
    applied = runner.invoke(
        main,
        [
            "reset",
            rid,
            "pick",
            "--plan-id",
            fresh_plan["plan_id"],
            "--acknowledge-write",
            "deliver",
            "--json",
        ],
    )
    assert applied.exit_code == 0, applied.output
    payload = json.loads(applied.output)
    assert payload["run"]["status"] == "PENDING"
    assert payload["receipt"]["occurrence_id"] == fresh_plan["plan_id"]

    # Retrying the same non-interactive confirmation returns the committed receipt idempotently.
    retried = runner.invoke(
        main,
        [
            "reset",
            rid,
            "pick",
            "--plan-id",
            fresh_plan["plan_id"],
            "--acknowledge-write",
            "deliver",
            "--json",
        ],
    )
    assert retried.exit_code == 0, retried.output
    assert json.loads(retried.output)["receipt"] == payload["receipt"]

    dup = runner.invoke(main, ["duplicate", rid])
    assert dup.exit_code == 0, dup.output
    child_id = dup.output.strip()
    inspect = runner.invoke(main, ["runs", child_id])
    assert inspect.exit_code == 0, inspect.output
    assert f"Parent:   {rid}" in inspect.output


def test_api_preview_busy_event_seq_overlapping_retry_and_node_manifest_guard(
    tmp_path: Path, waiting: tuple[RunStore, str]
) -> None:
    store, rid = waiting
    store.event_log(rid).append("run_status", {"run_id": rid, "status": "WAITING_FOR_USER"})
    with TestClient(create_app(tmp_path)) as client:
        # GET /runs/{id} reports the latest event sequence for SSE cursoring.
        run_resp = client.get(f"/api/v1/runs/{rid}")
        assert run_resp.status_code == 200
        assert run_resp.json()["event_seq"] == 1

        # Preview rejects a RUNNING run with HTTP 409.
        store.update_run_status(rid, RunStatus.RUNNING)
        busy_preview = client.post(f"/api/v1/runs/{rid}/reset/preview", json={"roots": ["pick"]})
        assert busy_preview.status_code == 409
        store.update_run_status(rid, RunStatus.WAITING_FOR_USER)

        # Overlapping roots canonicalize and retrying with the original overlapping list succeeds.
        preview = client.post(
            f"/api/v1/runs/{rid}/reset/preview", json={"roots": ["pick", "deliver"]}
        )
        assert preview.status_code == 200
        plan = preview.json()
        assert plan["roots"] == ["pick"]
        assert plan["downstream_nodes"] == ["deliver"]
        writes = [{"node_id": "deliver", "op": "standard_io/http:HttpPostJson"}]
        apply_body = {
            "roots": ["pick", "deliver"],
            "plan_id": plan["plan_id"],
            "acknowledged_writes": writes,
        }
        first = client.post(f"/api/v1/runs/{rid}/reset/apply", json=apply_body)
        assert first.status_code == 200
        retry = client.post(f"/api/v1/runs/{rid}/reset/apply", json=apply_body)
        assert retry.status_code == 200
        assert retry.json()["receipt"] == first.json()["receipt"]

        # Output and agent-turn endpoints return 409 run_busy while a live reset holds the journal.
        token = store.claim_run(rid, "reset")
        journal = store.run_dir(rid) / ".node-reset.json"
        journal.write_text("{}", encoding="utf-8")
        try:
            out_resp = client.get(f"/api/v1/runs/{rid}/nodes/pick/outputs/choice")
            turns_resp = client.get(f"/api/v1/runs/{rid}/nodes/pick/agent-turns")
            assert out_resp.status_code == 409
            assert out_resp.json()["error"]["code"] == "run_busy"
            assert turns_resp.status_code == 409
            assert turns_resp.json()["error"]["code"] == "run_busy"
        finally:
            journal.unlink()
            store.release_ownership(rid, token)


def test_pending_edit_only_preview_cli_api_and_write_ack(
    tmp_path: Path, waiting: tuple[RunStore, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    store, rid = waiting
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    cmd = ["reset", rid, "--json"]
    assert runner.invoke(main, [*cmd, "--preview"]).exit_code != 0
    cmd += ["--set", "deliver.timeout_seconds=5", "--set", "deliver.headers=null"]
    preview = runner.invoke(main, [*cmd, "--preview"])
    assert preview.exit_code == 0, preview.output
    plan = json.loads(preview.output)
    assert plan["roots"] == [] and plan["pending_edits"] == ["deliver"]
    edits = {"deliver.timeout_seconds": 5, "deliver.headers": None}
    assert plan["overrides"] == edits
    before = store.get_run_state(rid)
    base = f"/api/v1/runs/{rid}/reset"
    with TestClient(create_app(tmp_path)) as client:
        for bad in (
            {},
            {"deliver.url": "wired"},
            {"deliver.timeout_seconds": 0},
            {"pick.question": "waiting"},
            {"deliver.method": "invalid"},
        ):
            invalid = {"overrides": bad}
            assert client.post(f"{base}/preview", json=invalid).status_code == 422
            assert (
                client.post(
                    f"{base}/apply", json={**invalid, "plan_id": plan["plan_id"]}
                ).status_code
                == 422
            )
        token = store.claim_run(rid, "resume")
        try:
            assert client.post(f"{base}/preview", json={"overrides": edits}).status_code == 409
        finally:
            store.release_ownership(rid, token)
        assert client.post(f"{base}/preview", json={"overrides": edits}).json() == plan
        body = {"overrides": edits, "plan_id": plan["plan_id"]}
        assert client.post(f"{base}/apply", json=body).status_code == 422
        body["acknowledged_writes"] = plan["external_writes"]
        stale = {**body, "overrides": {"deliver.timeout_seconds": 6}}
        assert client.post(f"{base}/apply", json=stale).status_code == 409
        assert store.get_run_state(rid) == before
        applied = client.post(f"{base}/apply", json=body)
        assert applied.status_code == 200, applied.text
        assert client.post(f"{base}/apply", json=stale).status_code == 409
        assert client.post(f"{base}/apply", json={**body, "roots": ["deliver"]}).status_code == 409
        assert client.post(f"{base}/apply", json=body).json() == applied.json()
    state = store.get_run_state(rid)
    assert state and before and state.checkpoints == before.checkpoints
    assert state.run_inputs == edits and state.input_sources == dict.fromkeys(edits, "api")
    assert state.status == RunStatus.PENDING and store.reset_execution_state(rid) == (set(), {})


def test_cli_pending_file_edit_uses_accepted_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="flow.yaml",
        workflow_bytes=b"nodes: {read: {op: 'standard_io/demo:ReadText'}}",
        node_ids=["read"],
        status=RunStatus.PENDING,
    )
    draft = store.run_dir(rid) / "workflow.snapshot.yaml"
    draft.write_bytes(FLOW)
    runner = CliRunner()
    cmd = ["reset", rid, "--input", "read.path=example.txt", "--json"]
    assert runner.invoke(main, [*cmd, "--preview"]).exit_code != 0
    (tmp_path / "example.txt").write_text("local")
    preview = runner.invoke(main, [*cmd, "--preview"])
    assert preview.exit_code == 0, preview.output
    confirmed = [*cmd, "--plan-id", json.loads(preview.output)["plan_id"]]
    saved = runner.invoke(main, confirmed)
    assert saved.exit_code == 0, saved.output
    assert json.loads(saved.output)["run"]["input_sources"] == {"read.path": "cli"}
    assert json.loads(runner.invoke(main, confirmed).output) == json.loads(saved.output)
    assert draft.read_bytes() == FLOW


def test_reset_can_reopen_a_missing_saved_file(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    rid = store.create_run(
        workflow_path="flow.yaml",
        workflow_bytes=b"nodes: {read: {op: 'standard_io/demo:ReadText'}}",
        node_ids=["read"],
        status=RunStatus.SUCCESS,
        run_inputs={"read.path": "gone.txt"},
    )
    store.update_node_status(rid, "read", NodeStatus.SUCCESS, attempt=1)
    base = f"/api/v1/runs/{rid}/reset"
    with TestClient(create_app(tmp_path)) as client:
        body = {"roots": ["read"]}
        preview = client.post(f"{base}/preview", json=body)
        assert preview.status_code == 200, preview.text
        plan = preview.json()
        assert plan["prefill"]["read.path"] == "gone.txt"
        invalid = {**body, "overrides": {"read.path": "gone.txt"}}
        assert client.post(f"{base}/preview", json=invalid).status_code == 422
        saved = client.post(f"{base}/apply", json={**body, "plan_id": plan["plan_id"]})
        assert saved.status_code == 200, saved.text
        assert saved.json()["run"]["run_inputs"] == {"read.path": "gone.txt"}
        assert saved.json()["receipt"]["reset"]["cleared_inputs"] == {}
        assert store.reset_execution_state(rid) == ({"read"}, {"main": {"$read.path"}})


def test_api_resets_upstream_of_an_empty_preset_on_a_stage_field(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    flow = b"""
stages:
  first: {}
  last: {inputs: [{ref: $read.path}]}
nodes:
  join: {op: 'standard_io/text:Concat', stage: first, inputs: {a: x, b: y}}
  read: {op: 'standard_io/demo:ReadText', stage: last, inputs: {path: ""}}
"""
    rid = store.create_run(
        workflow_path="flow.yaml",
        workflow_bytes=flow,
        node_ids=["join", "read"],
        status=RunStatus.FAILED,
        input_review_mode="review",
    )
    base = f"/api/v1/runs/{rid}/reset"
    with TestClient(create_app(tmp_path)) as client:
        preview = client.post(f"{base}/preview", json={"roots": ["join"]})
        assert preview.status_code == 200, preview.text
        assert preview.json()["stage_input_fields"] == {}
        body = {"roots": ["join"], "plan_id": preview.json()["plan_id"]}
        applied = client.post(f"{base}/apply", json=body)
        assert applied.status_code == 200, applied.text
