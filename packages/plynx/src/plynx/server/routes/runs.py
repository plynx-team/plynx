"""Run lifecycle, checkpoint, stage-gate, log, output, and SSE streaming routes."""

from __future__ import annotations

import asyncio
import contextlib
import json
import mimetypes
import os
import re
import secrets
import shutil
import tempfile
import time
import zipfile
from collections.abc import AsyncIterator
from html import escape
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Body, Query, Request
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from plynx_sdk.protocol import (
    ITEMS_FILENAME,
    PROGRESS_FILENAME,
    AgentTurnsManifest,
    CheckpointQuestion,
    DirectoryEntry,
    InputDirectoryValue,
    InputFileValue,
    ProtocolError,
    ResultDirectoryValue,
    ResultFileValue,
    ResultManifest,
    ResultValue,
    validate_batch_answers,
    validate_relative_path,
)
from plynx_sdk.saved_items import read_json_object
from pydantic import ValidationError
from starlette.background import BackgroundTask

from plynx.api_models import (
    SINGLE_QUESTION_ID,
    AgentTurnsResponse,
    AnswerCheckpointRequest,
    ArtifactGrantsResponse,
    CheckpointState,
    CombinedLogEntry,
    CombinedLogSource,
    CombinedLogsResponse,
    CreateArtifactGrantsRequest,
    CreateRunRequest,
    CreateRunResponse,
    DuplicateRunResponse,
    InputSource,
    NodeLogData,
    NodeLogEvent,
    NodeLogStream,
    NodeProgress,
    NodeProgressData,
    NodeProgressEvent,
    NodeSavedItems,
    ResetApplyRequest,
    ResetApplyResponse,
    ResetPlan,
    ResetPreviewRequest,
    RunListResponse,
    RunState,
    RunStatsResponse,
    RunStatus,
    RunStatusEvent,
    StageApproveRequest,
    StageGateKind,
    StageGateStatus,
    StageInputsRequest,
    UpdateRunRequest,
    is_batch_checkpoint,
)
from plynx.cas import BlobStore
from plynx.engine import Scheduler, SchedulerOptions
from plynx.engine.reset import InvalidResetInput, ResetPlanError, apply_reset, plan_reset
from plynx.engine.typed_reviews import ReviewChanged, ValidatorTimeout
from plynx.local_uri import ReviewFileChanged, ReviewFileUri
from plynx.server.artifact_grants import (
    GRANT_CORS_HEADERS,
    ExpiredArtifactGrantError,
    InvalidArtifactGrantError,
    UndeclaredArtifactPortError,
    mint_review_artifact_grants,
    serve_review_file_uri,
    verify_artifact_grant,
)
from plynx.server.artifacts import (
    BROWSER_MEDIA_KINDS,
    REPORT_CONTENT_POLICY,
    artifact_media_type,
    artifact_preview_kind,
)
from plynx.server.routes.workflows import dump_workflow_yaml
from plynx.server.state import (
    TERMINAL_RUN_STATUSES,
    ServerState,
    ServerStateDep,
    error_response,
)
from plynx.store import RunNotFoundError, RunOwnershipError, StoreError
from plynx.store.decisions import fingerprint
from plynx.store.event_log import serialize_run_event
from plynx.store.run_store import StageOccurrenceConflict
from plynx.store.telemetry import compute_run_stats, detect_baseline_drift
from plynx.workflow.models import (
    RUNTIME_NODE_ID_PATTERN,
    execution_node_ids,
    load_workflow,
)
from plynx.workflow.stage_inputs import StageInputError, launch_inputs, resolve_stage_inputs
from plynx.workflow.validator import get_stage_fields, validate_workflow

SSE_POLL_INTERVAL_SECONDS: float = 0.1
MAX_DIRECTORY_ZIP_BYTES: int = 200 * 1024 * 1024
_PORT_NAME_RE: re.Pattern[str] = re.compile(r"^[a-z][a-z0-9_]*$")
_SHA256_RE: re.Pattern[str] = re.compile(r"[0-9a-fA-F]{64}")
_CSP_AUTHORITY_RE = re.compile(r"[a-zA-Z0-9.-]+(?::[0-9]+)?")
_REPORT_CSP = f"sandbox allow-scripts; {REPORT_CONTENT_POLICY}"
_DOWNLOAD_MIMES = mimetypes.MimeTypes()
_ZIP_DEFAULT_DATE_TIME: tuple[int, int, int, int, int, int] = (2026, 1, 1, 0, 0, 0)
_ZIP_REGULAR_FILE_ATTR: int = 0o100644 << 16


def _safe_unlink(path: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)


router = APIRouter()


def _read_progress(path: Path) -> NodeProgress | None:
    try:
        return NodeProgress.model_validate_json(path.read_bytes())
    except (OSError, ValueError):
        return None


def _read_saved_items(path: Path) -> NodeSavedItems | None:
    data = read_json_object(path)
    try:
        return NodeSavedItems(done=data["done"], total=data["total"])
    except (KeyError, ValueError):
        return None


def _attach_progress(run: RunState, run_dir: Path) -> None:
    """Add progress bars and saved item counts. ``RunStore.get_run_state`` leaves them out."""
    for node_id, node in run.nodes.items():
        node_dir = run_dir / "nodes" / node_id
        node.progress = _read_progress(node_dir / PROGRESS_FILENAME)
        node.saved_items = _read_saved_items(node_dir / ITEMS_FILENAME)


def _parse_last_event_id(request: Request) -> int:
    raw = request.headers.get("Last-Event-ID") or request.query_params.get("last_event_id")
    if raw is None or not raw.strip():
        return 0
    try:
        val = int(raw.strip())
    except ValueError:
        return 0
    return max(val, 0)


def _format_sse_frame(
    *,
    event_type: str,
    data_json: str,
    seq: int | None = None,
) -> str:
    lines: list[str] = []
    if seq is not None:
        lines.append(f"id: {seq}")
    lines.append(f"event: {event_type}")
    lines.append(f"data: {data_json}")
    return "\n".join(lines) + "\n\n"


class _LogTailer:
    """Tails a run's node files into SSE ``node_log`` and ``node_progress`` frames."""

    def __init__(
        self,
        run_id: str,
        logs_dir: Path,
        *,
        after_seq: int,
        initial_log_offset: int | None,
    ) -> None:
        self.run_id = run_id
        self.logs_dir = logs_dir
        self.after_seq = after_seq
        self.initial_log_offset = initial_log_offset
        self.log_offsets: dict[tuple[str, str], int] = {}
        self.last_emit_times: dict[tuple[str, str], float] = {}
        self.sent_progress: dict[str, NodeProgress] = {}

    def collect_progress_frames(self) -> list[str]:
        """Return a frame for each progress file that changed since it was last returned."""
        frames: list[str] = []
        nodes_dir = self.logs_dir.parent / "nodes"
        for path in sorted(nodes_dir.glob(f"*/{PROGRESS_FILENAME}")):
            node_id = path.parent.name
            progress = _read_progress(path)
            if progress is None or self.sent_progress.get(node_id) == progress:
                continue
            self.sent_progress[node_id] = progress
            event = NodeProgressEvent(
                ts=time.time(),
                data=NodeProgressData(run_id=self.run_id, node_id=node_id, progress=progress),
            )
            payload = json.dumps(
                event.model_dump(mode="json", exclude={"seq"}),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            frames.append(_format_sse_frame(event_type="node_progress", data_json=payload))
        return frames

    def collect_frames(self, *, force_flush: bool = False) -> list[str]:
        """Read any newly appended log lines and return formatted SSE frames."""
        frames: list[str] = []
        if not self.logs_dir.is_dir():
            return frames
        now = time.monotonic()
        for log_file in sorted(self.logs_dir.glob("*.log")):
            name = log_file.name
            if not name.endswith(".log"):
                continue
            parts = name[:-4].split(".", 1)
            if len(parts) != 2 or parts[1] not in ("stdout", "stderr"):
                continue
            nid, stream_name = parts[0], parts[1]
            key = (nid, stream_name)

            if key not in self.log_offsets:
                if self.initial_log_offset is not None:
                    self.log_offsets[key] = self.initial_log_offset
                elif self.after_seq == 0:
                    self.log_offsets[key] = 0
                else:
                    try:
                        self.log_offsets[key] = log_file.stat().st_size
                    except OSError:
                        self.log_offsets[key] = 0

            cur_offset = self.log_offsets[key]
            last_emit = self.last_emit_times.get(key, 0.0)
            if not force_flush and (now - last_emit < 0.050):
                continue

            try:
                with open(log_file, "rb") as f:
                    f.seek(0, 2)
                    size = f.tell()
                    if size <= cur_offset:
                        continue
                    f.seek(cur_offset)
                    raw_bytes = f.read()
            except OSError:
                continue

            if not raw_bytes:
                continue

            if not force_flush and b"\n" in raw_bytes:
                last_nl = raw_bytes.rfind(b"\n")
                if last_nl == -1:
                    continue
                to_process = raw_bytes[: last_nl + 1]
                new_offset = cur_offset + last_nl + 1
            else:
                to_process = raw_bytes
                new_offset = cur_offset + len(raw_bytes)

            if not to_process:
                continue

            text = to_process.decode("utf-8", errors="replace")
            log_event = NodeLogEvent(
                ts=time.time(),
                data=NodeLogData(
                    run_id=self.run_id,
                    node_id=nid,
                    stream=NodeLogStream(stream_name),
                    offset=cur_offset,
                    lines=text.splitlines(),
                ),
            )
            payload = json.dumps(
                log_event.model_dump(mode="json", exclude_none=True),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            frames.append(_format_sse_frame(event_type="node_log", data_json=payload, seq=None))
            self.log_offsets[key] = new_offset
            self.last_emit_times[key] = now

        combined_suffix = ".combined.jsonl"
        for combined_file in sorted(self.logs_dir.glob("*.combined.jsonl")):
            name = combined_file.name
            if not name.endswith(combined_suffix):
                continue
            nid = name[: -len(combined_suffix)]
            if not nid:
                continue
            key = (nid, NodeLogStream.COMBINED.value)

            if key not in self.log_offsets:
                if self.initial_log_offset == 0 or (
                    self.initial_log_offset is None and self.after_seq == 0
                ):
                    self.log_offsets[key] = 0
                else:
                    try:
                        self.log_offsets[key] = combined_file.stat().st_size
                    except OSError:
                        self.log_offsets[key] = 0

            cur_offset = self.log_offsets[key]
            last_emit = self.last_emit_times.get(key, 0.0)
            if not force_flush and (now - last_emit < 0.050):
                continue

            try:
                with open(combined_file, "rb") as f:
                    f.seek(0, 2)
                    size = f.tell()
                    if size <= cur_offset:
                        continue
                    f.seek(cur_offset)
                    raw_bytes = f.read()
            except OSError:
                continue

            if not raw_bytes:
                continue

            if not force_flush:
                last_nl = raw_bytes.rfind(b"\n")
                if last_nl == -1:
                    continue
                new_offset = cur_offset + last_nl + 1
            else:
                new_offset = cur_offset + len(raw_bytes)

            log_event = NodeLogEvent(
                ts=time.time(),
                data=NodeLogData(
                    run_id=self.run_id,
                    node_id=nid,
                    stream=NodeLogStream.COMBINED,
                    offset=cur_offset,
                    lines=[],
                ),
            )
            payload = json.dumps(
                log_event.model_dump(mode="json", exclude_none=True),
                ensure_ascii=False,
                separators=(",", ":"),
            )
            frames.append(_format_sse_frame(event_type="node_log", data_json=payload, seq=None))
            self.log_offsets[key] = new_offset
            self.last_emit_times[key] = now

        return frames


async def _stream_run_events_generator(
    state: ServerState,
    resolved_id: str,
    request: Request,
    *,
    after_seq: int,
    tailer: _LogTailer,
    follow: bool = False,
) -> AsyncIterator[str]:
    event_log = state.store.event_log(resolved_id)
    event_byte_offset = 0
    progress_frames: list[str] = []
    while True:
        # Read before the events, so the node_status of a new attempt is sent ahead of its progress.
        progress_frames += await asyncio.to_thread(tailer.collect_progress_frames)
        events, next_offset = await asyncio.to_thread(
            event_log.read_from_offset,
            event_byte_offset,
            after_seq=after_seq,
        )
        # Publish reset notifications once their snapshot can be read. Retain the cursor
        # while the reset owner is still finishing the journal.
        try:
            run_status = await asyncio.to_thread(state.store.get_run_status, resolved_id)
        except RunOwnershipError:
            if state.shutdown_event.is_set() or await request.is_disconnected():
                break
            await asyncio.sleep(SSE_POLL_INTERVAL_SECONDS)
            continue
        event_byte_offset = next_offset
        for ev in events:
            if ev.seq is not None:
                after_seq = ev.seq
            payload = serialize_run_event(ev)
            yield _format_sse_frame(event_type=ev.type, data_json=payload, seq=ev.seq)

        is_terminal = run_status is None or run_status in TERMINAL_RUN_STATUSES

        if is_terminal and not follow:
            trailing, event_byte_offset = await asyncio.to_thread(
                event_log.read_from_offset,
                event_byte_offset,
                after_seq=after_seq,
            )
            last_trailing_status: RunStatus | None = None
            for ev in trailing:
                if ev.seq is not None:
                    after_seq = ev.seq
                if isinstance(ev, RunStatusEvent):
                    last_trailing_status = ev.data.status
                payload = serialize_run_event(ev)
                yield _format_sse_frame(event_type=ev.type, data_json=payload, seq=ev.seq)
            if (
                last_trailing_status is not None
                and last_trailing_status not in TERMINAL_RUN_STATUSES
            ):
                is_terminal = False

        if is_terminal:
            # The last state, written after the first read.
            progress_frames += await asyncio.to_thread(tailer.collect_progress_frames)
        log_frames = await asyncio.to_thread(tailer.collect_frames, force_flush=is_terminal)
        for frame in progress_frames + log_frames:
            yield frame
        progress_frames.clear()

        if (
            run_status is None
            or (is_terminal and not follow)
            or state.shutdown_event.is_set()
            or await request.is_disconnected()
        ):
            break
        try:
            interval = 1.0 if is_terminal else SSE_POLL_INTERVAL_SECONDS
            await asyncio.wait_for(state.shutdown_event.wait(), timeout=interval)
            break
        except TimeoutError:
            pass


@router.get("/runs", response_model=RunListResponse)
async def list_runs(
    state: ServerStateDep,
    limit: int = Query(default=50, ge=1, le=500),
    cursor: str | None = Query(default=None),
    workflow_path: str | None = Query(default=None),
) -> RunListResponse:
    """Return recent runs ordered newest first, plus any baseline drift alerts."""
    items = await asyncio.to_thread(
        state.store.list_runs,
        limit=limit + 1,
        cursor=cursor,
        workflow_path=workflow_path,
    )
    drift_alerts = (
        await asyncio.to_thread(
            detect_baseline_drift,
            state.store,
            workflow_path=workflow_path,
        )
        if cursor is None
        else []
    )
    if len(items) > limit:
        return RunListResponse(
            runs=items[:limit],
            next_cursor=items[limit - 1].id,
            drift_alerts=drift_alerts,
        )
    return RunListResponse(runs=items, next_cursor=None, drift_alerts=drift_alerts)


@router.get("/runs/stats", response_model=RunStatsResponse)
async def get_run_stats(
    state: ServerStateDep,
    workflow_path: str | None = Query(default=None),
) -> RunStatsResponse:
    """Return aggregated per-node execution stats and baseline drift alerts."""
    total_runs, nodes, drift_alerts = await asyncio.to_thread(
        compute_run_stats,
        state.store,
        workflow_path=workflow_path,
    )
    return RunStatsResponse(
        total_runs=total_runs,
        nodes=nodes,
        drift_alerts=drift_alerts,
    )


@router.get("/runs/{run_id}", response_model=RunState)
async def get_run(
    run_id: str,
    state: ServerStateDep,
) -> Any:
    """Return the full ``RunState`` for ``run_id`` (or unique prefix)."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    run_state = await asyncio.to_thread(
        state.store.get_run_state, resolved_id, include_recorded_ports=True
    )
    if run_state is None:
        return error_response(404, "run_not_found", f"Run {run_id!r} not found")
    _restore_legacy_gate_fields(run_state, state)
    await asyncio.to_thread(_attach_progress, run_state, state.store.run_dir(resolved_id))
    return run_state


@router.patch("/runs/{run_id}", response_model=RunState)
async def update_run(run_id: str, body: UpdateRunRequest, state: ServerStateDep) -> Any:
    """Set or clear the display title of an idle run."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None
    try:
        await asyncio.to_thread(state.store.set_run_title, resolved_id, body.title)
    except RunOwnershipError as exc:
        return error_response(409, "run_not_renameable", str(exc))
    except RunNotFoundError as exc:
        return error_response(404, "run_not_found", str(exc))
    return await get_run(resolved_id, state)


def _restore_legacy_gate_fields(run: RunState, state: ServerState) -> None:
    """Reconstruct a migrated open input form from its run snapshot."""
    if run.workflow_snapshot is None:
        return
    for gate in run.stage_gates.values():
        if (
            gate.kind == StageGateKind.INPUT
            and gate.status == StageGateStatus.WAITING
            and not gate.fields
        ):
            gate.fields = next(
                (
                    stage.inputs
                    for stage in get_stage_fields(run.workflow_snapshot, state.registry)
                    if stage.stage_id == gate.stage_id
                ),
                [],
            )


@router.post("/runs", response_model=CreateRunResponse, status_code=201)
async def create_run_endpoint(
    body: CreateRunRequest,
    state: ServerStateDep,
) -> Any:
    """Start a new workflow run asynchronously and return ``{ run_id }``."""
    launch_hash = None
    if body.occurrence_id:
        # Keep launch receipts created before the optional title field compatible.
        launch_hash = fingerprint(
            body.model_dump(mode="json", exclude={"title"} if body.title is None else None)
        )
    if launch_hash and body.occurrence_id:
        try:
            prior = await asyncio.to_thread(
                state.store.launch_receipt, body.occurrence_id, launch_hash
            )
        except StageOccurrenceConflict as exc:
            return error_response(409, "stage_gate_conflict", str(exc))
        if prior:
            return CreateRunResponse(run_id=prior)
    wf_candidate = (state.workspace_root / body.workflow_path).resolve()
    try:
        rel_wf = wf_candidate.relative_to(state.workspace_root).as_posix()
    except ValueError:
        return error_response(
            400,
            "invalid_workflow_path",
            "workflow_path must stay inside the workspace root",
        )

    layout_bytes: bytes | None = None
    if body.workflow is not None:
        wf_model = body.workflow
        workflow_bytes = dump_workflow_yaml(wf_model)
        if body.layout is not None:
            layout_bytes = (
                json.dumps(
                    body.layout.model_dump(mode="json", by_alias=True),
                    indent=2,
                )
                + "\n"
            ).encode("utf-8")
        else:
            sidecar = wf_candidate.with_name(f".{wf_candidate.stem}.layout.json")
            layout_bytes = (
                await asyncio.to_thread(sidecar.read_bytes) if sidecar.is_file() else None
            )
    else:
        if not wf_candidate.is_file():
            return error_response(
                404,
                "workflow_not_found",
                f"Workflow file not found: {body.workflow_path}",
            )
        try:
            wf_model = await asyncio.to_thread(load_workflow, wf_candidate)
        except (ValidationError, ValueError, OSError) as exc:
            return error_response(400, "invalid_workflow", str(exc))

        workflow_bytes = await asyncio.to_thread(wf_candidate.read_bytes)
        sidecar = wf_candidate.with_name(f".{wf_candidate.stem}.layout.json")
        layout_bytes = await asyncio.to_thread(sidecar.read_bytes) if sidecar.is_file() else None

    issues = validate_workflow(wf_model, state.registry, run_inputs=body.inputs)
    errors = [issue for issue in issues if issue.severity == "error"]
    if errors:
        msg = "; ".join(issue.message for issue in errors)
        return error_response(422, "validation_failed", msg)

    stages = get_stage_fields(wf_model, state.registry)
    if (body.reviewed_stage is None) != (body.occurrence_id is None):
        return error_response(
            422, "invalid_stage_inputs", "Send reviewed_stage and occurrence_id together"
        )
    try:
        initial_inputs, sources = launch_inputs(
            stages,
            body.inputs,
            state.workspace_root,
            "stage" if body.reviewed_stage is not None else "api",
            body.reviewed_stage,
            body.input_review_mode,
        )
    except StageInputError as exc:
        return error_response(422, "invalid_stage_inputs", str(exc), fields=exc.fields)
    if body.agent_provider is not None:
        initial_inputs["__agent_provider__"] = body.agent_provider.value
    if body.agent_model is not None:
        initial_inputs["__agent_model__"] = body.agent_model
    if body.max_injected_nodes is not None:
        initial_inputs["__max_injected_nodes__"] = body.max_injected_nodes

    claim = secrets.token_hex(16)
    try:
        run_id = await asyncio.to_thread(
            state.store.create_run,
            owner_token=claim,
            input_review_mode=body.input_review_mode,
            reviewed_stage=stages[0] if body.reviewed_stage is not None else None,
            occurrence_id=body.occurrence_id,
            stage_label=wf_model.stages[body.reviewed_stage].title if body.reviewed_stage else None,
            launch_hash=launch_hash,
            input_sources=sources,
            workflow_path=rel_wf,
            workflow_bytes=workflow_bytes,
            layout_bytes=layout_bytes,
            node_ids=execution_node_ids(wf_model),
            run_inputs=initial_inputs,
            title=body.title,
        )
    except StageOccurrenceConflict as exc:
        if body.occurrence_id and launch_hash:
            try:
                prior = await asyncio.to_thread(
                    state.store.launch_receipt, body.occurrence_id, launch_hash
                )
            except StageOccurrenceConflict:
                prior = None
            if prior:
                return CreateRunResponse(run_id=prior)
        return error_response(409, "stage_gate_conflict", str(exc))

    executor = state.executor_factory(state.workspace_root)
    scheduler = Scheduler(state.store, executor, state.registry)
    opts = SchedulerOptions(
        input_review_mode=body.input_review_mode,
        run_inputs=initial_inputs,
        no_cache=body.no_cache,
        agent_provider=body.agent_provider,
        agent_model=body.agent_model,
        max_injected_nodes=body.max_injected_nodes,
    )
    task = asyncio.create_task(
        scheduler.run(
            wf_model,
            workflow_path=rel_wf,
            workflow_bytes=workflow_bytes,
            layout_bytes=layout_bytes,
            run_id=run_id,
            claim=claim,
            options=opts,
        )
    )
    state.track_run_task(run_id, task, claim)
    return CreateRunResponse(run_id=run_id)


@router.post("/runs/{run_id}/cancel")
async def cancel_run_endpoint(
    run_id: str,
    state: ServerStateDep,
) -> Any:
    """Request cancellation for a run."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    try:
        await asyncio.to_thread(state.store.request_cancel, resolved_id)
    except RunOwnershipError as exc:
        return error_response(409, "run_not_cancelable", str(exc))
    return {"status": "ok", "run_id": resolved_id}


@router.post("/runs/{run_id}/duplicate", response_model=DuplicateRunResponse, status_code=201)
async def duplicate_run_endpoint(run_id: str, state: ServerStateDep) -> Any:
    """Copy an idle run without scheduling the child."""
    source_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert source_id is not None
    try:
        child_id = await asyncio.to_thread(state.store.duplicate_run, source_id)
    except RunNotFoundError as exc:
        return error_response(404, "run_not_found", str(exc))
    except (StoreError, ValueError, FileNotFoundError) as exc:
        return error_response(409, "duplication_conflict", str(exc))
    return DuplicateRunResponse(run_id=child_id, parent_run_id=source_id)


@router.post("/runs/{run_id}/reset/preview", response_model=ResetPlan)
async def preview_run_reset(run_id: str, body: ResetPreviewRequest, state: ServerStateDep) -> Any:
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None
    try:
        return await asyncio.to_thread(
            plan_reset,
            state.store,
            state.registry,
            resolved_id,
            body.roots,
            overrides=body.overrides,
        )
    except ResetPlanError as exc:
        return error_response(422, "invalid_reset_plan", str(exc))
    except StoreError as exc:
        return error_response(409, "reset_conflict", str(exc))


@router.post("/runs/{run_id}/reset/apply", response_model=ResetApplyResponse)
async def apply_run_reset(run_id: str, body: ResetApplyRequest, state: ServerStateDep) -> Any:
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None
    try:
        receipt = await asyncio.to_thread(
            apply_reset,
            state.store,
            state.registry,
            resolved_id,
            body.roots,
            body.plan_id,
            acknowledged_writes=body.acknowledged_writes,
            overrides=body.overrides,
        )
    except InvalidResetInput as exc:
        return error_response(422, "invalid_reset_plan", str(exc))
    except ResetPlanError as exc:
        return error_response(422, "invalid_write_acknowledgement", str(exc))
    except StoreError as exc:
        return error_response(409, "reset_conflict", str(exc))
    run = await asyncio.to_thread(
        state.store.get_run_state, resolved_id, include_recorded_ports=True
    )
    assert run is not None
    _restore_legacy_gate_fields(run, state)
    await asyncio.to_thread(_attach_progress, run, state.store.run_dir(resolved_id))
    return ResetApplyResponse(receipt=receipt, run=run)


@router.post("/runs/{run_id}/resume", response_model=CreateRunResponse)
async def resume_run_endpoint(
    run_id: str,
    state: ServerStateDep,
) -> Any:
    """Resume an existing failed, canceled, or waiting run."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    try:
        await state.start_resume(resolved_id)
    except RunOwnershipError as exc:
        return error_response(409, "run_not_resumable", str(exc))
    except StoreError as exc:
        return error_response(422, "invalid_snapshot_mutation", str(exc))
    return CreateRunResponse(run_id=resolved_id)


def _encode_request_answer(
    cp: CheckpointState,
    body: AnswerCheckpointRequest,
) -> tuple[str | None, str | None]:
    """Validate ``body`` against ``cp`` and return ``(stored_answer, error_message)``.

    Single-question checkpoints store the plain string; batch checkpoints store the
    JSON-encoded, normalized answer map.
    """
    if cp.typed is not None:
        if (
            body.typed is None
            or body.answers is not None
            or body.answer is not None
            or body.occurrence_id is None
        ):
            return None, "Provide typed and occurrence_id"
        return json.dumps({"$typed": body.typed}), None
    if body.typed is not None:
        return None, "Unexpected typed value"
    if (body.answer is None) == (body.answers is None):
        return None, "Provide exactly one of 'answer' or 'answers'"
    if is_batch_checkpoint(cp.questions):
        if body.answers is None:
            return None, "This checkpoint has multiple questions; provide 'answers'"
        try:
            normalized = validate_batch_answers(
                [CheckpointQuestion(**q.model_dump()) for q in cp.questions],
                body.answers,
            )
        except ProtocolError as exc:
            return None, str(exc)
        return json.dumps(normalized, ensure_ascii=False), None
    if body.answer is not None:
        return body.answer, None
    assert body.answers is not None
    single = body.answers.get(SINGLE_QUESTION_ID)
    if len(body.answers) == 1 and isinstance(single, str):
        return single, None
    return None, f"Provide 'answer' or 'answers' with the single key {SINGLE_QUESTION_ID!r}"


@router.post("/runs/{run_id}/checkpoints/{node_id}/{checkpoint_id}/answer")
async def answer_checkpoint_endpoint(
    run_id: str,
    node_id: str,
    checkpoint_id: str,
    body: AnswerCheckpointRequest,
    state: ServerStateDep,
) -> Any:
    """Submit an answer to an open checkpoint prompt."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    cp = await asyncio.to_thread(state.store.get_checkpoint, resolved_id, node_id, checkpoint_id)
    if cp is None:
        return error_response(
            404,
            "checkpoint_not_found",
            f"Checkpoint '{node_id}.{checkpoint_id}' not found in run {resolved_id!r}",
        )
    expected = f"{node_id}.{checkpoint_id}" if body.occurrence_id is None else body.occurrence_id
    if expected != cp.occurrence_id:
        return error_response(
            409, "checkpoint_already_answered", "This checkpoint occurrence is no longer open"
        )
    stored, answer_error = _encode_request_answer(cp, body)
    if answer_error is not None:
        return error_response(422, "invalid_answer", answer_error)
    assert stored is not None
    try:
        cp.validate_answer(stored)
    except ValueError as exc:
        return error_response(422, "invalid_answer", str(exc))

    try:
        applied = await asyncio.to_thread(
            state.store.answer_checkpoint,
            resolved_id,
            node_id,
            checkpoint_id,
            stored,
            occurrence_id=body.occurrence_id,
            source="api",
        )
    except ValueError as exc:
        path, separator, message = str(exc).partition(": ")
        fields = {path: message} if separator and path.startswith("value.") else {"value": str(exc)}
        return error_response(422, "invalid_answer", str(exc), fields=fields)
    except ReviewChanged as exc:
        await state.auto_resume_if_unowned(resolved_id)
        return error_response(409, "checkpoint_superseded", str(exc))
    except ValidatorTimeout as exc:
        return error_response(503, "validator_timeout", str(exc))
    except RuntimeError as exc:
        return error_response(503, "validator_error", str(exc))
    if not applied:
        return error_response(
            409,
            "checkpoint_already_answered",
            "The checkpoint is closed or belongs to a different occurrence",
        )
    if cp.answer is None:
        await state.auto_resume_if_unowned(resolved_id)
    if cp.typed is not None:
        return {"status": "ok", "checkpoint_id": checkpoint_id, "typed": body.typed}
    if is_batch_checkpoint(cp.questions):
        return {"status": "ok", "checkpoint_id": checkpoint_id, "answers": json.loads(stored)}
    return {"status": "ok", "checkpoint_id": checkpoint_id, "answer": stored}


@router.post("/runs/{run_id}/stages/{stage_id}/approve")
async def approve_stage_endpoint(
    run_id: str,
    stage_id: str,
    state: ServerStateDep,
    body: StageApproveRequest,
) -> Any:
    return await _submit_stage(run_id, stage_id, state, StageGateKind.APPROVAL, body)


@router.post("/runs/{run_id}/stages/{stage_id}/inputs")
async def stage_inputs_endpoint(
    run_id: str,
    stage_id: str,
    body: StageInputsRequest,
    state: ServerStateDep,
) -> Any:
    return await _submit_stage(run_id, stage_id, state, StageGateKind.INPUT, body)


async def _submit_stage(
    run_id: str,
    stage_id: str,
    state: ServerState,
    kind: StageGateKind,
    body: StageInputsRequest | StageApproveRequest,
) -> Any:
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None
    run = await asyncio.to_thread(state.store.get_run_state, resolved_id)
    gate = run.stage_gates.get(stage_id) if run else None
    conflict = error_response(409, "stage_gate_conflict", "This stage request is no longer open")
    submitted = body.inputs if isinstance(body, StageInputsRequest) else {}
    receipt = {
        "status": "ok",
        "stage_id": stage_id,
        "kind": kind,
        "occurrence_id": body.occurrence_id,
    }
    if (
        run is None
        or gate is None
        or gate.kind != kind
        or gate.occurrence_id != body.occurrence_id
        or gate.status != StageGateStatus.WAITING
        or run.cancel_requested
        or run.status in TERMINAL_RUN_STATUSES
    ):
        if await asyncio.to_thread(
            state.store.same_stage_submission,
            resolved_id,
            stage_id,
            kind,
            body.occurrence_id,
            submitted,
        ):
            return receipt
        return conflict

    values: dict[str, Any] = {}
    sources: dict[str, InputSource] = {}
    if isinstance(body, StageInputsRequest):
        _restore_legacy_gate_fields(run, state)
        try:
            values, sources = resolve_stage_inputs(
                gate.fields, body.inputs, run.run_inputs, state.workspace_root, source="stage"
            )
        except StageInputError as exc:
            return error_response(422, "invalid_stage_inputs", str(exc), fields=exc.fields)
    applied = await asyncio.to_thread(
        state.store.approve_stage_gate,
        resolved_id,
        stage_id,
        kind=kind,
        occurrence_id=body.occurrence_id,
        inputs=values,
        sources=sources,
        submitted=submitted,
        source="api",
    )
    if not applied:
        return conflict
    await state.auto_resume_if_unowned(resolved_id)
    return receipt


@router.get("/runs/{run_id}/nodes/{node_id}/logs/all", response_model=CombinedLogsResponse)
async def get_node_combined_logs(
    run_id: str,
    node_id: str,
    state: ServerStateDep,
    after_seq: int = Query(default=0, ge=0),
) -> Any:
    """Return ordered combined stdout/stderr/agent/attempt log entries after ``after_seq``."""
    if not RUNTIME_NODE_ID_PATTERN.match(node_id):
        return error_response(
            400,
            "invalid_node_id",
            f"Node ID {node_id!r} is invalid: must match {RUNTIME_NODE_ID_PATTERN.pattern}",
        )

    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    logs_dir = state.store.run_dir(resolved_id) / "logs"
    resolved_logs_dir = logs_dir.resolve()
    combined_path = (logs_dir / f"{node_id}.combined.jsonl").resolve()
    stdout_path = (logs_dir / f"{node_id}.stdout.log").resolve()
    stderr_path = (logs_dir / f"{node_id}.stderr.log").resolve()
    try:
        combined_path.relative_to(resolved_logs_dir)
        stdout_path.relative_to(resolved_logs_dir)
        stderr_path.relative_to(resolved_logs_dir)
    except ValueError:
        return error_response(
            400,
            "invalid_node_id",
            "Log path must stay inside the logs directory",
        )

    def _read_combined() -> CombinedLogsResponse:
        if combined_path.is_file():
            raw = combined_path.read_bytes()
            last_nl = raw.rfind(b"\n")
            if last_nl == -1:
                return CombinedLogsResponse(entries=[], next_seq=0, ordered=True)
            entries: list[CombinedLogEntry] = []
            last_seen_seq = 0
            for raw_line in raw[: last_nl + 1].splitlines():
                if not raw_line.strip():
                    continue
                try:
                    entry = CombinedLogEntry.model_validate_json(raw_line)
                except (ValidationError, ValueError):
                    continue
                if entry.seq > last_seen_seq:
                    last_seen_seq = entry.seq
                if entry.seq > after_seq:
                    entries.append(entry)
            return CombinedLogsResponse(
                entries=entries,
                next_seq=last_seen_seq,
                ordered=True,
            )

        stdout_exists = stdout_path.is_file()
        stderr_exists = stderr_path.is_file()
        if not stdout_exists and not stderr_exists:
            return CombinedLogsResponse(entries=[], next_seq=0, ordered=True)

        synthesized: list[CombinedLogEntry] = []
        seq_num = 0
        for path, src in (
            (stdout_path, CombinedLogSource.STDOUT),
            (stderr_path, CombinedLogSource.STDERR),
        ):
            if not path.is_file():
                continue
            try:
                mtime = path.stat().st_mtime
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for line in text.splitlines():
                seq_num += 1
                if seq_num > after_seq:
                    synthesized.append(
                        CombinedLogEntry(
                            seq=seq_num,
                            ts=mtime,
                            source=src,
                            text=line,
                        )
                    )
        return CombinedLogsResponse(
            entries=synthesized,
            next_seq=seq_num,
            ordered=False,
        )

    return await asyncio.to_thread(_read_combined)


@router.get("/runs/{run_id}/nodes/{node_id}/logs/{stream}")
async def get_node_logs(
    run_id: str,
    node_id: str,
    stream: str,
    state: ServerStateDep,
    offset: int = Query(default=0, ge=0),
) -> Any:
    """Return plain-text logs for a node stream from offset with X-Next-Offset header."""
    if not RUNTIME_NODE_ID_PATTERN.match(node_id):
        return error_response(
            400,
            "invalid_node_id",
            f"Node ID {node_id!r} is invalid: must match {RUNTIME_NODE_ID_PATTERN.pattern}",
        )

    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    if stream not in ("stdout", "stderr"):
        return error_response(
            400,
            "invalid_stream",
            f"Stream must be 'stdout' or 'stderr', got {stream!r}",
        )

    logs_dir = state.store.run_dir(resolved_id) / "logs"
    log_path = (logs_dir / f"{node_id}.{stream}.log").resolve()
    try:
        log_path.relative_to(logs_dir.resolve())
    except ValueError:
        return error_response(
            400,
            "invalid_node_id",
            "Log path must stay inside the logs directory",
        )

    if not log_path.is_file():
        return Response(
            content="",
            media_type="text/plain; charset=utf-8",
            headers={"X-Next-Offset": str(offset)},
        )

    def _read_log() -> tuple[str, int]:
        with open(log_path, "rb") as f:
            f.seek(0, 2)
            file_size = f.tell()
            if offset >= file_size:
                return "", file_size
            f.seek(offset)
            data = f.read()
            next_offset = f.tell()
            return data.decode("utf-8", errors="replace"), next_offset

    text, next_offset = await asyncio.to_thread(_read_log)
    return Response(
        content=text,
        media_type="text/plain; charset=utf-8",
        headers={"X-Next-Offset": str(next_offset)},
    )


async def _resolve_output(
    run_id: str, node_id: str, name: str, state: ServerState
) -> ResultValue | JSONResponse:
    if not RUNTIME_NODE_ID_PATTERN.fullmatch(node_id):
        return error_response(
            400,
            "invalid_node_id",
            f"Node ID {node_id!r} is invalid: must match {RUNTIME_NODE_ID_PATTERN.pattern}",
        )

    if not _PORT_NAME_RE.fullmatch(name):
        return error_response(
            400,
            "invalid_output_name",
            f"Output port name {name!r} is invalid: must match {_PORT_NAME_RE.pattern}",
        )

    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    node_dir = state.store.node_dir(resolved_id, node_id).resolve()
    try:
        node_dir.relative_to(state.store.run_dir(resolved_id).resolve())
    except ValueError:
        return error_response(
            400,
            "invalid_node_id",
            "Node path must stay inside the run directory",
        )

    raw_bytes = await asyncio.to_thread(
        state.store.read_node_manifest, resolved_id, node_id, "result.json"
    )
    if raw_bytes is None:
        return error_response(
            404,
            "output_not_found",
            f"No outputs found for node '{node_id}' in run {resolved_id!r}",
        )

    try:
        manifest = ResultManifest.from_json(raw_bytes)
    except Exception as exc:
        return error_response(500, "result_parse_error", str(exc))

    if name not in manifest.outputs:
        return error_response(
            404,
            "output_not_found",
            f"Output '{name}' not found for node '{node_id}'",
        )

    return manifest.outputs[name]


def _resolve_blob(blob_store: BlobStore, sha256: str) -> Path | JSONResponse:
    if not _SHA256_RE.fullmatch(sha256):
        return error_response(400, "invalid_blob_digest", "Artifact has an invalid SHA-256 digest")
    blob_path = blob_store.blob_path(sha256.lower())
    if not blob_path.is_file():
        return error_response(404, "blob_not_found", f"Blob {sha256} not found in store")
    return blob_path


def _resolve_entry(output: ResultValue, entry_path: str) -> DirectoryEntry | JSONResponse:
    try:
        validate_relative_path(entry_path, field_name="path", context="Directory entry")
        if "\x00" in entry_path:
            raise ProtocolError("Directory entry path contains a null byte")
    except ProtocolError as exc:
        return error_response(400, "invalid_directory_entry", str(exc))
    if not isinstance(output, ResultDirectoryValue):
        return error_response(400, "not_a_directory", "Output is not a directory")
    entry = next((item for item in output.entries if item.path == entry_path), None)
    if entry is None:
        return error_response(404, "entry_not_found", f"Directory entry {entry_path!r} not found")
    return entry


def _file_response(
    path: Path,
    filename: str,
    media_type: str | None,
    *,
    download: bool,
    render_html: bool = False,
) -> FileResponse:
    media = artifact_media_type(filename, media_type)
    kind = artifact_preview_kind(media)
    headers = {"X-Content-Type-Options": "nosniff"}
    if media == "text/html":
        served_media = "text/html" if render_html else "text/plain"
        if render_html:
            headers["Content-Security-Policy"] = f"{_REPORT_CSP}; frame-ancestors 'none'"
            headers["Cross-Origin-Opener-Policy"] = "same-origin"
            headers["Referrer-Policy"] = "no-referrer"
    elif media == "image/svg+xml":
        served_media = media
        headers["Content-Security-Policy"] = (
            "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        )
    elif kind in BROWSER_MEDIA_KINDS or kind in {"csv", "tsv", "json", "markdown"}:
        served_media = media
    elif kind == "text":
        served_media = "text/plain"
    else:
        served_media = media
        download = True
        if media == "application/octet-stream":
            inferred, encoding = _DOWNLOAD_MIMES.guess_type(filename, strict=False)
            if inferred and not encoding:
                served_media = inferred
    headers["X-Artifact-Media-Type"] = media
    return FileResponse(
        path,
        headers=headers,
        media_type=served_media,
        filename=filename,
        content_disposition_type="attachment" if download else "inline",
    )


@router.get("/runs/{run_id}/nodes/{node_id}/outputs/{name}/entries/{entry_path:path}")
@router.head(
    "/runs/{run_id}/nodes/{node_id}/outputs/{name}/entries/{entry_path:path}",
    include_in_schema=False,
)
async def get_output_entry(
    run_id: str,
    node_id: str,
    name: str,
    entry_path: str,
    state: ServerStateDep,
    download: bool = Query(default=False),
) -> Response:
    """Fetch a directory entry from the content-addressed store."""
    output = await _resolve_output(run_id, node_id, name, state)
    if isinstance(output, JSONResponse):
        return output
    entry = _resolve_entry(output, entry_path)
    if isinstance(entry, JSONResponse):
        return entry
    blob = _resolve_blob(BlobStore.from_workspace(state.workspace_root), entry.sha256)
    if isinstance(blob, JSONResponse):
        return blob
    filename = entry.path.rsplit("/", 1)[-1]
    return _file_response(blob, filename, None, download=download)


async def _resolve_artifact_file(
    run_id: str, node_id: str, name: str, state: ServerState, entry: str | None
) -> tuple[Path, str, str] | JSONResponse:
    output = await _resolve_output(run_id, node_id, name, state)
    if isinstance(output, JSONResponse):
        return output
    file: ResultFileValue | DirectoryEntry | JSONResponse
    if entry is not None:
        file = _resolve_entry(output, entry)
    elif isinstance(output, ResultFileValue):
        file = output
    else:
        return error_response(400, "not_a_file", "Select a file output or a directory entry")
    if isinstance(file, JSONResponse):
        return file
    blob = _resolve_blob(BlobStore.from_workspace(state.workspace_root), file.sha256)
    if isinstance(blob, JSONResponse):
        return blob
    if isinstance(file, DirectoryEntry):
        filename = file.path.rsplit("/", 1)[-1]
        return blob, filename, artifact_media_type(filename, None)
    return blob, file.filename, artifact_media_type(file.filename, file.media)


@router.get("/runs/{run_id}/nodes/{node_id}/outputs/{name}/raw")
@router.head("/runs/{run_id}/nodes/{node_id}/outputs/{name}/raw", include_in_schema=False)
async def get_raw_output(
    run_id: str,
    node_id: str,
    name: str,
    state: ServerStateDep,
    entry: str | None = None,
) -> Response:
    """Serve the original file directly as a standalone browser document."""
    result = await _resolve_artifact_file(run_id, node_id, name, state, entry)
    if isinstance(result, JSONResponse):
        return result
    blob, filename, media = result
    return _file_response(blob, filename, media, download=False, render_html=True)


@router.get("/runs/{run_id}/nodes/{node_id}/outputs/{name}/view")
async def view_node_output(
    run_id: str,
    node_id: str,
    name: str,
    request: Request,
    state: ServerStateDep,
    entry: str | None = None,
) -> Response:
    """Open a file in the browser or the PLynx artifact viewer."""
    result = await _resolve_artifact_file(run_id, node_id, name, state, entry)
    if isinstance(result, JSONResponse):
        return result
    blob, filename, media = result
    if artifact_preview_kind(media) in BROWSER_MEDIA_KINDS:
        return _file_response(blob, filename, media, download=False)

    view_path = quote(request.scope["path"], safe="/")
    output_path = view_path.removesuffix("/view")
    entry_query = "?" + urlencode({"entry": entry}) if entry is not None else ""
    authority = request.url.netloc
    # CSP path sources require a hostname or IPv4 address. Keep the app viewer on IPv6.
    if (
        media == "text/html"
        and request.headers.get("sec-fetch-dest") == "document"
        and _CSP_AUTHORITY_RE.fullmatch(authority)
        and request.url.scheme in {"http", "https"}
    ):
        report_path = f"{view_path}/report"
        frame_source = f"{request.url.scheme}://{authority}{report_path}"
        original = output_path if entry is None else f"{output_path}/entries/{quote(entry)}"
        return HTMLResponse(
            f"""<!doctype html>
<html lang="en">
<meta charset="utf-8">
<title>{escape(filename)} · PLynx</title>
<style>
  html {{ color-scheme: light dark; font: 14px system-ui, sans-serif; }}
  body {{ margin: 0; height: 100dvh; display: grid; grid-template-rows: auto minmax(0, 1fr); }}
  nav {{ display: flex; gap: 1rem; justify-content: flex-end; padding: .6rem 1rem; }}
  iframe {{ display: block; width: 100%; height: 100%; border: 0; background: white; }}
</style>
<nav aria-label="Artifact actions">
  <a href="{escape(original)}">View source</a>
  <a href="{escape(original)}?download=1" download>Download</a>
</nav>
<iframe title="Interactive HTML report" src="{escape(report_path + entry_query)}"
  sandbox="allow-scripts" referrerpolicy="no-referrer"></iframe>
</html>""",
            headers={
                "Cache-Control": "no-store",
                "Content-Security-Policy": (
                    f"default-src 'none'; frame-src {frame_source}; style-src 'unsafe-inline'; "
                    "base-uri 'none'; frame-ancestors 'none'"
                ),
                "Referrer-Policy": "no-referrer",
                "Vary": "Sec-Fetch-Dest",
                "X-Content-Type-Options": "nosniff",
            },
        )

    params = {"artifact": output_path}
    if entry is not None:
        params["entry"] = entry
    return RedirectResponse(f"/?{urlencode(params)}", headers={"Cache-Control": "no-store"})


@router.get("/runs/{run_id}/nodes/{node_id}/outputs/{name}/view/report")
async def stream_output_report(
    run_id: str,
    node_id: str,
    name: str,
    request: Request,
    state: ServerStateDep,
    entry: str | None = None,
) -> Response:
    """Stream original HTML bytes inside the report viewer's frame."""
    result = await _resolve_artifact_file(run_id, node_id, name, state, entry)
    if isinstance(result, JSONResponse):
        return result
    blob, filename, media = result
    if media != "text/html":
        return error_response(400, "not_an_html_report", "Select an HTML report.")

    headers = {
        "Cache-Control": "no-store",
        "Vary": "Sec-Fetch-Dest",
        "X-Content-Type-Options": "nosniff",
    }
    if request.headers.get("sec-fetch-dest") != "iframe":
        return FileResponse(
            blob,
            filename=filename,
            media_type="text/plain",
            headers=headers,
            content_disposition_type="inline",
        )

    headers["Content-Security-Policy"] = f"{_REPORT_CSP}; frame-ancestors 'self'"
    headers["Referrer-Policy"] = "no-referrer"
    return FileResponse(blob, media_type="text/html", headers=headers)


@router.get("/runs/{run_id}/nodes/{node_id}/outputs/{name}")
@router.head("/runs/{run_id}/nodes/{node_id}/outputs/{name}", include_in_schema=False)
async def get_node_output(
    run_id: str,
    node_id: str,
    name: str,
    state: ServerStateDep,
    download: bool = Query(default=False),
) -> Response:
    """Download or fetch an output artifact from a node."""
    output_val = await _resolve_output(run_id, node_id, name, state)
    if isinstance(output_val, JSONResponse):
        return output_val
    if isinstance(output_val, ResultFileValue):
        blob_path = _resolve_blob(BlobStore.from_workspace(state.workspace_root), output_val.sha256)
        if isinstance(blob_path, JSONResponse):
            return blob_path
        return _file_response(blob_path, output_val.filename, output_val.media, download=download)

    if isinstance(output_val, ResultDirectoryValue):
        if not download:
            return JSONResponse(content=output_val.to_dict())

        total_bytes = sum(entry.size_bytes for entry in output_val.entries)
        if total_bytes > MAX_DIRECTORY_ZIP_BYTES:
            return error_response(
                413,
                "directory_too_large",
                (
                    f"Directory output '{name}' is {total_bytes} bytes, "
                    "exceeding the 200 MiB .zip download limit"
                ),
            )

        blob_store = BlobStore.from_workspace(state.workspace_root)
        resolved_entries: list[tuple[str, Path]] = []
        for entry in sorted(output_val.entries, key=lambda e: e.path):
            try:
                clean_path = validate_relative_path(
                    entry.path,
                    field_name="path",
                    context=f"Directory output '{name}'",
                )
            except ProtocolError as exc:
                return error_response(400, "invalid_directory_entry", str(exc))
            blob_path = _resolve_blob(blob_store, entry.sha256)
            if isinstance(blob_path, JSONResponse):
                return blob_path
            resolved_entries.append((clean_path, blob_path))

        def _assemble_directory_zip() -> Path:
            fd, raw_tmp = tempfile.mkstemp(prefix=f".plynx-dir-{name}-", suffix=".zip")
            os.close(fd)
            tmp_path = Path(raw_tmp)
            try:
                with zipfile.ZipFile(tmp_path, mode="w", compression=zipfile.ZIP_STORED) as zf:
                    for rel_path, entry_blob_path in resolved_entries:
                        zinfo = zipfile.ZipInfo(
                            filename=rel_path,
                            date_time=_ZIP_DEFAULT_DATE_TIME,
                        )
                        zinfo.create_system = 3
                        zinfo.compress_type = zipfile.ZIP_STORED
                        zinfo.external_attr = _ZIP_REGULAR_FILE_ATTR
                        with entry_blob_path.open("rb") as src, zf.open(zinfo, "w") as dst:
                            shutil.copyfileobj(src, dst, length=65536)
            except BaseException:
                _safe_unlink(tmp_path)
                raise
            return tmp_path

        try:
            tmp_zip_path = await asyncio.to_thread(_assemble_directory_zip)
        except FileNotFoundError as exc:
            return error_response(404, "blob_not_found", str(exc))

        return FileResponse(
            tmp_zip_path,
            media_type="application/zip",
            filename=f"{name}.zip",
            content_disposition_type="attachment",
            background=BackgroundTask(_safe_unlink, tmp_zip_path),
        )

    return JSONResponse(content=output_val.to_dict())


@router.get("/runs/{run_id}/nodes/{node_id}/agent-turns", response_model=AgentTurnsResponse)
async def get_node_agent_turns(
    run_id: str,
    node_id: str,
    state: ServerStateDep,
) -> Any:
    """Return recorded ``agent_turns.json`` entries for ``node_id`` in ``run_id``."""
    if not RUNTIME_NODE_ID_PATTERN.match(node_id):
        return error_response(
            400,
            "invalid_node_id",
            f"Node ID {node_id!r} is invalid: must match {RUNTIME_NODE_ID_PATTERN.pattern}",
        )

    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    node_dir = state.store.node_dir(resolved_id, node_id).resolve()
    try:
        node_dir.relative_to(state.store.run_dir(resolved_id).resolve())
    except ValueError:
        return error_response(
            400,
            "invalid_node_id",
            "Node path must stay inside the run directory",
        )

    raw_bytes = await asyncio.to_thread(
        state.store.read_node_manifest, resolved_id, node_id, "agent_turns.json"
    )
    if raw_bytes is None:
        return AgentTurnsResponse(turns=[])

    try:
        manifest = AgentTurnsManifest.from_json(raw_bytes)
    except Exception as exc:
        return error_response(500, "agent_turns_parse_error", str(exc))

    return AgentTurnsResponse.model_validate(manifest.to_dict())


@router.get("/runs/{run_id}/stream")
async def stream_run_events(
    run_id: str,
    request: Request,
    state: ServerStateDep,
    follow: bool = False,
) -> Any:
    """Tail ``events.jsonl`` and log files for ``run_id`` as Server-Sent Events (SSE)."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    after_seq = _parse_last_event_id(request)
    parsed_log_offset: int | None = None
    raw_log_offset = request.query_params.get("log_offset")
    if raw_log_offset is not None:
        try:
            parsed_log_offset = max(int(raw_log_offset), 0)
        except ValueError:
            parsed_log_offset = None

    tailer = _LogTailer(
        resolved_id,
        state.store.run_dir(resolved_id) / "logs",
        after_seq=after_seq,
        initial_log_offset=parsed_log_offset,
    )
    return StreamingResponse(
        _stream_run_events_generator(
            state,
            resolved_id,
            request,
            after_seq=after_seq,
            tailer=tailer,
            follow=follow,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/runs/{run_id}/reviews/{occurrence_id}/grants",
    response_model=ArtifactGrantsResponse,
)
async def create_review_artifact_grants(
    run_id: str,
    occurrence_id: str,
    state: ServerStateDep,
    body: Annotated[CreateArtifactGrantsRequest | None, Body()] = None,
) -> Any:
    """Resolve a typed review occurrence's declared artifact handles to renewable read-only grants."""
    resolved_id, err = await state.resolve_run_id_or_error(run_id)
    if err is not None:
        return err
    assert resolved_id is not None

    typed = await asyncio.to_thread(state.store.get_typed_review, resolved_id, occurrence_id)
    if typed is None:
        return error_response(
            404,
            "review_not_found",
            f"Typed review occurrence {occurrence_id!r} not found in run {resolved_id!r}",
        )

    try:
        return await asyncio.to_thread(
            mint_review_artifact_grants,
            run_id=resolved_id,
            occurrence_id=occurrence_id,
            raw_sources=typed.get("sources"),
            secret=state.grant_secret,
            ttl_seconds=state.artifact_grant_ttl_seconds,
            requested_ports=body.ports if body is not None else None,
        )
    except UndeclaredArtifactPortError as exc:
        return error_response(403, "artifact_not_declared", str(exc))
    except ReviewFileChanged as exc:
        return error_response(409, "artifact_changed", str(exc))
    except OSError:
        return error_response(404, "artifact_not_found", "The review source file is unavailable")


def _grant_error(status_code: int, code: str, message: str) -> JSONResponse:
    return error_response(status_code, code, message, headers=dict(GRANT_CORS_HEADERS))


def _apply_grant_headers(response: Response) -> Response:
    for header_name, header_val in GRANT_CORS_HEADERS.items():
        response.headers[header_name] = header_val
    return response


async def _load_granted_source(
    token: str,
    expected_kinds: tuple[str, ...],
    wrong_kind_code: str,
    wrong_kind_message: str,
    state: ServerState,
) -> tuple[dict[str, Any], dict[str, Any]] | JSONResponse:
    """Verify a grant token and return ``(payload, raw_source_descriptor)`` or an error."""
    try:
        payload = verify_artifact_grant(token, state.grant_secret)
    except ExpiredArtifactGrantError as exc:
        return _grant_error(403, "grant_expired", str(exc))
    except InvalidArtifactGrantError as exc:
        return _grant_error(403, "invalid_grant", str(exc))

    if payload.get("k") not in expected_kinds:
        return _grant_error(400, wrong_kind_code, wrong_kind_message)

    run_id = payload.get("run")
    occurrence_id = payload.get("occ")
    port = payload.get("port")
    if (
        not isinstance(run_id, str)
        or not isinstance(occurrence_id, str)
        or not isinstance(port, str)
    ):
        return _grant_error(403, "invalid_grant", "Artifact grant metadata is incomplete")

    typed = await asyncio.to_thread(state.store.get_typed_review, run_id, occurrence_id)
    raw_sources = typed.get("sources") if isinstance(typed, dict) else None
    raw_desc = raw_sources.get(port) if isinstance(raw_sources, dict) else None
    if not isinstance(raw_desc, dict):
        return _grant_error(404, "artifact_not_found", "Review artifact is no longer available")
    return payload, raw_desc


def _serve_granted_blob(
    state: ServerState,
    sha256: str,
    filename: str,
    media: str | None,
) -> Response:
    blob = _resolve_blob(BlobStore.from_workspace(state.workspace_root), sha256)
    if isinstance(blob, JSONResponse):
        return _apply_grant_headers(blob)
    return _apply_grant_headers(
        _file_response(blob, filename, media, download=False, render_html=False)
    )


@router.get("/artifact-grants/{token}")
@router.head("/artifact-grants/{token}", include_in_schema=False)
async def get_granted_artifact_file(
    token: str, state: ServerStateDep, request: Request
) -> Response:
    """Serve a granted review file artifact read-only with HEAD and byte-range support."""
    loaded = await _load_granted_source(
        token, ("file", "file_uri"), "not_a_file", "Artifact grant does not refer to a file", state
    )
    if isinstance(loaded, JSONResponse):
        return loaded
    payload, raw_desc = loaded
    if payload["k"] == "file_uri":
        if raw_desc.get("kind") != "file_uri":
            return _grant_error(403, "invalid_grant", "Artifact grant does not match review")
        try:
            source = ReviewFileUri.model_validate(raw_desc)
            response = await asyncio.to_thread(
                serve_review_file_uri,
                source,
                _file_response(source.path, source.filename, source.media, download=False),
                request.method,
                request.headers.get("range"),
                request.headers.get("if-range"),
            )
            return _apply_grant_headers(response)
        except ReviewFileChanged as exc:
            return _grant_error(409, "artifact_changed", str(exc))
        except OSError:
            return _grant_error(404, "artifact_not_found", "The review source file is unavailable")
    sha256 = payload.get("sha")
    filename = payload.get("fn")
    media = payload.get("mt")
    if not isinstance(sha256, str) or not isinstance(filename, str):
        return _grant_error(403, "invalid_grant", "Artifact grant metadata is incomplete")
    try:
        file_ref = InputFileValue.from_dict(raw_desc)
    except ProtocolError:
        return _grant_error(404, "artifact_not_found", "Review artifact descriptor is invalid")
    if file_ref.sha256 != sha256:
        return _grant_error(403, "invalid_grant", "Artifact grant digest does not match review")
    return _serve_granted_blob(state, sha256, filename, media if isinstance(media, str) else None)


@router.get("/artifact-grants/{token}/entries/{entry_path:path}")
@router.head("/artifact-grants/{token}/entries/{entry_path:path}", include_in_schema=False)
async def get_granted_artifact_directory_entry(
    token: str,
    entry_path: str,
    state: ServerStateDep,
) -> Response:
    """Serve a granted review directory entry read-only with HEAD and byte-range support."""
    loaded = await _load_granted_source(
        token, ("dir",), "not_a_directory", "Artifact grant does not refer to a directory", state
    )
    if isinstance(loaded, JSONResponse):
        return loaded
    payload, raw_desc = loaded
    try:
        validate_relative_path(entry_path, field_name="path", context="Directory entry")
        if "\x00" in entry_path:
            raise ProtocolError("Directory entry path contains a null byte")
    except ProtocolError as exc:
        return _grant_error(400, "invalid_directory_entry", str(exc))
    tree_sha256 = payload.get("tree")
    if not isinstance(tree_sha256, str):
        return _grant_error(403, "invalid_grant", "Artifact grant metadata is incomplete")
    try:
        dir_ref = InputDirectoryValue.from_dict(raw_desc)
    except ProtocolError:
        return _grant_error(404, "artifact_not_found", "Review artifact descriptor is invalid")
    if dir_ref.tree_sha256 != tree_sha256:
        return _grant_error(403, "invalid_grant", "Artifact grant digest does not match review")
    matched = next((item for item in (dir_ref.entries or []) if item.path == entry_path), None)
    if matched is None:
        return _grant_error(
            404,
            "entry_not_found",
            f"Directory entry {entry_path!r} not found in declared artifact",
        )
    return _serve_granted_blob(state, matched.sha256, matched.path.rsplit("/", 1)[-1], None)
