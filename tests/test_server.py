"""Tests for the FastAPI server skeleton (Task 0.9)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from click.testing import CliRunner
from plynx.api_models import (
    CleanResponse,
    EventType,
    NodeLogEvent,
    NodePosition,
    NodeStatus,
    OpEntry,
    RunEvent,
    RunListResponse,
    RunState,
    RunStatus,
    RunStatusData,
    UploadResponse,
    ValidateWorkflowResponse,
    Viewport,
    WorkflowDocument,
    WorkflowInputSpec,
    WorkflowLayout,
    WorkflowListItem,
)
from plynx.cas import BlobStore
from plynx.cli import main
from plynx.server import (
    NonLoopbackHostError,
    create_app,
    is_loopback_host,
    validate_host,
)
from plynx.store import RunStore
from plynx.store.event_log import EventLog
from plynx.store.run_store import generate_run_id
from plynx_sdk.protocol import ResultFileValue, ResultManifest
from pydantic import BaseModel, TypeAdapter

from tests.test_validator import EXAMPLE_WORKFLOW

_EVENT_ADAPTER: TypeAdapter[RunEvent] = TypeAdapter(RunEvent)


@dataclass(frozen=True)
class SseFrame:
    """Parsed Server-Sent Event frame."""

    event_id: int | None
    event_type: str
    data: RunEvent


def _parse_sse_stream(raw_body: str) -> list[SseFrame]:
    frames: list[SseFrame] = []
    for block in raw_body.split("\n\n"):
        lines = [line for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        event_id: int | None = None
        event_type = "message"
        data_lines: list[str] = []
        for line in lines:
            if line.startswith("id:"):
                event_id = int(line.partition(":")[2].strip())
            elif line.startswith("event:"):
                event_type = line.partition(":")[2].strip()
            elif line.startswith("data:"):
                data_lines.append(line.partition(":")[2].strip())
        if data_lines:
            raw_json = "\n".join(data_lines)
            parsed_event: RunEvent = _EVENT_ADAPTER.validate_python(json.loads(raw_json))
            frames.append(SseFrame(event_id=event_id, event_type=event_type, data=parsed_event))
    return frames


def test_health_and_not_found(tmp_path: Path) -> None:
    """GET /health returns 200 ok; GET /runs/{unknown} returns 404 ApiErrorResponse."""
    app = create_app(tmp_path)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json() == {"status": "ok", "version": "2.5.0"}

            v1_health = await client.get("/api/v1/health")
            assert v1_health.status_code == 200
            assert v1_health.json() == {"status": "ok", "version": "2.5.0"}

            missing = await client.get("/runs/nonexistent")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "run_not_found"

    asyncio.run(_check())


def test_cli_run_in_other_process_stream_and_last_event_id(tmp_path: Path) -> None:
    """CLI run in another process streams ordered events and supports Last-Event-ID."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_path = wf_dir / "foo_or_woo.yaml"
    shutil.copy(EXAMPLE_WORKFLOW, wf_path)

    store = RunStore(tmp_path)
    app = create_app(tmp_path)

    proc = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "from plynx.cli import main; main()",
            "run",
            "--answer",
            "pick.cp_0=foo",
            str(wf_path),
        ],
        cwd=tmp_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 10.0
        run_id: str | None = None
        while time.monotonic() < deadline:
            runs = store.list_runs()
            if runs:
                run_id = runs[0].id
                break
            time.sleep(0.01)
        assert run_id is not None, "CLI subprocess did not create a run in time"

        async def _stream_and_reconnect(target_run_id: str) -> None:
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.get(f"/runs/{target_run_id}/stream")
                assert resp.status_code == 200
                assert "text/event-stream" in resp.headers.get("content-type", "")
                all_frames = _parse_sse_stream(resp.text)

                proc.wait(timeout=10)
                assert proc.returncode == 0

                recorded_events = store.event_log(target_run_id).read_after(0)
                assert len(all_frames) == len(recorded_events)
                assert [f.event_id for f in all_frames] == [e.seq for e in recorded_events]
                assert [f.event_type for f in all_frames] == [e.type for e in recorded_events]
                assert [f.data for f in all_frames] == recorded_events

                cutoff_seq = 3
                reconnect_resp = await client.get(
                    f"/runs/{target_run_id}/stream",
                    headers={"Last-Event-ID": str(cutoff_seq)},
                )
                assert reconnect_resp.status_code == 200
                later_frames = _parse_sse_stream(reconnect_resp.text)
                expected_later = [e for e in recorded_events if (e.seq or 0) > cutoff_seq]
                assert len(later_frames) == len(expected_later)
                assert [f.data for f in later_frames] == expected_later

                state_resp = await client.get(f"/runs/{target_run_id}")
                assert state_resp.status_code == 200
                state = RunState.model_validate(state_resp.json())
                assert state.status == RunStatus.SUCCESS

        asyncio.run(_stream_and_reconnect(run_id))
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_post_runs_and_stream(tmp_path: Path) -> None:
    """POST /runs starts a run whose events stream via GET /runs/{id}/stream."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    shutil.copy(EXAMPLE_WORKFLOW, wf_dir / "foo_or_woo.yaml")

    app = create_app(tmp_path)

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={"workflow_path": "workflows/foo_or_woo.yaml", "inputs": {}},
            )
            assert create_resp.status_code == 201, create_resp.text
            run_id = create_resp.json()["run_id"]

            store = RunStore(tmp_path)

            async def _answer_when_open() -> None:
                deadline = time.monotonic() + 10.0
                while time.monotonic() < deadline:
                    cp = await asyncio.to_thread(store.get_checkpoint, run_id, "pick", "cp_0")
                    if cp is not None:
                        await asyncio.to_thread(
                            store.answer_checkpoint,
                            run_id,
                            "pick",
                            "cp_0",
                            "foo",
                        )
                        return
                    await asyncio.sleep(0.02)

            answer_task = asyncio.create_task(_answer_when_open())
            try:
                stream_resp = await client.get(f"/runs/{run_id}/stream")
            finally:
                await answer_task
            assert stream_resp.status_code == 200
            frames = _parse_sse_stream(stream_resp.text)
            assert frames
            event_frames = [f for f in frames if f.event_type != "node_log"]
            assert event_frames
            assert event_frames[0].event_id == 1
            assert [f.event_id for f in event_frames] == list(range(1, len(event_frames) + 1))

            state_resp = await client.get(f"/runs/{run_id}")
            assert state_resp.status_code == 200
            state = RunState.model_validate(state_resp.json())
            assert state.status == RunStatus.SUCCESS

    asyncio.run(_run())


def test_post_runs_with_in_memory_workflow(tmp_path: Path) -> None:
    """POST /runs with in-memory workflow executes draft without touching disk file."""
    app = create_app(tmp_path)
    in_memory_wf = {
        "version": 1,
        "name": "In Memory Draft",
        "stages": {"main": {"title": "Main"}},
        "nodes": {
            "echo_node": {
                "op": "standard_io/demo:Echo",
                "inputs": {"text": "hello from memory"},
            }
        },
    }

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            create_resp = await client.post(
                "/runs",
                json={
                    "workflow_path": "workflows/non_existent.yaml",
                    "workflow": in_memory_wf,
                    "inputs": {},
                },
            )
            assert create_resp.status_code == 201, create_resp.text
            run_id = create_resp.json()["run_id"]

            state_resp = await client.get(f"/runs/{run_id}")
            assert state_resp.status_code == 200
            state = RunState.model_validate(state_resp.json())
            assert state.workflow_snapshot is not None
            assert state.workflow_snapshot.name == "In Memory Draft"
            # Ensure the file was not written to disk
            assert not (tmp_path / "workflows/non_existent.yaml").exists()

    asyncio.run(_run())


def test_server_returns_built_index_html_at_root(tmp_path: Path) -> None:
    """GET / returns the built UI index.html from packages/plynx/src/plynx/static/."""
    from plynx.server.app import DEFAULT_STATIC_DIR

    static_dir = DEFAULT_STATIC_DIR
    if not (static_dir / "index.html").is_file():
        static_dir = tmp_path / "static"
        static_dir.mkdir(parents=True)
        (static_dir / "index.html").write_text(
            "<!doctype html><html><head><title>PLynx v2</title></head>"
            '<body><div id="root"></div></body></html>\n',
            encoding="utf-8",
        )

    app = create_app(tmp_path, static_dir=static_dir)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/")
            assert resp.status_code == 200
            assert "text/html" in resp.headers.get("content-type", "")
            assert '<div id="root"></div>' in resp.text
            assert "PLynx" in resp.text

    asyncio.run(_check())


def test_read_ops_endpoint(tmp_path: Path) -> None:
    """GET /ops and GET /api/v1/ops return validated OpEntry list."""
    app = create_app(tmp_path)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/ops")
            assert resp.status_code == 200
            ops_data = resp.json()
            assert isinstance(ops_data, list)
            assert len(ops_data) > 0
            validated = [OpEntry.model_validate(item) for item in ops_data]
            assert any(op.id == "standard_io/interactive:AskChoice" for op in validated)

            v1_resp = await client.get("/api/v1/ops")
            assert v1_resp.status_code == 200
            assert v1_resp.json() == ops_data

    asyncio.run(_check())


def test_read_workflows_and_workflow_by_path(tmp_path: Path) -> None:
    """GET /workflows and GET /workflows/{path} return validated models."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_file = wf_dir / "foo_or_woo.yaml"
    shutil.copy(EXAMPLE_WORKFLOW, wf_file)

    # Layout sidecar
    sidecar = wf_dir / ".foo_or_woo.layout.json"
    sidecar.write_text(
        json.dumps(
            {
                "schema": 1,
                "nodes": {"pick": {"x": 10.0, "y": 20.0}},
                "viewport": {"x": 0.0, "y": 0.0, "zoom": 1.5},
            }
        ),
        encoding="utf-8",
    )

    app = create_app(tmp_path)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # List workflows
            list_resp = await client.get("/workflows")
            assert list_resp.status_code == 200
            items = [WorkflowListItem.model_validate(it) for it in list_resp.json()]
            assert len(items) == 1
            assert items[0].path == "workflows/foo_or_woo.yaml"
            assert items[0].name == "foo_or_woo"
            assert items[0].stage_count >= 1

            # Get workflow document
            doc_resp = await client.get("/workflows/workflows/foo_or_woo.yaml")
            assert doc_resp.status_code == 200
            doc = WorkflowDocument.model_validate(doc_resp.json())
            assert "pick" in doc.workflow.nodes
            assert doc.layout is not None
            assert doc.layout.nodes["pick"].x == 10.0
            assert doc.layout.viewport is not None
            assert doc.layout.viewport.zoom == 1.5

            # API v1 prefix
            v1_resp = await client.get("/api/v1/workflows/workflows/foo_or_woo.yaml")
            assert v1_resp.status_code == 200
            assert v1_resp.json() == doc_resp.json()

            # 404 for missing workflow
            missing_resp = await client.get("/workflows/workflows/nonexistent.yaml")
            assert missing_resp.status_code == 404
            assert missing_resp.json()["error"]["code"] == "workflow_not_found"

            # 400 for invalid workflow YAML
            bad_wf = wf_dir / "broken.yaml"
            bad_wf.write_text("not a yaml mapping: [1, 2, 3]\n", encoding="utf-8")
            bad_resp = await client.get("/workflows/workflows/broken.yaml")
            assert bad_resp.status_code == 400
            assert bad_resp.json()["error"]["code"] == "invalid_workflow"

            # 400 for path traversal outside workspace (via symlink)
            outside_target = tmp_path.parent / "outside.yaml"
            outside_target.write_text("version: 1\nnodes: {}\n", encoding="utf-8")
            outside_symlink = wf_dir / "outside_link.yaml"
            outside_symlink.symlink_to(outside_target)
            outside_resp = await client.get("/workflows/workflows/outside_link.yaml")
            assert outside_resp.status_code == 400
            assert outside_resp.json()["error"]["code"] == "invalid_workflow_path"

    asyncio.run(_check())


def test_workflow_inputs_unwired_with_stage_ids(tmp_path: Path) -> None:
    """GET /workflows/{path}/inputs lists unwired input ports with stage IDs."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_file = wf_dir / "unwired.yaml"
    # Echo node has 'text' required with no default, not wired here
    wf_file.write_text(
        """version: 1
name: test_unwired
stages:
  print_stage:
    title: "Print Stage"
nodes:
  echo_node:
    op: standard_io/demo:Echo
    stage: print_stage
    inputs: {}
""",
        encoding="utf-8",
    )

    app = create_app(tmp_path)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.get("/workflows/workflows/unwired.yaml/inputs")
            assert resp.status_code == 200
            inputs = [WorkflowInputSpec.model_validate(it) for it in resp.json()]
            assert len(inputs) == 1
            assert inputs[0].node_id == "echo_node"
            assert inputs[0].name == "text"
            assert inputs[0].type == "str"
            assert inputs[0].required is True
            assert inputs[0].stage_id == "print_stage"

            # /api/v1 prefix
            v1_resp = await client.get("/api/v1/workflows/workflows/unwired.yaml/inputs")
            assert v1_resp.status_code == 200
            assert v1_resp.json() == resp.json()

    asyncio.run(_check())


def test_read_runs_pagination_and_get_run_prefix(tmp_path: Path) -> None:
    """GET /runs supports limit/cursor; GET /runs/{id} supports prefix and error codes."""
    store = RunStore(tmp_path)
    # Create 3 runs in store sharing same timestamp prefix
    t0 = 1700000000.0
    id1 = store.create_run(
        workflow_path="workflows/w1.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
        run_id="20261121_120000_aaaaaa",
        created_at=t0,
    )
    id2 = store.create_run(
        workflow_path="workflows/w2.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
        run_id="20261121_120000_bbbbbb",
        created_at=t0 + 1.0,
    )
    id3 = store.create_run(
        workflow_path="workflows/w3.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
        run_id="20261121_120000_cccccc",
        created_at=t0 + 2.0,
    )

    app = create_app(tmp_path)

    async def _check() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Page 1: limit 2
            page1_resp = await client.get("/runs?limit=2")
            assert page1_resp.status_code == 200
            page1 = RunListResponse.model_validate(page1_resp.json())
            assert len(page1.runs) == 2
            assert page1.runs[0].id == id3
            assert page1.runs[1].id == id2
            assert page1.next_cursor == id2

            # Page 2: with cursor
            page2_resp = await client.get(f"/runs?limit=2&cursor={page1.next_cursor}")
            assert page2_resp.status_code == 200
            page2 = RunListResponse.model_validate(page2_resp.json())
            assert len(page2.runs) == 1
            assert page2.runs[0].id == id1
            assert page2.next_cursor is None

            # Get run with full ID
            r3_resp = await client.get(f"/runs/{id3}")
            assert r3_resp.status_code == 200
            r3_state = RunState.model_validate(r3_resp.json())
            assert r3_state.id == id3
            assert r3_state.workflow_path == "workflows/w3.yaml"

            # Get run with unique prefix (full timestamp plus part of hex suffix)
            prefix = id3[:-2]
            prefix_resp = await client.get(f"/runs/{prefix}")
            assert prefix_resp.status_code == 200
            prefix_state = RunState.model_validate(prefix_resp.json())
            assert prefix_state.id == id3

            # Ambiguous prefix (shared timestamp prefix) returns 409
            ambig_prefix = id3[:15]
            ambig_resp = await client.get(f"/runs/{ambig_prefix}")
            assert ambig_resp.status_code == 409
            assert ambig_resp.json()["error"]["code"] == "ambiguous_run_id"

            # 404 for unknown run
            missing_resp = await client.get("/runs/unknown_id_12345")
            assert missing_resp.status_code == 404
            assert missing_resp.json()["error"]["code"] == "run_not_found"

    asyncio.run(_check())


def test_run_control_answer_double_answer_and_approve(tmp_path: Path) -> None:
    """Run started over REST can be answered and approved; double-answer returns 409 conflict."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    shutil.copy(EXAMPLE_WORKFLOW, wf_dir / "foo_or_woo.yaml")

    staged_wf = wf_dir / "staged.yaml"
    staged_wf.write_text(
        """version: 1
name: staged_demo
stages:
  s1:
    title: "Stage 1"
    require_approval: true
  s2:
    title: "Stage 2"
    require_approval: false
nodes:
  n1:
    op: standard_io/demo:Echo
    stage: s1
    inputs:
      text: "hello"
  n2:
    op: standard_io/demo:Echo
    stage: s2
    inputs:
      text: $n1.text
""",
        encoding="utf-8",
    )

    app = create_app(tmp_path)

    async def _test_checkpoint_and_approval() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Start checkpoint run
            create_resp = await client.post(
                "/runs",
                json={"workflow_path": "workflows/foo_or_woo.yaml", "inputs": {}},
            )
            assert create_resp.status_code == 201
            cp_run_id = create_resp.json()["run_id"]

            # Poll until checkpoint is available
            deadline = time.monotonic() + 10.0
            found_cp = False
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{cp_run_id}")
                assert state_resp.status_code == 200
                cps = state_resp.json().get("checkpoints", [])
                if cps and cps[0]["checkpoint_id"] == "cp_0":
                    found_cp = True
                    break
                await asyncio.sleep(0.02)
            assert found_cp, "Checkpoint was not created in time"

            # First answer succeeds
            ans_resp = await client.post(
                f"/runs/{cp_run_id}/checkpoints/pick/cp_0/answer",
                json={"answer": "foo"},
            )
            assert ans_resp.status_code == 200
            assert ans_resp.json()["status"] == "ok"

            retry = await client.post(
                f"/runs/{cp_run_id}/checkpoints/pick/cp_0/answer",
                json={"answer": "foo", "occurrence_id": cps[0]["occurrence_id"]},
            )
            assert retry.status_code == 200 and retry.json() == ans_resp.json()

            # Double-answer returns 409 conflict
            double_resp = await client.post(
                f"/runs/{cp_run_id}/checkpoints/pick/cp_0/answer",
                json={"answer": "woo"},
            )
            assert double_resp.status_code == 409
            assert double_resp.json()["error"]["code"] == "checkpoint_already_answered"

            # Wait for run to finish successfully
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{cp_run_id}")
                if state_resp.json()["status"] == "SUCCESS":
                    break
                await asyncio.sleep(0.02)
            assert state_resp.json()["status"] == "SUCCESS"

            # 2. Start staged run with approval gate
            staged_create_resp = await client.post(
                "/runs",
                json={"workflow_path": "workflows/staged.yaml", "inputs": {}},
            )
            assert staged_create_resp.status_code == 201
            staged_run_id = staged_create_resp.json()["run_id"]

            # Poll until stage gate s1 is WAITING
            deadline = time.monotonic() + 10.0
            found_gate = False
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{staged_run_id}")
                assert state_resp.status_code == 200
                gates = state_resp.json().get("stage_gates", {})
                if gates.get("s1", {}).get("status") == "WAITING":
                    found_gate = True
                    break
                await asyncio.sleep(0.02)
            assert found_gate, "Stage gate s1 was not WAITING in time"

            # Approve stage gate
            app_resp = await client.post(
                f"/runs/{staged_run_id}/stages/s1/approve",
                json={"occurrence_id": gates["s1"]["occurrence_id"]},
            )
            assert app_resp.status_code == 200
            assert app_resp.json()["status"] == "ok"

            # An identical approval returns its original receipt
            double_app_resp = await client.post(
                f"/runs/{staged_run_id}/stages/s1/approve",
                json={"occurrence_id": gates["s1"]["occurrence_id"]},
            )
            assert double_app_resp.status_code == 200
            assert double_app_resp.json() == app_resp.json()

            # Wait for staged run to finish successfully
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{staged_run_id}")
                if state_resp.json()["status"] == "SUCCESS":
                    break
                await asyncio.sleep(0.02)
            assert state_resp.json()["status"] == "SUCCESS"

    asyncio.run(_test_checkpoint_and_approval())


def test_run_control_cancel_and_resume(tmp_path: Path) -> None:
    """POST /runs/{id}/cancel sets cancel_requested; POST /runs/{id}/resume resumes waiting run."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    shutil.copy(EXAMPLE_WORKFLOW, wf_dir / "foo_or_woo.yaml")

    store = RunStore(tmp_path)
    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Cancel
            create_resp = await client.post(
                "/runs",
                json={"workflow_path": "workflows/foo_or_woo.yaml", "inputs": {}},
            )
            run_id = create_resp.json()["run_id"]

            cancel_resp = await client.post(f"/runs/{run_id}/cancel")
            assert cancel_resp.status_code == 200
            assert cancel_resp.json()["status"] == "ok"
            assert store.is_cancel_requested(run_id) is True

            # 2. Resume waiting/failed run
            # Create a run in WAITING_FOR_USER state with an answered checkpoint
            w_id = store.create_run(
                workflow_path="workflows/foo_or_woo.yaml",
                workflow_bytes=(wf_dir / "foo_or_woo.yaml").read_bytes(),
                node_ids=["pick", "echo"],
            )
            store.update_run_status(w_id, RunStatus.WAITING_FOR_USER)
            store.create_checkpoint(w_id, "pick", "cp_0", "foo or woo?")
            store.answer_checkpoint(w_id, "pick", "cp_0", "foo")

            resume_resp = await client.post(f"/runs/{w_id}/resume")
            assert resume_resp.status_code == 200
            assert resume_resp.json()["run_id"] == w_id

            # Wait for resumed run to complete
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{w_id}")
                if state_resp.json()["status"] == "SUCCESS":
                    break
                await asyncio.sleep(0.02)
            assert state_resp.json()["status"] == "SUCCESS"

            # Resuming an already SUCCESS run returns 409 conflict
            again_resp = await client.post(f"/runs/{w_id}/resume")
            assert again_resp.status_code == 409
            assert again_resp.json()["error"]["code"] == "run_not_resumable"

    asyncio.run(_test())


def test_node_logs_endpoint_and_sse_batching(tmp_path: Path) -> None:
    """REST logs endpoint supports offset; node_log batches under 50ms and history+stream=file."""
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/test.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=["worker"],
    )
    logs_dir = store.run_dir(run_id) / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    stdout_file = logs_dir / "worker.stdout.log"

    initial_lines = [f"line {i}\n" for i in range(3000)]
    stdout_file.write_text("".join(initial_lines), encoding="utf-8", newline="\n")

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Test REST endpoint with offset=0
            resp = await client.get(f"/runs/{run_id}/nodes/worker/logs/stdout?offset=0")
            assert resp.status_code == 200
            history_text = resp.text
            next_offset = int(resp.headers["X-Next-Offset"])
            assert next_offset == stdout_file.stat().st_size
            assert history_text.splitlines() == [f"line {i}" for i in range(3000)]

            # Test slice from byte 100
            resp_slice = await client.get(f"/runs/{run_id}/nodes/worker/logs/stdout?offset=100")
            assert resp_slice.status_code == 200
            expected_slice = "".join(initial_lines).encode("utf-8")[100:].decode("utf-8")
            assert resp_slice.text == expected_slice
            assert int(resp_slice.headers["X-Next-Offset"]) == next_offset

            # Test empty log
            resp_stderr = await client.get(f"/runs/{run_id}/nodes/worker/logs/stderr?offset=0")
            assert resp_stderr.status_code == 200
            assert resp_stderr.text == ""
            assert resp_stderr.headers["X-Next-Offset"] == "0"

            # Test invalid stream
            bad_stream = await client.get(f"/runs/{run_id}/nodes/worker/logs/invalid")
            assert bad_stream.status_code == 400
            assert bad_stream.json()["error"]["code"] == "invalid_stream"

            # 2. Test SSE streaming with log tailing
            store.update_run_status(run_id, RunStatus.RUNNING)

            async def _stream_consumer() -> list[SseFrame]:
                stream_resp = await client.get(
                    f"/runs/{run_id}/stream?log_offset={next_offset}",
                    timeout=20.0,
                )
                return _parse_sse_stream(stream_resp.text)

            stream_task = asyncio.create_task(_stream_consumer())
            # Allow consumer to connect
            await asyncio.sleep(0.05)

            # Write remaining 7,000 lines (3000..9999) in bursts
            with open(stdout_file, "a", encoding="utf-8", newline="\n") as f:
                for i in range(3000, 10000):
                    f.write(f"line {i}\n")
                    if i % 1000 == 0:
                        f.flush()
                        await asyncio.sleep(0.01)
                f.flush()

            await asyncio.sleep(0.1)
            # Finish run
            store.update_run_status(run_id, RunStatus.SUCCESS)
            store.event_log(run_id).append(
                "run_status",
                RunStatusData(run_id=run_id, status=RunStatus.SUCCESS),
            )

            frames = await stream_task
            log_frames = [f for f in frames if f.event_type == "node_log"]
            assert len(log_frames) > 0
            # 7000 lines produced bounded SSE frames (< 50 frames!)
            assert len(log_frames) <= 50

            # All node_log frames have no id
            for frame in log_frames:
                assert frame.event_id is None
                assert isinstance(frame.data, NodeLogEvent)

            # Extract lines from stream
            stream_lines: list[str] = []
            for frame in log_frames:
                assert isinstance(frame.data, NodeLogEvent)
                stream_lines.extend(frame.data.data.lines)

            # History plus stream equals the full file!
            history_lines = history_text.splitlines()
            combined_lines = history_lines + stream_lines
            assert len(combined_lines) == 10000
            assert combined_lines == [f"line {i}" for i in range(10000)]

    asyncio.run(_test())


def test_uploads_and_outputs_blob_download(tmp_path: Path) -> None:
    """POST /uploads saves file; uploaded path works as run input; blob download works."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_file = wf_dir / "read_and_write.yaml"
    wf_file.write_text(
        """version: 1
name: test_upload_pipeline
nodes:
  reader:
    op: standard_io/demo:ReadText
    inputs: {}
  writer:
    op: standard_io/demo:WriteText
    inputs:
      text: $reader.text
      filename: result.txt
""",
        encoding="utf-8",
    )

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Reject path traversal uploads
            for bad_name in ("../../evil.sh", "/etc/passwd", "sub/../evil.txt"):
                bad_resp = await client.post(
                    "/uploads",
                    files={"file": (bad_name, b"evil", "text/plain")},
                )
                assert bad_resp.status_code == 400
                assert bad_resp.json()["error"]["code"] == "invalid_filename"

            # 2. Upload valid file
            file_bytes = b"Hello from uploaded file!\nLine 2.\n"
            upload_resp = await client.post(
                "/uploads",
                files={"file": ("sample.txt", file_bytes, "text/plain")},
            )
            assert upload_resp.status_code == 201
            up_data = UploadResponse.model_validate(upload_resp.json())
            assert up_data.path == ".plynx/uploads/sample.txt"
            saved_file = tmp_path / ".plynx" / "uploads" / "sample.txt"
            assert saved_file.is_file()
            assert saved_file.read_bytes() == file_bytes

            # 3. Use uploaded file path as run input
            create_resp = await client.post(
                "/runs",
                json={
                    "workflow_path": "workflows/read_and_write.yaml",
                    "inputs": {"reader.path": up_data.path},
                },
            )
            assert create_resp.status_code == 201
            run_id = create_resp.json()["run_id"]

            # Wait for run to succeed
            deadline = time.monotonic() + 15.0
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{run_id}")
                assert state_resp.status_code == 200
                state = state_resp.json()
                if state["status"] in ("SUCCESS", "FAILED"):
                    break
                await asyncio.sleep(0.05)
            assert state["status"] == "SUCCESS", f"Run failed: {state.get('error')}"

            # 4. Blob download with media type (inline by default, attachment on ?download=1)
            download_resp = await client.get(f"/runs/{run_id}/nodes/writer/outputs/file")
            assert download_resp.status_code == 200
            assert "text/plain" in download_resp.headers.get("content-type", "")
            assert download_resp.headers.get("content-disposition", "").startswith("inline")
            assert download_resp.content == file_bytes

            attach_resp = await client.get(f"/runs/{run_id}/nodes/writer/outputs/file?download=1")
            assert attach_resp.status_code == 200
            assert attach_resp.headers.get("content-disposition", "").startswith("attachment")
            assert attach_resp.content == file_bytes
            not_directory = await client.get(
                f"/runs/{run_id}/nodes/writer/outputs/file/entries/a.txt"
            )
            assert not_directory.status_code == 400
            assert not_directory.json()["error"]["code"] == "not_a_directory"

            # Test 404 for unknown output
            missing_out = await client.get(f"/runs/{run_id}/nodes/writer/outputs/nonexistent")
            assert missing_out.status_code == 404
            assert missing_out.json()["error"]["code"] == "output_not_found"

    asyncio.run(_test())


def test_workflow_save_round_trip_and_validation(tmp_path: Path) -> None:
    """PUT /workflows/{path} keeps comments on unchanged save; rejects invalid workflows."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    wf_file = wf_dir / "foo_or_woo.yaml"
    wf_file.write_text(
        """# Workflow comment
version: 1
name: foo_or_woo # inline name comment
nodes:
  pick:
    # node comment
    op: standard_io/interactive:AskChoice
    inputs:
      question: "foo or woo?"
      options_csv: "foo, woo"
""",
        encoding="utf-8",
        newline="\n",
    )

    orig_bytes = wf_file.read_bytes()
    assert b"# Workflow comment" in orig_bytes

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Fetch document via GET
            get_resp = await client.get("/workflows/workflows/foo_or_woo.yaml")
            assert get_resp.status_code == 200
            doc = WorkflowDocument.model_validate(get_resp.json())

            # 2. Save unchanged workflow with new layout sidecar
            doc.layout = WorkflowLayout(
                nodes={"pick": NodePosition(x=100.5, y=200.5)},
                stage_positions={"main": NodePosition(x=320, y=180)},
                viewport=Viewport(x=10.0, y=20.0, zoom=1.5),
            )
            put_resp = await client.put(
                "/workflows/workflows/foo_or_woo.yaml",
                json=doc.model_dump(mode="json", by_alias=True),
            )
            assert put_resp.status_code == 200

            # Verify byte-identical YAML file (comments kept!)
            saved_bytes = wf_file.read_bytes()
            assert saved_bytes == orig_bytes

            # Verify layout sidecar written without mutable viewport
            sidecar = wf_dir / ".foo_or_woo.layout.json"
            assert sidecar.is_file()
            sidecar_data = json.loads(sidecar.read_text(encoding="utf-8"))
            assert sidecar_data["schema"] == 1
            assert sidecar_data["nodes"]["pick"]["x"] == 100.5
            assert sidecar_data["stage_positions"] == {"main": {"x": 320, "y": 180}}
            reloaded = await client.get("/workflows/workflows/foo_or_woo.yaml")
            assert reloaded.json()["layout"]["stage_positions"] == sidecar_data["stage_positions"]
            assert "viewport" not in sidecar_data

            # 3. Reject invalid workflow without touching the file
            current_bytes = wf_file.read_bytes()
            invalid_doc = doc.model_copy(deep=True)
            # Unknown op
            invalid_doc.workflow.nodes["pick"].op = "standard_io/demo:UnknownOp"

            invalid_resp = await client.put(
                "/workflows/workflows/foo_or_woo.yaml",
                json=invalid_doc.model_dump(mode="json", by_alias=True),
            )
            assert invalid_resp.status_code == 422
            assert invalid_resp.json()["error"]["code"] == "validation_failed"

            # File must be untouched!
            assert wf_file.read_bytes() == current_bytes

            # 4. Test POST /workflows/validate
            val_valid = await client.post(
                "/workflows/validate",
                json={"workflow": doc.workflow.model_dump(mode="json")},
            )
            assert val_valid.status_code == 200
            val_valid_res = ValidateWorkflowResponse.model_validate(val_valid.json())
            assert not any(i.severity == "error" for i in val_valid_res.issues)

            val_invalid = await client.post(
                "/workflows/validate",
                json={"workflow": invalid_doc.workflow.model_dump(mode="json")},
            )
            assert val_invalid.status_code == 200
            val_invalid_res = ValidateWorkflowResponse.model_validate(val_invalid.json())
            assert any(i.severity == "error" for i in val_invalid_res.issues)

    asyncio.run(_test())


def test_cancel_rejects_terminal_runs_and_idle_claims(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="w.yaml", workflow_bytes=b"version: 1", node_ids=[], status=RunStatus.PENDING
    )
    app = create_app(tmp_path)

    async def check_conflict() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(f"/runs/{run_id}/cancel")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "run_not_cancelable"
        assert not store.is_cancel_requested(run_id)

    claim = store.claim_run(run_id, "rename")
    asyncio.run(check_conflict())
    store.release_ownership(run_id, claim)
    store.update_run_status(run_id, RunStatus.SUCCESS)
    asyncio.run(check_conflict())


def test_server_cors_dev_origin_only(tmp_path: Path) -> None:
    app = create_app(tmp_path, dev_mode=True)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Allowed dev origin: localhost:3000
            resp_local = await client.get("/health", headers={"Origin": "http://localhost:3000"})
            assert resp_local.status_code == 200
            assert resp_local.headers.get("access-control-allow-origin") == "http://localhost:3000"

            # 2. Allowed dev origin: 127.0.0.1:3000
            resp_loop = await client.get("/health", headers={"Origin": "http://127.0.0.1:3000"})
            assert resp_loop.status_code == 200
            assert resp_loop.headers.get("access-control-allow-origin") == "http://127.0.0.1:3000"

            # 3. Disallowed origin: evil.com receives no CORS header
            resp_evil = await client.get("/health", headers={"Origin": "http://evil.com"})
            assert resp_evil.status_code == 200
            assert "access-control-allow-origin" not in resp_evil.headers

            # 4. Preflight request from allowed origin
            preflight_ok = await client.options(
                "/runs",
                headers={
                    "Origin": "http://localhost:3000",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert (
                preflight_ok.headers.get("access-control-allow-origin") == "http://localhost:3000"
            )

            # 5. Preflight request from disallowed origin receives no CORS header
            preflight_evil = await client.options(
                "/runs",
                headers={
                    "Origin": "http://evil.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert "access-control-allow-origin" not in preflight_evil.headers

        # 6. Dev mode disabled: even dev origin gets no CORS header
        prod_app = create_app(tmp_path, dev_mode=False)
        prod_transport = httpx.ASGITransport(app=prod_app)
        async with httpx.AsyncClient(
            transport=prod_transport, base_url="http://testserver"
        ) as prod_client:
            resp_prod = await prod_client.get(
                "/health", headers={"Origin": "http://localhost:3000"}
            )
            assert resp_prod.status_code == 200
            assert "access-control-allow-origin" not in resp_prod.headers

    asyncio.run(_test())


def test_server_loopback_host_binding_refusal(tmp_path: Path) -> None:
    # 1. Allowed loopback interfaces
    assert is_loopback_host("127.0.0.1") is True
    assert is_loopback_host("localhost") is True
    assert is_loopback_host("::1") is True
    assert is_loopback_host("127.0.0.42") is True
    assert validate_host("127.0.0.1") == "127.0.0.1"
    assert validate_host("localhost") == "localhost"
    assert validate_host("::1") == "::1"

    # 2. Refused non-loopback hosts
    assert is_loopback_host("0.0.0.0") is False
    assert is_loopback_host("192.168.1.100") is False
    assert is_loopback_host("example.com") is False
    assert is_loopback_host("::") is False

    with pytest.raises(NonLoopbackHostError, match=r"Binding to non-loopback host.*refused"):
        validate_host("0.0.0.0")

    with pytest.raises(NonLoopbackHostError, match=r"Binding to non-loopback host.*refused"):
        validate_host("192.168.1.100")

    # 3. create_app with non-loopback host raises
    with pytest.raises(NonLoopbackHostError):
        create_app(tmp_path, host="0.0.0.0")

    # create_app with loopback host succeeds
    valid_app = create_app(tmp_path, host="127.0.0.1")
    assert valid_app is not None

    # 4. validate_host with non-loopback host raises
    with pytest.raises(NonLoopbackHostError):
        validate_host("0.0.0.0")

    # 5. CLI plynx ui --host 0.0.0.0 fails with parameter error
    runner = CliRunner()
    res = runner.invoke(main, ["ui", "--host", "0.0.0.0", "--no-browser"])
    assert res.exit_code != 0
    assert "refused" in res.output.lower() or "loopback" in res.output.lower()


def test_server_clean_endpoint(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    blob_store = BlobStore.from_workspace(tmp_path)
    now = time.time()
    old_time = now - (20 * 86400)  # 20 days ago

    # Create unreferenced blob and old run blob
    sha_unreferenced, _ = blob_store.put_bytes(b"orphan-server-blob")
    sha_old_run_out, _ = blob_store.put_bytes(b"old-server-run-output")

    # Create old unpinned run in store
    old_run_id = generate_run_id(now=old_time)
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO runs (id, workflow_path, workflow_sha256, status, created_at, pinned)
            VALUES (?, 'wf.yaml', 'sha_wf', 'SUCCESS', ?, 0)
            """,
            (old_run_id, old_time),
        )
    old_run_dir = store.run_dir(old_run_id)
    n1_dir = old_run_dir / "nodes" / "n1"
    n1_dir.mkdir(parents=True, exist_ok=True)
    manifest = ResultManifest(
        status="SUCCESS",
        cache_key="key",
        cache_hit=False,
        started_at=old_time,
        finished_at=old_time,
        outputs={
            "out": ResultFileValue(
                sha256=sha_old_run_out,
                size_bytes=len(b"old-server-run-output"),
                media=None,
                filename="out.txt",
            )
        },
    )
    (n1_dir / "result.json").write_text(manifest.to_json(), encoding="utf-8")

    items_folder = store.items_dir("a" * 64)
    items_folder.mkdir(parents=True)
    os.utime(items_folder, (old_time, old_time))

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # 1. Validation error on negative days
            neg_resp = await client.post("/clean", json={"days": -1})
            assert neg_resp.status_code == 422

            # 2. Dry run clean (14 days): identifies 1 run, 2 blobs
            dry_resp = await client.post("/clean", json={"days": 14, "dry_run": True})
            assert dry_resp.status_code == 200
            dry_data = CleanResponse.model_validate(dry_resp.json())
            assert dry_data.deleted_runs == 1
            assert dry_data.deleted_blobs == 2
            assert dry_data.reclaimed_bytes > 0
            assert dry_data.deleted_item_folders == 1

            # Verify files still exist after dry run
            assert old_run_dir.exists()
            assert blob_store.exists(sha_unreferenced)
            assert blob_store.exists(sha_old_run_out)

            # 3. Real clean on /api/v1/clean: deletes old run and unreferenced blobs
            real_resp = await client.post(
                "/api/v1/clean",
                json={"days": 14, "dry_run": False},
            )
            assert real_resp.status_code == 200
            real_data = CleanResponse.model_validate(real_resp.json())
            assert real_data.deleted_runs == 1
            assert real_data.deleted_blobs == 2
            assert real_data == dry_data

            # Verify files deleted from disk
            assert not old_run_dir.exists()
            assert not items_folder.exists()
            assert not blob_store.exists(sha_unreferenced)
            assert not blob_store.exists(sha_old_run_out)

            # 4. Subsequent clean on empty: returns 0 deleted
            empty_resp = await client.post("/clean", json={})
            assert empty_resp.status_code == 200
            empty_data = CleanResponse.model_validate(empty_resp.json())
            assert empty_data.deleted_runs == 0
            assert empty_data.deleted_blobs == 0
            assert empty_data.reclaimed_bytes == 0

    asyncio.run(_test())


def test_server_serves_static_logo_and_favicon(tmp_path: Path) -> None:
    static_dir = tmp_path / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    (static_dir / "index.html").write_text("<!doctype html><title>PLynx</title>", encoding="utf-8")
    (static_dir / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\nlogo")
    (static_dir / "favicon.png").write_bytes(b"\x89PNG\r\n\x1a\nfavicon")

    app = create_app(tmp_path, static_dir=static_dir)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            logo_resp = await client.get("/logo.png")
            assert logo_resp.status_code == 200
            assert logo_resp.headers["content-type"] == "image/png"
            assert logo_resp.content == b"\x89PNG\r\n\x1a\nlogo"

            fav_resp = await client.get("/favicon.png")
            assert fav_resp.status_code == 200
            assert fav_resp.headers["content-type"] == "image/png"
            assert fav_resp.content == b"\x89PNG\r\n\x1a\nfavicon"

    asyncio.run(_test())


def test_get_run_includes_workflow_snapshot(tmp_path: Path) -> None:
    """GET /runs/{id} returns workflow_snapshot loaded from workflow.snapshot.yaml."""
    wf_yaml = (
        "version: 1\n"
        "name: Snapshot Test Workflow\n"
        "nodes:\n"
        "  step1:\n"
        "    op: builtin/demo:echo\n"
        "    inputs:\n"
        "      text: initial-value\n"
    )
    wf_file = tmp_path / "wf.yaml"
    wf_file.write_text(wf_yaml, encoding="utf-8")

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="wf.yaml",
        workflow_bytes=wf_yaml.encode("utf-8"),
        node_ids=["step1"],
    )

    # Modify the workflow on disk after the run was created
    wf_file.write_text(wf_yaml.replace("initial-value", "edited-value"), encoding="utf-8")

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.get(f"/api/v1/runs/{run_id}")
            assert resp.status_code == 200
            data = resp.json()
            assert data["workflow_snapshot"] is not None
            assert data["workflow_snapshot"]["name"] == "Snapshot Test Workflow"
            assert data["workflow_snapshot"]["nodes"]["step1"]["inputs"]["text"] == "initial-value"

    asyncio.run(_test())


def test_answer_checkpoint_auto_resumes_unowned_waiting_run(tmp_path: Path) -> None:
    """Answering a checkpoint on a WAITING_FOR_USER run with owner_pid=None auto-resumes it."""
    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    shutil.copy(EXAMPLE_WORKFLOW, wf_dir / "foo_or_woo.yaml")

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/foo_or_woo.yaml",
        workflow_bytes=(wf_dir / "foo_or_woo.yaml").read_bytes(),
        node_ids=["pick", "echo"],
    )
    store.update_node_status(run_id, "pick", NodeStatus.WAITING_FOR_USER, attempt=1, exit_code=10)
    store.create_checkpoint(
        run_id,
        "pick",
        "cp_0",
        "foo or woo?",
        options=["foo", "woo"],
        allow_freeform=False,
    )
    store.update_run_status(run_id, RunStatus.WAITING_FOR_USER)

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            resp = await client.post(
                f"/api/v1/runs/{run_id}/checkpoints/pick/cp_0/answer",
                json={"answer": "foo"},
            )
            assert resp.status_code == 200

            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/api/v1/runs/{run_id}")
                state_data = state_resp.json()
                if state_data["status"] == "SUCCESS":
                    break
                await asyncio.sleep(0.02)

            assert state_data["status"] == "SUCCESS"
            assert state_data["nodes"]["pick"]["status"] == "SUCCESS"
            assert state_data["nodes"]["echo"]["status"] == "SUCCESS"

    asyncio.run(_test())


def test_server_node_id_and_port_validation_and_path_traversal(tmp_path: Path) -> None:
    """Validate node_id against NODE_ID_PATTERN and port name against snake_case pattern."""
    store = RunStore(tmp_path)
    run_id = generate_run_id()
    with store._connect() as conn:
        conn.execute(
            """
            INSERT INTO runs (id, workflow_path, workflow_sha256, status, created_at, pinned)
            VALUES (?, 'wf.yaml', 'sha_wf', 'SUCCESS', ?, 0)
            """,
            (run_id, time.time()),
        )

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Logs: invalid node_id traversal and malformed names
            for bad_node in ("%2e%2e", "Node-1", "bad.node", "123node", "invalid:node"):
                resp = await client.get(f"/runs/{run_id}/nodes/{bad_node}/logs/stdout")
                assert resp.status_code == 400
                assert resp.json()["error"]["code"] == "invalid_node_id"

            # 2. Outputs: invalid node_id
            for bad_node in ("%2e%2e", "Node-1", "bad.node", "123node"):
                resp = await client.get(f"/runs/{run_id}/nodes/{bad_node}/outputs/my_port")
                assert resp.status_code == 400
                assert resp.json()["error"]["code"] == "invalid_node_id"

            # 3. Outputs: invalid port name
            for bad_port in ("%2e%2e", "Port-1", "port.txt", "port-name"):
                resp = await client.get(f"/runs/{run_id}/nodes/valid_node/outputs/{bad_port}")
                assert resp.status_code == 400
                assert resp.json()["error"]["code"] == "invalid_output_name"

    asyncio.run(_test())


def test_server_uploads_collision_safe_and_size_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uploads stream in chunks, avoid filename collisions, and enforce size limits."""
    import plynx.server.app as app_mod

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # 1. Upload first time -> sample.txt
            r1 = await client.post("/uploads", files={"file": ("sample.txt", b"v1", "text/plain")})
            assert r1.status_code == 201
            assert r1.json()["path"] == ".plynx/uploads/sample.txt"
            assert (tmp_path / ".plynx" / "uploads" / "sample.txt").read_bytes() == b"v1"

            # 2. Upload same name -> sample-1.txt
            r2 = await client.post("/uploads", files={"file": ("sample.txt", b"v2", "text/plain")})
            assert r2.status_code == 201
            assert r2.json()["path"] == ".plynx/uploads/sample-1.txt"
            assert (tmp_path / ".plynx" / "uploads" / "sample-1.txt").read_bytes() == b"v2"

            # 3. Upload third time -> sample-2.txt
            r3 = await client.post("/uploads", files={"file": ("sample.txt", b"v3", "text/plain")})
            assert r3.status_code == 201
            assert r3.json()["path"] == ".plynx/uploads/sample-2.txt"

            # 4. Enforce upload size limit
            monkeypatch.setattr(app_mod, "MAX_UPLOAD_SIZE_BYTES", 50)
            monkeypatch.setattr(app_mod, "UPLOAD_CHUNK_SIZE", 16)
            r_large = await client.post(
                "/uploads",
                files={"file": ("big.bin", b"X" * 100, "application/octet-stream")},
            )
            assert r_large.status_code == 413
            assert r_large.json()["error"]["code"] == "upload_too_large"
            # Ensure no orphaned temp files remained
            uploads_dir = tmp_path / ".plynx" / "uploads"
            tmp_files = list(uploads_dir.glob("*.tmp"))
            assert not tmp_files

    asyncio.run(_test())


def test_sse_resumed_run_does_not_disconnect_on_prior_failed_event(tmp_path: Path) -> None:
    """Replaying a prior FAILED event on a resumed RUNNING run must not close the SSE stream."""
    from plynx.api_models import NodeStatusData

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/resume_sse.yaml",
        workflow_bytes=b"version: 1\nname: resume_sse\nnodes: {}\n",
        node_ids=["step1"],
        status=RunStatus.RUNNING,
    )
    event_log = store.event_log(run_id)
    event_log.append("run_status", RunStatusData(run_id=run_id, status=RunStatus.RUNNING))
    event_log.append(
        "run_status",
        RunStatusData(run_id=run_id, status=RunStatus.FAILED, error="transient error"),
    )
    # Run has been claimed for resume: SQLite status is RUNNING even before new events arrive.
    store.update_run_status(run_id, RunStatus.RUNNING)

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def _produce_resumed_events() -> None:
                await asyncio.sleep(0.15)
                event_log.append(
                    "run_status", RunStatusData(run_id=run_id, status=RunStatus.RUNNING)
                )
                event_log.append(
                    "node_status",
                    NodeStatusData(
                        run_id=run_id,
                        node_id="step1",
                        status=NodeStatus.SUCCESS,
                        cache_hit=False,
                        attempt=2,
                    ),
                )
                store.update_run_status(run_id, RunStatus.SUCCESS)
                event_log.append(
                    "run_status", RunStatusData(run_id=run_id, status=RunStatus.SUCCESS)
                )

            producer = asyncio.create_task(_produce_resumed_events())
            try:
                resp = await client.get(f"/runs/{run_id}/stream", timeout=10.0)
            finally:
                await producer

            assert resp.status_code == 200
            frames = _parse_sse_stream(resp.text)
            event_frames = [f for f in frames if f.event_type != "node_log"]
            assert [f.event_id for f in event_frames] == [1, 2, 3, 4, 5]
            assert event_frames[-1].event_type == "run_status"
            assert getattr(event_frames[-1].data.data, "status", None) == RunStatus.SUCCESS

    asyncio.run(_test())


def test_sse_idle_tick_does_not_reparse_workflow_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SSE polling must use lightweight status checks and byte-offset tailing, never load_workflow."""
    import plynx.workflow.models as wf_models

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/idle_sse.yaml",
        workflow_bytes=(
            b"version: 1\nname: idle_sse\nnodes:\n  n1:\n    op: standard_io/demo:Echo\n"
            b"    inputs:\n      text: hello\n"
        ),
        node_ids=["n1"],
        status=RunStatus.RUNNING,
    )
    event_log = store.event_log(run_id)
    event_log.append("run_status", RunStatusData(run_id=run_id, status=RunStatus.RUNNING))

    app = create_app(tmp_path)

    def _forbid_load_workflow(*args: object, **kwargs: object) -> object:
        raise AssertionError("workflow.snapshot.yaml must not be parsed during SSE streaming")

    monkeypatch.setattr(wf_models, "load_workflow", _forbid_load_workflow)
    get_run_state_calls = 0
    orig_get_run_state = app.state.store.get_run_state

    def _counting_get_run_state(rid: str) -> object:
        nonlocal get_run_state_calls
        get_run_state_calls += 1
        return orig_get_run_state(rid)

    monkeypatch.setattr(app.state.store, "get_run_state", _counting_get_run_state)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def _finish_after_idle_ticks() -> None:
                # Wait long enough for several idle poll ticks.
                await asyncio.sleep(0.35)
                store.update_run_status(run_id, RunStatus.SUCCESS)
                event_log.append(
                    "run_status", RunStatusData(run_id=run_id, status=RunStatus.SUCCESS)
                )

            finisher = asyncio.create_task(_finish_after_idle_ticks())
            try:
                resp = await client.get(f"/runs/{run_id}/stream", timeout=10.0)
            finally:
                await finisher

            assert resp.status_code == 200
            frames = _parse_sse_stream(resp.text)
            assert [f.event_id for f in frames] == [1, 2]
            assert get_run_state_calls == 0

    asyncio.run(_test())


def test_sse_stream_exits_promptly_on_server_shutdown(tmp_path: Path) -> None:
    """An active SSE stream for a non-terminal run closes promptly on request_shutdown()."""
    app = create_app(tmp_path)
    store: RunStore = app.state.store
    run_id = store.create_run(
        workflow_path="workflows/shutdown_sse.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
    )
    store.update_run_status(run_id, RunStatus.RUNNING)
    event_log = store.event_log(run_id)
    event_log.append("run_status", RunStatusData(run_id=run_id, status=RunStatus.RUNNING))

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:

            async def _trigger_shutdown() -> None:
                await asyncio.sleep(0.1)
                app.state.server.request_shutdown()

            trigger = asyncio.create_task(_trigger_shutdown())
            try:
                resp = await client.get(f"/runs/{run_id}/stream", timeout=5.0)
            finally:
                await trigger

            assert resp.status_code == 200
            frames = _parse_sse_stream(resp.text)
            assert [f.event_id for f in frames] == [1]

    asyncio.run(_test())


def test_event_log_read_from_offset_handles_partial_trailing_line(tmp_path: Path) -> None:
    """read_from_offset waits for newline termination before advancing past a partial line."""
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/partial.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
    )
    event_log = store.event_log(run_id)
    ev1 = event_log.append("run_status", RunStatusData(run_id=run_id, status=RunStatus.RUNNING))
    events, offset = event_log.read_from_offset(0, after_seq=0)
    assert events == [ev1]
    assert offset == event_log.path.stat().st_size

    # Simulate a writer mid-line without trailing newline.
    partial_line = json.dumps(
        {
            "seq": 2,
            "ts": time.time(),
            "type": "run_status",
            "data": {"run_id": run_id, "status": "SUCCESS"},
        },
        separators=(",", ":"),
    )
    with event_log.path.open("ab") as handle:
        handle.write(partial_line[:20].encode("utf-8"))
        handle.flush()

    mid_events, mid_offset = event_log.read_from_offset(offset, after_seq=1)
    assert mid_events == []
    assert mid_offset == offset

    with event_log.path.open("ab") as handle:
        handle.write((partial_line[20:] + "\n").encode("utf-8"))
        handle.flush()

    final_events, final_offset = event_log.read_from_offset(mid_offset, after_seq=1)
    assert len(final_events) == 1
    assert final_events[0].seq == 2
    assert final_offset == event_log.path.stat().st_size


@pytest.mark.parametrize("delay_append", [False, True], ids=["ordinary", "delayed-append"])
def test_server_background_task_crash_marks_run_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, delay_append: bool
) -> None:
    """An unexpected exception in a background run task marks the run FAILED and emits an event."""
    from plynx.engine.executor import ExecutionRequest, Executor, NodeResult

    class CrashingExecutor(Executor):
        async def run(self, request: ExecutionRequest) -> NodeResult:
            raise RuntimeError("unexpected executor crash")

    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "echo.yaml").write_text(
        """version: 1
name: echo_crash
nodes:
  n1:
    op: standard_io/demo:Echo
    inputs:
      text: hello
""",
        encoding="utf-8",
    )

    app = create_app(tmp_path, executor_factory=lambda _ws: CrashingExecutor())
    entered, proceed = threading.Event(), threading.Event()
    append = EventLog.append

    def delayed_append(
        log: EventLog, event_type: EventType, data: Mapping[str, Any] | BaseModel
    ) -> RunEvent:
        if isinstance(data, RunStatusData) and data.status == RunStatus.FAILED:
            entered.set()
            assert proceed.wait(timeout=5)
        return append(log, event_type, data)

    if delay_append:
        monkeypatch.setattr(EventLog, "append", delayed_append)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            resp = await client.post(
                "/runs",
                json={"workflow_path": "workflows/echo.yaml", "inputs": {}},
            )
            assert resp.status_code == 201
            run_id = resp.json()["run_id"]

            if delay_append:
                try:
                    assert await asyncio.to_thread(entered.wait, 5)
                    # Cancellation must wait for the in-flight append before releasing the claim.
                    (run_task,) = app.state.server.background_tasks
                    run_task.cancel()
                    await asyncio.sleep(0)
                    during = (await client.get(f"/runs/{run_id}")).json()
                    assert during["status"] == "FAILED"
                    assert during["owner_pid"] is not None
                    assert not any(
                        event.type == "run_status" and event.data.status == RunStatus.FAILED
                        for event in app.state.store.event_log(run_id).read_after(0)
                    )
                finally:
                    proceed.set()

            deadline = time.monotonic() + 5.0
            state_data: dict[str, object] = {}
            while time.monotonic() < deadline:
                state_resp = await client.get(f"/runs/{run_id}")
                state_data = state_resp.json()
                if state_data.get("status") == "FAILED" and state_data.get("owner_pid") is None:
                    break
                await asyncio.sleep(0.02)

            assert state_data["status"] == "FAILED"
            assert "unexpected executor crash" in str(state_data.get("error", ""))
            assert state_data["owner_pid"] is None

            events = RunStore(tmp_path).event_log(run_id).read_after(0)
            assert events
            assert events[-1].type == "run_status"
            assert events[-1].data.status == RunStatus.FAILED

    asyncio.run(_test())


def test_server_lifespan_shutdown_cancels_active_runs(tmp_path: Path) -> None:
    """Exiting the FastAPI lifespan requests cancellation and awaits active background runs."""
    from plynx.engine.executor import ExecutionRequest, Executor, NodeResult

    started_event = asyncio.Event()

    class BlockingExecutor(Executor):
        async def run(self, request: ExecutionRequest) -> NodeResult:
            started_event.set()
            if request.cancel_event is not None:
                await request.cancel_event.wait()
            else:
                await asyncio.sleep(30)
            return NodeResult(
                status=NodeStatus.CANCELED,
                exit_code=-9,
                started_at=time.time(),
                finished_at=time.time(),
                error="canceled",
            )

    wf_dir = tmp_path / "workflows"
    wf_dir.mkdir(parents=True)
    (wf_dir / "slow.yaml").write_text(
        """version: 1
name: slow_shutdown
nodes:
  n1:
    op: standard_io/demo:Echo
    inputs:
      text: hello
""",
        encoding="utf-8",
    )

    app = create_app(tmp_path, executor_factory=lambda _ws: BlockingExecutor())

    async def _test() -> None:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                resp = await client.post(
                    "/runs",
                    json={"workflow_path": "workflows/slow.yaml", "inputs": {}},
                )
                assert resp.status_code == 201
                run_id = resp.json()["run_id"]
                await asyncio.wait_for(started_event.wait(), timeout=5.0)
                assert len(app.state.background_tasks) == 1

        store = RunStore(tmp_path)
        assert store.is_cancel_requested(run_id) is True
        assert len(app.state.background_tasks) == 0

    asyncio.run(_test())


def test_list_runs_pagination_and_workflow_path_filter(tmp_path: Path) -> None:
    """GET /runs supports limit, cursor, and workflow_path filtering."""
    store = RunStore(tmp_path)
    wf_a_ids: list[str] = []
    for _idx in range(5):
        rid = store.create_run(
            workflow_path="workflows/a.yaml",
            workflow_bytes=b"version: 1\nnodes: {}\n",
            node_ids=[],
        )
        wf_a_ids.append(rid)
        time.sleep(0.002)
    store.create_run(
        workflow_path="workflows/b.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
    )

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Filter by workflow_path with limit=2
            r1 = await client.get(
                "/runs",
                params={"workflow_path": "workflows/a.yaml", "limit": 2},
            )
            assert r1.status_code == 200
            d1 = r1.json()
            assert len(d1["runs"]) == 2
            assert all(r["workflow_path"] == "workflows/a.yaml" for r in d1["runs"])
            assert d1["next_cursor"] is not None

            # Fetch second page using cursor
            r2 = await client.get(
                "/runs",
                params={
                    "workflow_path": "workflows/a.yaml",
                    "limit": 2,
                    "cursor": d1["next_cursor"],
                },
            )
            assert r2.status_code == 200
            d2 = r2.json()
            assert len(d2["runs"]) == 2
            assert d2["next_cursor"] is not None

            # Fetch final page
            r3 = await client.get(
                "/runs",
                params={
                    "workflow_path": "workflows/a.yaml",
                    "limit": 2,
                    "cursor": d2["next_cursor"],
                },
            )
            assert r3.status_code == 200
            d3 = r3.json()
            assert len(d3["runs"]) == 1
            assert d3["next_cursor"] is None

            collected = [r["id"] for r in d1["runs"] + d2["runs"] + d3["runs"]]
            assert set(collected) == set(wf_a_ids)

    asyncio.run(_test())


def test_review_mode_prompts_with_supplied_inputs_and_missing_mode_uses_defaults(
    tmp_path: Path,
) -> None:
    workflows = tmp_path / "workflows"
    workflows.mkdir()
    example = Path(__file__).resolve().parents[1] / "examples" / "workflows" / "stage_example.yaml"
    shutil.copyfile(example, workflows / example.name)
    workflow_path = f"workflows/{example.name}"
    app = create_app(tmp_path)

    async def scenario() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            descriptors = await client.get(f"/api/v1/workflows/{workflow_path}/stage-fields")
            assert descriptors.status_code == 200
            compose, finish = descriptors.json()
            assert [field["label"] for field in compose["inputs"]] == ["Message", "Suffix"]
            assert compose["inputs"][1]["default"] == " "
            assert [field["label"] for field in finish["outputs"]] == ["Message"]

            for mode in ({}, {"input_review_mode": "review"}):
                launch = await client.post(
                    "/api/v1/runs",
                    json={"workflow_path": workflow_path, "inputs": {"join.a": "Hello"}, **mode},
                )
                assert launch.status_code == 201
                path = "/api/v1/runs/" + launch.json()["run_id"]
                if mode:
                    for stage in (compose, finish):
                        stage_id = stage["stage_id"]
                        async with asyncio.timeout(10):
                            while True:
                                run = (await client.get(path)).json()
                                gate = run["stage_gates"].get(stage_id)
                                if gate is not None:
                                    break
                                await asyncio.sleep(0.02)
                        assert gate["fields"] == stage["inputs"]
                        answer = await client.post(
                            f"{path}/stages/{stage_id}/inputs",
                            json={"occurrence_id": gate["occurrence_id"], "inputs": {}},
                        )
                        assert answer.status_code == 200
                await asyncio.wait_for(asyncio.gather(*app.state.background_tasks), timeout=10)
                final = (await client.get(path)).json()
                assert final["status"] == "SUCCESS"
                assert final["input_review_mode"] == mode.get("input_review_mode", "missing")
                assert bool(final["stage_gates"]) == bool(mode)
                assert final["run_inputs"] == {"join.a": "Hello", "join.b": " ", "end.b": " "}
                assert final["input_sources"] == {
                    "join.a": "api",
                    "join.b": "default",
                    "end.b": "default",
                }
                (result,) = [
                    port
                    for port in final["recorded_ports"]
                    if port["node_id"] == "end" and port["direction"] == "output"
                ]
                assert result["value"] == {"kind": "scalar", "value": "Hello  "}

    asyncio.run(scenario())


def test_directory_output_json_and_on_demand_zip_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GET directory output returns JSON by default and streams temp ZIP_STORED on ?download=true."""
    from plynx.store import RunStore
    from plynx_sdk.protocol import (
        DirectoryEntry,
        ResultDirectoryValue,
        ResultManifest,
    )

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/dir_demo.yaml",
        workflow_bytes=b"version: 1\nname: dir_demo\nnodes: {}\n",
        node_ids=["pack_node"],
    )
    store.update_run_status(run_id, RunStatus.SUCCESS)

    blob_store = BlobStore.from_workspace(tmp_path)
    hello_bytes = b"hello world\n"
    data_bytes = bytes(range(256))
    hello_sha, hello_size = blob_store.put_bytes(hello_bytes)
    data_sha, data_size = blob_store.put_bytes(data_bytes)

    manifest = ResultManifest(
        status="SUCCESS",
        cache_key="dir-test-key",
        cache_hit=False,
        started_at=1000.0,
        finished_at=1001.0,
        outputs={
            "bundle": ResultDirectoryValue(
                tree_sha256="a" * 64,
                entries=[
                    DirectoryEntry(path="sub/data.bin", sha256=data_sha, size_bytes=data_size),
                    DirectoryEntry(path="a/hello.txt", sha256=hello_sha, size_bytes=hello_size),
                ],
            ),
            "empty_dir": ResultDirectoryValue(
                tree_sha256="b" * 64,
                entries=[],
            ),
        },
    )
    node_dir = store.node_dir(run_id, "pack_node")
    node_dir.mkdir(parents=True, exist_ok=True)
    (node_dir / "result.json").write_text(manifest.to_json(), encoding="utf-8", newline="\n")

    created_tmps: list[Path] = []
    real_mkstemp = tempfile.mkstemp

    def _tracking_mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        fd, raw_path = real_mkstemp(*args, **kwargs)
        if str(raw_path).endswith(".zip"):
            created_tmps.append(Path(raw_path))
        return fd, raw_path

    monkeypatch.setattr(tempfile, "mkstemp", _tracking_mkstemp)

    app = create_app(tmp_path)

    async def _test() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            # Default download=false returns ResultDirectoryValue JSON, no .zip created
            json_resp = await client.get(f"/runs/{run_id}/nodes/pack_node/outputs/bundle")
            assert json_resp.status_code == 200
            assert "application/json" in json_resp.headers.get("content-type", "")
            payload = json_resp.json()
            assert payload["kind"] == "directory"
            assert payload["tree_sha256"] == "a" * 64
            assert len(payload["entries"]) == 2
            assert created_tmps == []
            assert list((tmp_path / ".plynx").rglob("*.zip")) == []
            binary_entry = await client.get(
                f"/runs/{run_id}/nodes/pack_node/outputs/bundle/entries/sub/data.bin"
            )
            assert binary_entry.content == data_bytes
            assert binary_entry.headers["content-type"] == "application/octet-stream"
            assert binary_entry.headers["content-disposition"] == 'attachment; filename="data.bin"'

            # download=true streams ZIP_STORED with regular 0o644 file permissions
            zip_resp = await client.get(
                f"/runs/{run_id}/nodes/pack_node/outputs/bundle?download=true"
            )
            assert zip_resp.status_code == 200
            assert zip_resp.headers.get("content-type") == "application/zip"
            disp = zip_resp.headers.get("content-disposition", "")
            assert disp.startswith("attachment")
            assert "bundle.zip" in disp

            with zipfile.ZipFile(io.BytesIO(zip_resp.content), "r") as zf:
                assert zf.namelist() == ["a/hello.txt", "sub/data.bin"]
                assert zf.read("a/hello.txt") == hello_bytes
                assert zf.read("sub/data.bin") == data_bytes
                for info in zf.infolist():
                    assert info.compress_type == zipfile.ZIP_STORED
                    mode = info.external_attr >> 16
                    assert stat.S_ISREG(mode)
                    assert stat.S_IMODE(mode) == 0o644

            assert len(created_tmps) == 1
            assert not created_tmps[0].exists()
            assert list((tmp_path / ".plynx").rglob("*.zip")) == []

            # Empty directory yields a valid empty .zip and deletes temp file
            empty_resp = await client.get(
                f"/runs/{run_id}/nodes/pack_node/outputs/empty_dir?download=true"
            )
            assert empty_resp.status_code == 200
            assert empty_resp.headers.get("content-type") == "application/zip"
            with zipfile.ZipFile(io.BytesIO(empty_resp.content), "r") as zf:
                assert zf.namelist() == []
            assert len(created_tmps) == 2
            assert not created_tmps[1].exists()

    asyncio.run(_test())


def test_directory_output_zip_size_limit_missing_blob_and_cleanup_on_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Oversized directory returns 413; missing blob returns 404; mid-stream error cleans temp file."""
    from plynx.server.routes import runs as runs_route
    from plynx.store import RunStore
    from plynx_sdk.protocol import (
        DirectoryEntry,
        ResultDirectoryValue,
        ResultManifest,
    )

    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/dir_limits.yaml",
        workflow_bytes=b"version: 1\nname: dir_limits\nnodes: {}\n",
        node_ids=["pack_node"],
    )
    store.update_run_status(run_id, RunStatus.SUCCESS)

    blob_store = BlobStore.from_workspace(tmp_path)
    ok_sha, ok_size = blob_store.put_bytes(b"ok-bytes")

    manifest = ResultManifest(
        status="SUCCESS",
        cache_key="dir-limit-key",
        cache_hit=False,
        started_at=1000.0,
        finished_at=1001.0,
        outputs={
            "huge": ResultDirectoryValue(
                tree_sha256="c" * 64,
                entries=[
                    DirectoryEntry(
                        path="big.bin",
                        sha256=ok_sha,
                        size_bytes=runs_route.MAX_DIRECTORY_ZIP_BYTES + 1,
                    ),
                    DirectoryEntry(
                        path="train/score é #%25.csv", sha256=ok_sha, size_bytes=ok_size
                    ),
                    DirectoryEntry(path="sample.m4a", sha256=ok_sha, size_bytes=ok_size),
                    DirectoryEntry(path="sample.ogg", sha256=ok_sha, size_bytes=ok_size),
                    DirectoryEntry(path="captions.vtt", sha256=ok_sha, size_bytes=ok_size),
                    DirectoryEntry(path="bad.txt", sha256="g" * 64, size_bytes=ok_size),
                ],
            ),
            "evicted": ResultDirectoryValue(
                tree_sha256="d" * 64,
                entries=[
                    DirectoryEntry(
                        path="gone.txt",
                        sha256="f" * 64,
                        size_bytes=12,
                    )
                ],
            ),
            "flaky": ResultDirectoryValue(
                tree_sha256="e" * 64,
                entries=[
                    DirectoryEntry(
                        path="ok.txt",
                        sha256=ok_sha,
                        size_bytes=ok_size,
                    )
                ],
            ),
        },
    )
    node_dir = store.node_dir(run_id, "pack_node")
    node_dir.mkdir(parents=True, exist_ok=True)
    (node_dir / "result.json").write_text(manifest.to_json(), encoding="utf-8", newline="\n")

    created_tmps: list[Path] = []
    real_mkstemp = tempfile.mkstemp

    def _tracking_mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        fd, raw_path = real_mkstemp(*args, **kwargs)
        if str(raw_path).endswith(".zip"):
            created_tmps.append(Path(raw_path))
        return fd, raw_path

    monkeypatch.setattr(tempfile, "mkstemp", _tracking_mkstemp)

    app = create_app(tmp_path)

    async def _test() -> None:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            # > 200 MiB directory still returns JSON when download=false
            huge_json = await client.get(f"/runs/{run_id}/nodes/pack_node/outputs/huge")
            assert huge_json.status_code == 200
            assert huge_json.json()["kind"] == "directory"

            # > 200 MiB directory returns 413 directory_too_large on ?download=true
            huge_zip = await client.get(
                f"/runs/{run_id}/nodes/pack_node/outputs/huge?download=true"
            )
            assert huge_zip.status_code == 413
            assert huge_zip.json()["error"]["code"] == "directory_too_large"
            assert created_tmps == []

            base = f"/api/v1/runs/{run_id}/nodes/pack_node/outputs/huge/entries"
            entry_path = quote("score é #%25.csv", safe="")
            entry = await client.get(f"{base}/train/{entry_path}")
            assert entry.status_code == 200
            assert entry.content == b"ok-bytes"
            assert entry.headers["content-type"].startswith("text/csv")
            attachment = await client.get(f"{base}/train/{entry_path}?download=true")
            assert attachment.content == entry.content
            assert (
                attachment.headers["content-disposition"]
                == f"attachment; filename*=utf-8''{entry_path}"
            )
            head = await client.head(f"{base}/train/{entry_path}")
            assert head.status_code == 200
            assert head.content == b""
            assert head.headers["content-length"] == str(ok_size)
            for filename, media in (("sample.m4a", "audio/mp4"), ("sample.ogg", "audio/ogg")):
                opened = await client.get(
                    base.removesuffix("/entries") + "/raw", params={"entry": filename}
                )
                assert opened.headers["content-type"] == media
                assert opened.headers["content-disposition"].startswith("inline;")
            captions = await client.get(f"{base}/captions.vtt")
            assert captions.headers["x-artifact-media-type"] == "text/vtt"
            assert captions.headers["content-type"].startswith("text/plain")
            for path in ("train", "Train/" + entry_path, "train/absent.csv"):
                assert (await client.get(f"{base}/{path}")).status_code == 404
            for path in ("bad.txt", "%2e%2e/file", "train//file", "train%5Cfile", ""):
                assert (await client.get(f"{base}/{path}")).status_code == 400
            missing = await client.get(base.replace("/huge/", "/evicted/") + "/gone.txt")
            assert missing.status_code == 404
            assert missing.json()["error"]["code"] == "blob_not_found"

            # Missing blob returns 404 blob_not_found with no leaked temp file
            evicted_zip = await client.get(
                f"/runs/{run_id}/nodes/pack_node/outputs/evicted?download=true"
            )
            assert evicted_zip.status_code == 404
            assert evicted_zip.json()["error"]["code"] == "blob_not_found"
            assert created_tmps == []

            # Mid-assembly exception unlinks temp file cleanly
            def _boom(*_args: Any, **_kwargs: Any) -> None:
                raise FileNotFoundError("simulated concurrent eviction")

            monkeypatch.setattr(shutil, "copyfileobj", _boom)
            flaky_zip = await client.get(
                f"/runs/{run_id}/nodes/pack_node/outputs/flaky?download=true"
            )
            assert flaky_zip.status_code == 404
            assert flaky_zip.json()["error"]["code"] == "blob_not_found"
            assert len(created_tmps) == 1
            assert not created_tmps[0].exists()

    asyncio.run(_test())


def test_combined_logs_endpoint_legacy_fallback_and_sse_agent_wake(tmp_path: Path) -> None:
    """GET .../logs/all serves combined.jsonl, falls back ordered=False for legacy runs, and tails agent writes."""
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/logs.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=["legacy_node", "ordered_node", "empty_node"],
    )
    logs_dir = store.run_dir(run_id) / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)

    # 1. Legacy run node: stdout.log + stderr.log, no combined.jsonl
    (logs_dir / "legacy_node.stdout.log").write_text("out-1\nout-2\n", encoding="utf-8")
    (logs_dir / "legacy_node.stderr.log").write_text("err-1\n", encoding="utf-8")

    # 2. Modern ordered node with a trailing half-written line (no \n)
    ordered_file = logs_dir / "ordered_node.combined.jsonl"
    ordered_file.write_text(
        '{"seq":1,"ts":100.0,"source":"stdout","text":"hello"}\n'
        '{"seq":2,"ts":100.1,"source":"stderr","text":"warn"}\n'
        '{"seq":3,"ts":100.2,"source":"stdout","text":"half-written',
        encoding="utf-8",
    )

    app = create_app(tmp_path)

    async def _test() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Legacy node returns ordered=False with stdout followed by stderr
            legacy_resp = await client.get(f"/runs/{run_id}/nodes/legacy_node/logs/all")
            assert legacy_resp.status_code == 200
            legacy_data = legacy_resp.json()
            assert legacy_data["ordered"] is False
            assert legacy_data["next_seq"] == 3
            assert [(e["seq"], e["source"], e["text"]) for e in legacy_data["entries"]] == [
                (1, "stdout", "out-1"),
                (2, "stdout", "out-2"),
                (3, "stderr", "err-1"),
            ]

            legacy_after = await client.get(
                f"/runs/{run_id}/nodes/legacy_node/logs/all?after_seq=2"
            )
            assert legacy_after.status_code == 200
            assert [(e["seq"], e["source"], e["text"]) for e in legacy_after.json()["entries"]] == [
                (3, "stderr", "err-1"),
            ]

            # Empty/unstarted node returns ordered=True, empty entries
            empty_resp = await client.get(f"/runs/{run_id}/nodes/empty_node/logs/all")
            assert empty_resp.status_code == 200
            assert empty_resp.json() == {"entries": [], "next_seq": 0, "ordered": True}

            # Ordered node parses complete lines only and ignores trailing half-written bytes
            ordered_resp = await client.get(f"/runs/{run_id}/nodes/ordered_node/logs/all")
            assert ordered_resp.status_code == 200
            ordered_data = ordered_resp.json()
            assert ordered_data["ordered"] is True
            assert ordered_data["next_seq"] == 2
            assert [(e["seq"], e["source"], e["text"]) for e in ordered_data["entries"]] == [
                (1, "stdout", "hello"),
                (2, "stderr", "warn"),
            ]

            # SSE _LogTailer wakes on combined.jsonl growth even when stdout.log/stderr.log don't grow
            store.update_run_status(run_id, RunStatus.RUNNING)
            agent_combined = logs_dir / "empty_node.combined.jsonl"
            agent_combined.write_text("", encoding="utf-8")

            async def _consume() -> list[SseFrame]:
                resp = await client.get(f"/runs/{run_id}/stream?log_offset=0", timeout=15.0)
                return _parse_sse_stream(resp.text)

            stream_task = asyncio.create_task(_consume())
            await asyncio.sleep(0.05)

            with agent_combined.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(
                    '{"seq":1,"ts":101.0,"source":"agent","text":"Turn 1 (mock) · completed · 5ms",'
                    '"turn_index":0,"provider":"mock","status":"completed"}\n'
                )
                handle.flush()

            await asyncio.sleep(0.15)
            store.update_run_status(run_id, RunStatus.SUCCESS)
            store.event_log(run_id).append(
                "run_status",
                RunStatusData(run_id=run_id, status=RunStatus.SUCCESS),
            )
            frames = await stream_task
            combined_frames = [
                f
                for f in frames
                if f.event_type == "node_log"
                and isinstance(f.data, NodeLogEvent)
                and f.data.data.node_id == "empty_node"
                and f.data.data.stream == "combined"
            ]
            assert len(combined_frames) >= 1
            assert combined_frames[0].event_id is None
            assert isinstance(combined_frames[0].data, NodeLogEvent)
            assert combined_frames[0].data.data.lines == []

    asyncio.run(_test())


def test_browse_local_input_paths(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    folder = workspace / "my inputs"
    (folder / "images").mkdir(parents=True)
    (folder / "data.txt").write_text("sample", encoding="utf-8")
    transport = httpx.ASGITransport(app=create_app(workspace))

    async def check() -> None:
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as client:
            endpoint = "/api/v1/filesystem"
            params = {"kind": "file", "path": "my inputs"}
            files = (await client.get(endpoint, params=params)).json()
            assert files["value"] == "my inputs"
            assert files["entries"] == [
                {"name": "images", "directory": True},
                {"name": "data.txt", "directory": False},
            ]
            params["kind"] = "directory"
            folders = (await client.get(endpoint, params=params)).json()
            assert folders["entries"] == files["entries"][:1]
            params["path"] = ".."
            external = (await client.get(endpoint, params=params)).json()
            assert external["value"] == tmp_path.resolve().as_posix()
            params["path"] = "my inputs/data.txt"
            assert (await client.get(endpoint, params=params)).status_code == 400
            assert (
                await client.get(endpoint, params=params, headers={"host": "remote.test"})
            ).status_code == 403

    asyncio.run(check())
