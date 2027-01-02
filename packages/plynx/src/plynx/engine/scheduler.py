"""DAG workflow scheduler using ``graphlib.TopologicalSorter`` and ``asyncio``."""

from __future__ import annotations

import asyncio
import contextlib
import graphlib
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
from collections.abc import Awaitable, Callable, Coroutine, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from io import StringIO
from pathlib import Path
from typing import Any, TypeVar

from plynx_sdk.agent import load_agent_turns
from plynx_sdk.protocol import (
    ITEMS_CONTEXT_ENV,
    ITEMS_DIR_ENV,
    ITEMS_DIRNAME,
    ITEMS_OWNER_FILENAME,
    PROGRESS_FILENAME,
    AgentProvider,
    CheckpointAnswer,
    CheckpointManifest,
    CheckpointQuestion,
    CombinedLogSource,
    GraphEditPolicy,
    GraphPatchPayload,
    InputFileValue,
    InputsManifest,
    OutputsManifest,
    OutputValue,
    ProtocolError,
    ResultFileValue,
    ResultManifest,
    ResultValue,
    ScalarValue,
    SideEffect,
    ValidatorMode,
    validate_batch_answers,
)
from plynx_sdk.saved_items import read_json_object
from pydantic import ValidationError
from ruamel.yaml import YAML

from plynx.api_models import (
    CheckpointQuestionState,
    CheckpointResolvedData,
    CheckpointState,
    EventType,
    GraphPatchModel,
    InputPortSpec,
    InputReviewMode,
    InputSource,
    NodeCheckpointData,
    NodeResetDetail,
    NodeStatus,
    NodeStatusData,
    OpEntry,
    RunState,
    RunStatus,
    RunStatusData,
    StageApprovalData,
    StageGateKind,
    StageGateState,
    StageGateStatus,
    StageInputField,
    StageResolvedData,
    is_batch_checkpoint,
)
from plynx.cas import (
    BlobStore,
    compute_cache_key,
    compute_cache_key_raw,
    compute_inputs_hash,
    compute_items_hash,
    compute_params_hash,
    delete_abandoned_items,
    delete_finished_items,
    enforce_cache_budget,
    ingest_outputs,
    items_hash_parts,
    materialize_inputs,
    resolve_own_agent_config,
    safe_rmtree,
    write_result_manifest,
)
from plynx.cas.cache_key import SourceHashCache
from plynx.config import load_workspace_config, resolve_max_injected_nodes
from plynx.engine.executor import ExecutionRequest, Executor, NodeResult
from plynx.engine.runner import append_node_log_line
from plynx.engine.typed_reviews import ReviewChanged, freeze_review, revision
from plynx.registry import OpRegistry, PackRegistry, summarize_op_description
from plynx.store.event_log import EventLog
from plynx.store.node_reset import ResetApplication
from plynx.store.run_store import (
    PATCH_APPROVAL_OPTIONS,
    PatchApplication,
    RunNotFoundError,
    RunOwnershipError,
    RunStore,
    StoreError,
    atomic_write_text,
    generate_run_id,
    is_patch_approval_options,
)
from plynx.store.saved_items import IN_USE
from plynx.workflow.models import (
    NodeRef,
    NodeSpec,
    StageValidatorSpec,
    Workflow,
    execution_node_ids,
    is_stage_validator_node_id,
    parse_workflow_yaml,
    stage_validator_node_id,
)
from plynx.workflow.mutation import (
    SnapshotMutationResult,
    compute_ancestors,
    prepare_and_validate_patch,
    validate_snapshot_mutation,
)
from plynx.workflow.stage_inputs import (
    StageInputError,
    launch_inputs,
    needs_value,
    resolve_stage_inputs,
)
from plynx.workflow.validator import get_stage_fields

CheckpointCallback = Callable[[str, str, CheckpointManifest], Awaitable[str | None] | str | None]
StageApprovalCallback = Callable[[str, str], Awaitable[bool] | bool]
StageInputsCallback = Callable[
    [str, str, list[StageInputField]],
    Awaitable[dict[str, Any] | None] | dict[str, Any] | None,
]
NodeStatusCallback = Callable[[str, NodeStatus, int], None]

_LOG_TAIL_MAX_LINES = 100
_PREVIEW_TEXT_MAX_BYTES = 2048
_TEXT_MEDIA_PREFIXES = ("text/", "application/json", "application/yaml")
_T = TypeVar("_T")


async def _await_finalizer(work: Coroutine[Any, Any, _T]) -> _T:
    """Keep the claim until the worker finishes, even if its caller is canceled."""
    task = asyncio.create_task(work)
    try:
        return await asyncio.shield(task)
    finally:
        while not task.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(task)


def _encode_answer(cp: CheckpointManifest, candidate: CheckpointAnswer) -> str | None:
    """Return the stored (string / JSON) form of ``candidate``, or ``None`` if it does not fit."""
    if cp.typed is not None:
        return candidate if isinstance(candidate, str) else json.dumps(candidate)
    if cp.is_batch:
        if not isinstance(candidate, dict):
            return None
        try:
            normalized = validate_batch_answers(cp.questions, candidate)
        except ProtocolError:
            return None
        return json.dumps(normalized, ensure_ascii=False)
    return candidate if isinstance(candidate, str) else None


def _read_log_tail(log_path: Path, max_lines: int = _LOG_TAIL_MAX_LINES) -> list[str]:
    if not log_path.is_file():
        return []
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    lines = text.splitlines()
    return lines[-max_lines:]


def _compact_stage_context_input_port(port: InputPortSpec) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": port.name,
        "type": port.type,
        "media": port.media,
        "required": port.required,
    }
    if port.nullable:
        data["nullable"] = True
    if port.options is not None:
        data["options"] = list(port.options)
    if port.min is not None:
        data["min"] = port.min
    if port.max is not None:
        data["max"] = port.max
    if port.step is not None:
        data["step"] = port.step
    return data


def _compact_stage_context_op(op: OpEntry) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "id": op.id,
        "pack": op.pack,
        "category": op.category,
        "side_effects": op.side_effects.value,
        "allow_extra_inputs": op.allow_extra_inputs,
        "inputs": [_compact_stage_context_input_port(p) for p in op.inputs],
        "outputs": [{"name": p.name, "type": p.type, "media": p.media} for p in op.outputs],
        "summary": summarize_op_description(op.description),
    }
    if op.agent_role is not None:
        entry["agent_role"] = op.agent_role
    return entry


@dataclass
class SchedulerOptions:
    """Options controlling a single workflow scheduler invocation."""

    input_review_mode: InputReviewMode = "missing"
    concurrency: int | None = None
    run_inputs: dict[str, Any] = field(default_factory=dict)
    answers: dict[str, CheckpointAnswer] = field(default_factory=dict)
    non_interactive: bool = False
    # CLI resume skips lookup on ordinary runs and uses the reset policy after a reset.
    # Resolve None from the run's decision history under the resume claim.
    no_cache: bool | None = False
    agent_provider: AgentProvider | str | None = None
    agent_model: str | None = None
    max_injected_nodes: int | None = None
    poll_interval: float = 0.2
    cancel_event: asyncio.Event | None = None
    checkpoint_callback: CheckpointCallback | None = None
    stage_approval_callback: StageApprovalCallback | None = None
    stage_inputs_callback: StageInputsCallback | None = None
    on_node_status: NodeStatusCallback | None = None
    title: str | None = None


@dataclass
class _PendingGraphPatch:
    """Queued dynamic graph patch awaiting worker quiescence, validation, and confirmation."""

    node_id: str
    node_dir: Path
    attempt: int
    result: NodeResult
    cache_key: str
    is_cacheable: bool
    patch: GraphPatchPayload
    policy: GraphEditPolicy
    existing_checkpoint: CheckpointState | None = None


class _RunExecution:
    """Explicit per-run execution state and orchestration for ``Scheduler.run()``."""

    def __init__(
        self,
        scheduler: Scheduler,
        workflow: Workflow,
        active_run_id: str,
        concurrency: int,
        opts: SchedulerOptions,
        owner_token: str | None,
    ) -> None:
        self.scheduler = scheduler
        self.store = scheduler.store
        self.workflow = workflow
        self.active_run_id = active_run_id
        self.owner_token = owner_token
        self.opts = opts
        self.event_log: EventLog = self.store.event_log(active_run_id)
        self.source_hash_cache = SourceHashCache()
        self.resolved_answers: dict[str, CheckpointAnswer] = dict(opts.answers)
        self.current_run_status = RunStatus.RUNNING
        self.run_status_lock = asyncio.Lock()
        self.pending_titles: dict[str, str] = {}

        self.node_ids: list[str] = []
        self.node_statuses: dict[str, NodeStatus] = {}
        self.node_attempts: dict[str, int] = {}
        self.node_warnings: dict[str, list[str]] = {}
        self.node_cache_hits: dict[str, bool] = {}
        self.node_errors: dict[str, str | None] = {}
        self.completed_outputs: dict[str, dict[str, ResultValue | OutputValue]] = {}
        self.precompleted_nodes: set[str] = set()
        self.superseded_nodes: set[str] = set()
        self.resuming_waiting_nodes: dict[str, CheckpointState] = {}
        self.validator_handled_nodes: dict[str, set[str]] = {}

        self.stage_order: list[str] = []
        self.stage_index: dict[str, int] = {}
        self.stage_regular_nodes: dict[str, list[str]] = {}
        self.stage_nodes: dict[str, list[str]] = {}
        self.validator_specs: dict[str, StageValidatorSpec] = {}
        self.validator_stage_by_nid: dict[str, str] = {}
        self.dep_graph: dict[str, set[str]] = {}
        self.sorter: graphlib.TopologicalSorter[str] = graphlib.TopologicalSorter()

        self._rebuild_dag_topology(workflow)

        ws_cfg = load_workspace_config(scheduler.store.workspace_root)
        raw_cli_max = (
            opts.max_injected_nodes
            if opts.max_injected_nodes is not None
            else opts.run_inputs.get("__max_injected_nodes__")
        )
        parsed_cli_max = (
            int(raw_cli_max)
            if isinstance(raw_cli_max, int) and not isinstance(raw_cli_max, bool)
            else None
        )
        self.max_injected_nodes = resolve_max_injected_nodes(
            workspace_config=ws_cfg,
            workflow_max=workflow.effective_max_injected_nodes(),
            cli_max=parsed_cli_max,
        )
        self.baseline_node_ids = self._load_baseline_node_ids()

        self.semaphore = asyncio.Semaphore(concurrency)
        self.agent_semaphore = asyncio.Semaphore(max(ws_cfg.agent_concurrency, 1))
        self.running_tasks: dict[asyncio.Task[tuple[str, bool]], str] = {}
        self.gate_tasks: dict[
            asyncio.Task[tuple[str, StageGateKind, bool]],
            tuple[str, StageGateKind],
        ] = {}
        self.patch_application_failed = False
        self.pending_patches: dict[str, _PendingGraphPatch] = {}
        self.runnable_nodes: set[str] = set()
        self.waiting_nodes: set[str] = set()
        self.waiting_gates: set[tuple[str, StageGateKind]] = set()
        self.bypass_cache: set[str] = set()
        self.start_over: set[str] = set()
        self.is_new_run = False
        self.reset_fields: dict[str, set[str]] = {}
        self.opened_input_gates: set[str] = set()
        self.approved_input_gates: set[str] = set()
        self.opened_approval_gates: set[str] = set()
        self.approved_approval_gates: set[str] = set()
        self.emitted_occurrences: set[tuple[EventType, str]] = set()

        self.cancel_event = opts.cancel_event if opts.cancel_event is not None else asyncio.Event()
        self.poll_sleep = max(opts.poll_interval, 0.005)
        self.pending_discard: list[str] = []
        self.deferred_ready: list[str] = []

    def _load_baseline_node_ids(self) -> set[str]:
        base_file = self.store.run_dir(self.active_run_id) / ".workflow.baseline.yaml"
        if base_file.is_file():
            try:
                base_wf = parse_workflow_yaml(base_file.read_bytes())
                return set(base_wf.nodes.keys())
            except Exception:
                pass
        return {
            nid
            for nid, spec in self.workflow.nodes.items()
            if not (spec.meta is not None and spec.meta.injected_by)
        }

    def _rebuild_dag_topology(self, workflow: Workflow) -> None:
        self.workflow = workflow
        self.stage_fields = {
            stage.stage_id: stage.inputs
            for stage in get_stage_fields(workflow, self.scheduler.registry)
        }
        self.stage_order = list(workflow.stages.keys())
        self.stage_index = {sid: idx for idx, sid in enumerate(self.stage_order)}
        self.stage_regular_nodes = {sid: [] for sid in self.stage_order}
        for nid, spec in workflow.nodes.items():
            self.stage_regular_nodes.setdefault(spec.stage, []).append(nid)
            if spec.meta is not None and spec.meta.superseded_by:
                self.superseded_nodes.add(nid)

        self.validator_specs = {}
        self.validator_stage_by_nid = {}
        self.stage_nodes = {
            sid: list(self.stage_regular_nodes.get(sid, [])) for sid in self.stage_order
        }
        for sid, stage in workflow.stages.items():
            if stage.validator is not None:
                val_nid = stage_validator_node_id(sid)
                self.validator_specs[val_nid] = stage.validator
                self.validator_stage_by_nid[val_nid] = sid
                self.stage_nodes.setdefault(sid, []).append(val_nid)

        self.node_ids = execution_node_ids(workflow)
        for nid in self.node_ids:
            self.node_attempts.setdefault(nid, 0)

        self.dep_graph = {nid: set() for nid in self.node_ids}
        for nid, spec in workflow.nodes.items():
            for val in spec.inputs.values():
                if isinstance(val, NodeRef) and val.from_node in workflow.nodes:
                    self.dep_graph[nid].add(val.from_node)
            s_idx = self.stage_index[spec.stage]
            for earlier_sid in self.stage_order[:s_idx]:
                if workflow.stages[earlier_sid].validator is not None:
                    self.dep_graph[nid].add(stage_validator_node_id(earlier_sid))

        for val_nid, sid in self.validator_stage_by_nid.items():
            val_spec = self.validator_specs[val_nid]
            self.dep_graph[val_nid].update(self.stage_regular_nodes.get(sid, []))
            for val in val_spec.inputs.values():
                if isinstance(val, NodeRef) and val.from_node in workflow.nodes:
                    self.dep_graph[val_nid].add(val.from_node)
            s_idx = self.stage_index[sid]
            for earlier_sid in self.stage_order[:s_idx]:
                if workflow.stages[earlier_sid].validator is not None:
                    self.dep_graph[val_nid].add(stage_validator_node_id(earlier_sid))

        self.sorter = graphlib.TopologicalSorter(self.dep_graph)
        self.sorter.prepare()

    def _spec_for_node(self, nid: str) -> NodeSpec:
        if nid in self.workflow.nodes:
            return self.workflow.nodes[nid]
        val_spec = self.validator_specs[nid]
        sid = self.validator_stage_by_nid[nid]
        return NodeSpec(
            op=val_spec.op,
            title=f"Stage Validator ({sid})",
            stage=sid,
            allow_graph_edits=val_spec.allow_graph_edits,
            inputs=dict(val_spec.inputs),
        )

    def _effective_graph_edit_policy(self, nid: str, spec: NodeSpec) -> GraphEditPolicy:
        if nid in self.validator_specs:
            return self.validator_specs[nid].allow_graph_edits
        if spec.allow_graph_edits is not None:
            return spec.allow_graph_edits
        op_entry = self.scheduler.registry.get(spec.op)
        if op_entry is not None and op_entry.allow_graph_edits is not None:
            return op_entry.allow_graph_edits
        return GraphEditPolicy.FORBIDDEN

    async def execute(
        self, *, resume: bool, existing_state: RunState | None
    ) -> tuple[RunStatus, str | None]:
        """Run the workflow and determine its final status and error."""
        self.is_new_run = not resume
        await asyncio.to_thread(
            self.event_log.append,
            "run_status",
            RunStatusData(run_id=self.active_run_id, status=RunStatus.RUNNING),
        )
        await self._init_nodes_state(resume=resume, existing_state=existing_state)
        if existing_state is not None:
            self.bypass_cache, self.reset_fields = await asyncio.to_thread(
                self.store.reset_execution_state, self.active_run_id
            )
            self.start_over = await asyncio.to_thread(
                self.store.nodes_to_start_over, self.active_run_id
            )
            await self._restore_stage_gates()

        cancel_poller_task: asyncio.Task[None] = asyncio.create_task(self._poll_cancel_requested())
        try:
            await self._run_main_loop()
        finally:
            if not cancel_poller_task.done():
                cancel_poller_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_poller_task

        for done_nid in self.pending_discard:
            self.runnable_nodes.discard(done_nid)
        self.pending_discard.clear()

        return await self._final_status()

    async def _init_nodes_state(
        self,
        *,
        resume: bool,
        existing_state: RunState | None,
    ) -> None:
        if not (resume and existing_state is not None):
            for nid in self.node_ids:
                self.node_statuses[nid] = NodeStatus.PENDING
                await asyncio.to_thread(
                    self.event_log.append,
                    "node_status",
                    NodeStatusData(
                        run_id=self.active_run_id,
                        node_id=nid,
                        status=NodeStatus.PENDING,
                        cache_hit=False,
                        attempt=0,
                    ),
                )
                if self.opts.on_node_status is not None:
                    self.opts.on_node_status(nid, NodeStatus.PENDING, 0)
            return

        for val_id, sid in self.validator_stage_by_nid.items():
            cursor = self.store.node_dir(self.active_run_id, val_id) / "repair_replay.json"
            if cursor.is_file():
                self.validator_handled_nodes[sid] = set(json.loads(cursor.read_bytes())["handled"])

        prior_events = await asyncio.to_thread(self.event_log.read_after, 0)
        for ev in prior_events:
            if isinstance(
                ev.data,
                (NodeCheckpointData, CheckpointResolvedData, StageApprovalData, StageResolvedData),
            ):
                occurrence = ev.data.occurrence_id
                if occurrence is None and isinstance(
                    ev.data, (NodeCheckpointData, CheckpointResolvedData)
                ):
                    occurrence = f"{ev.data.node_id}.{ev.data.checkpoint_id}"
                if occurrence is not None:
                    self.emitted_occurrences.add((ev.type, occurrence))

        cps_by_node: dict[str, list[CheckpointState]] = {}
        for cp_state in existing_state.checkpoints:
            cps_by_node.setdefault(cp_state.node_id, []).append(cp_state)

        # An application can fail before the journal is writable. The confirmed proposal
        # and its checkpoint still identify the work waiting to be retried.
        waiting = {
            nid
            for nid, node in existing_state.nodes.items()
            if node.status == NodeStatus.WAITING_FOR_USER
        }
        for nid, checkpoints in cps_by_node.items():
            node = existing_state.nodes.get(nid)
            if (
                node
                and node.error
                and node.error.startswith("Patch application failed:")
                and is_patch_approval_options(checkpoints[-1].options)
                and (self.store.node_dir(self.active_run_id, nid) / "graph_patch.json").is_file()
            ):
                waiting.add(nid)

        for nid in self.node_ids:
            prev_node = existing_state.nodes.get(nid)
            if nid in self.superseded_nodes:
                if prev_node is not None:
                    self.node_statuses[nid] = prev_node.status
                    self.node_attempts[nid] = prev_node.attempt
                    self.node_errors[nid] = prev_node.error
                else:
                    self.node_statuses[nid] = NodeStatus.FAILED
                self.precompleted_nodes.add(nid)
                continue

            if prev_node is not None and prev_node.status == NodeStatus.SUCCESS:
                res_path = self.store.node_dir(self.active_run_id, nid) / "result.json"
                if res_path.is_file():
                    try:
                        raw_res = await asyncio.to_thread(res_path.read_bytes)
                        res_manifest = ResultManifest.from_json(raw_res)
                        self.completed_outputs[nid] = dict(res_manifest.outputs)
                        self.node_statuses[nid] = NodeStatus.SUCCESS
                        self.node_attempts[nid] = prev_node.attempt
                        self.node_cache_hits[nid] = prev_node.cache_hit
                        self.node_warnings[nid] = list(res_manifest.warnings or prev_node.warnings)
                        self.precompleted_nodes.add(nid)
                        continue
                    except Exception:
                        pass

            if prev_node is not None and nid in waiting:
                self.node_statuses[nid] = NodeStatus.WAITING_FOR_USER
                self.node_attempts[nid] = prev_node.attempt
                node_cps = cps_by_node.get(nid, [])
                open_cp = next((c for c in node_cps if c.answer is None), None)
                target_cp = open_cp or (node_cps[-1] if node_cps else None)
                if target_cp is not None:
                    self.resuming_waiting_nodes[nid] = target_cp
                continue

            if prev_node is not None and prev_node.status in (
                NodeStatus.FAILED,
                NodeStatus.CANCELED,
                NodeStatus.BLOCKED,
                NodeStatus.RUNNING,
                NodeStatus.BUILDING_ENVIRONMENT,
            ):
                # Keep failed stage nodes in FAILED state if their stage validator is WAITING_FOR_USER
                # on a repair patch confirmation!
                node_stage = self._spec_for_node(nid).stage
                val_nid = (
                    stage_validator_node_id(node_stage)
                    if self.workflow.stages[node_stage].validator is not None
                    else None
                )
                if (
                    prev_node.status in (NodeStatus.FAILED, NodeStatus.BLOCKED)
                    and val_nid is not None
                    and nid != val_nid
                    and val_nid in waiting
                ):
                    self.node_statuses[nid] = prev_node.status
                    self.node_attempts[nid] = prev_node.attempt
                    self.node_errors[nid] = prev_node.error
                    self.precompleted_nodes.add(nid)
                    continue

                self.node_attempts[nid] = prev_node.attempt
                self.node_statuses[nid] = NodeStatus.PENDING
                await asyncio.to_thread(self.store.reset_node_for_retry, self.active_run_id, nid)
                await asyncio.to_thread(
                    self.event_log.append,
                    "node_status",
                    NodeStatusData(
                        run_id=self.active_run_id,
                        node_id=nid,
                        status=NodeStatus.PENDING,
                        cache_hit=False,
                        attempt=prev_node.attempt,
                    ),
                )
                if self.opts.on_node_status is not None:
                    self.opts.on_node_status(nid, NodeStatus.PENDING, prev_node.attempt)
            else:
                self.node_statuses[nid] = NodeStatus.PENDING
                self.node_attempts[nid] = prev_node.attempt if prev_node is not None else 0

    async def _restore_stage_gates(self) -> None:
        all_db_gates = await asyncio.to_thread(self.store.list_stage_gates, self.active_run_id)
        for gate in all_db_gates:
            sid = gate.stage_id
            if sid not in self.workflow.stages:
                continue
            gate_key = (sid, gate.kind)
            if gate.status == StageGateStatus.APPROVED:
                await self._emit_stage_resolution(gate)
                if gate.kind == StageGateKind.INPUT and sid in self.reset_fields:
                    continue
                if gate.kind == StageGateKind.INPUT:
                    self.opened_input_gates.add(sid)
                    self.approved_input_gates.add(sid)
                else:
                    self.opened_approval_gates.add(sid)
                    self.approved_approval_gates.add(sid)
            else:
                await self._emit_occurrence(
                    "stage_approval",
                    StageApprovalData(
                        run_id=self.active_run_id,
                        stage_id=sid,
                        kind=gate.kind,
                        occurrence_id=gate.occurrence_id,
                        title=self.workflow.stages[sid].title or sid,
                        fields=gate.fields
                        or (
                            self._stage_review_fields(sid)
                            if gate.kind == StageGateKind.INPUT
                            else []
                        ),
                    ),
                )
                self.waiting_gates.add(gate_key)
                if gate.kind == StageGateKind.INPUT:
                    self.opened_input_gates.add(sid)
                else:
                    self.opened_approval_gates.add(sid)
                if not self.opts.non_interactive:
                    gtask = asyncio.create_task(self._wait_for_stage_gate(gate))
                    self.gate_tasks[gtask] = gate_key

    def _active_stage_nodes(self, sid: str) -> list[str]:
        return [n for n in self.stage_nodes.get(sid, []) if n not in self.superseded_nodes]

    def _stage_review_fields(self, sid: str) -> list[StageInputField]:
        fields = [f for f in self.stage_fields[sid] if f.node_id not in self.superseded_nodes]
        if sid in self.reset_fields:
            if "*" in self.reset_fields[sid]:
                return fields
            return [
                f
                for f in fields
                if f.ref in self.reset_fields[sid] or needs_value(f, self.opts.run_inputs)
            ]
        if self.opts.input_review_mode == "review" or any(
            needs_value(f, self.opts.run_inputs) for f in fields
        ):
            return fields
        return []

    def _has_unrepaired_earlier_stage_failure(self, nid: str) -> bool:
        node_stage = self._spec_for_node(nid).stage
        target_idx = self.stage_index[node_stage]
        for earlier_sid in self.stage_order[:target_idx]:
            if self.workflow.stages[earlier_sid].validator is None:
                continue
            for earlier_nid in self._active_stage_nodes(earlier_sid):
                if self.node_statuses.get(earlier_nid) in (
                    NodeStatus.FAILED,
                    NodeStatus.CANCELED,
                    NodeStatus.BLOCKED,
                ):
                    return True
        return False

    def _is_node_stage_gated(self, nid: str) -> bool:
        node_stage = self._spec_for_node(nid).stage
        target_idx = self.stage_index[node_stage]
        for earlier_sid in self.stage_order[:target_idx]:
            if (earlier_sid, StageGateKind.INPUT) in self.waiting_gates or (
                earlier_sid,
                StageGateKind.APPROVAL,
            ) in self.waiting_gates:
                return True
            if (
                self.workflow.stages[earlier_sid].require_approval
                and earlier_sid not in self.approved_approval_gates
            ):
                return True
            earlier_nodes = self._active_stage_nodes(earlier_sid)
            if not all(self.node_statuses.get(n) == NodeStatus.SUCCESS for n in earlier_nodes):
                return True
        if (node_stage, StageGateKind.INPUT) in self.waiting_gates:
            return True
        return bool(
            self._stage_review_fields(node_stage) and node_stage not in self.approved_input_gates
        )

    async def _poll_cancel_requested(self) -> None:
        while not self.cancel_event.is_set():
            if await asyncio.to_thread(self.store.is_cancel_requested, self.active_run_id):
                self.cancel_event.set()
                return
            await asyncio.sleep(self.poll_sleep)

    async def _sync_run_status(self) -> bool:
        if self.opts.non_interactive or self.cancel_event.is_set():
            return True
        async with self.run_status_lock:
            desired: RunStatus | None = None
            if not self.runnable_nodes and (self.waiting_nodes or self.waiting_gates):
                desired = RunStatus.WAITING_FOR_USER
            elif self.runnable_nodes and self.current_run_status == RunStatus.WAITING_FOR_USER:
                desired = RunStatus.RUNNING
            if desired is not None and desired != self.current_run_status:
                if desired == RunStatus.RUNNING:
                    if not await asyncio.to_thread(
                        self.store.continue_waiting_scheduler, self.active_run_id
                    ):
                        return False
                else:
                    await asyncio.to_thread(
                        self.store.update_run_status, self.active_run_id, desired
                    )
                self.current_run_status = desired
                await asyncio.to_thread(
                    self.event_log.append,
                    "run_status",
                    RunStatusData(run_id=self.active_run_id, status=desired),
                )

        return True

    async def _apply_run_title(self, nid: str, title: str | None) -> None:
        if title is None:
            return
        self.pending_titles[nid] = title
        # Let other nodes reporting in this event loop turn join the batch.
        await asyncio.sleep(0)
        async with self.run_status_lock:
            pending, self.pending_titles = self.pending_titles, {}
            for _, next_title in sorted(pending.items()):
                await asyncio.to_thread(
                    self.store.update_run_title_owned, self.active_run_id, next_title
                )

    async def _emit_node_status(
        self,
        nid: str,
        status: NodeStatus,
        *,
        attempt: int = 0,
        cache_hit: bool = False,
        cache_key: str | None = None,
        exit_code: int | None = None,
        error: str | None = None,
        warnings: Sequence[str] | None = None,
        started_at: float | None = None,
        finished_at: float | None = None,
    ) -> None:
        warnings_list = list(warnings) if warnings is not None else None
        await asyncio.to_thread(
            self.store.update_node_status,
            self.active_run_id,
            nid,
            status,
            cache_hit=cache_hit,
            cache_key=cache_key,
            attempt=attempt,
            exit_code=exit_code,
            error=error,
            warnings=warnings_list,
            started_at=started_at,
            finished_at=finished_at,
        )
        await asyncio.to_thread(
            self.event_log.append,
            "node_status",
            NodeStatusData(
                run_id=self.active_run_id,
                node_id=nid,
                status=status,
                cache_hit=cache_hit,
                attempt=attempt,
                exit_code=exit_code,
                error=error,
                warnings=warnings_list or [],
            ),
        )
        # Update in-memory status only after SQLite and events.jsonl are durably written
        # so concurrent tasks (e.g. stage gate opening) never observe a status before its event.
        self.node_statuses[nid] = status
        if status == NodeStatus.SUCCESS:
            self.bypass_cache.discard(nid)
        self.node_cache_hits[nid] = cache_hit
        self.node_errors[nid] = error
        if warnings_list is not None:
            self.node_warnings[nid] = list(warnings_list)
        elif status in (NodeStatus.PENDING, NodeStatus.RUNNING):
            self.node_warnings[nid] = []
        if self.opts.on_node_status is not None:
            self.opts.on_node_status(nid, status, attempt)

    async def _await_checkpoint_resolution(
        self,
        nid: str,
        cp: CheckpointManifest,
        *,
        already_passed: bool,
        saved: CheckpointState,
        attempt: int,
        graph_patch: GraphPatchModel | None = None,
    ) -> tuple[bool, bool]:
        """Wait for a checkpoint answer. Returns ``(answered, mark_done_if_not_answered)``."""
        occurrence_id = saved.occurrence_id
        await self._emit_occurrence(
            "node_checkpoint",
            NodeCheckpointData(
                run_id=self.active_run_id,
                node_id=nid,
                checkpoint_id=cp.checkpoint_id,
                occurrence_id=occurrence_id,
                question=saved.question,
                options=saved.options,
                allow_freeform=saved.allow_freeform,
                questions=saved.questions,
                graph_patch=graph_patch or saved.graph_patch,
                typed=saved.typed,
            ),
        )
        self.runnable_nodes.discard(nid)
        self.waiting_nodes.add(nid)
        await self._sync_run_status()

        answer = await self.scheduler._resolve_checkpoint_answer(
            self.active_run_id,
            nid,
            cp,
            self.opts,
            self.resolved_answers,
            already_passed=already_passed,
            occurrence_id=occurrence_id,
            cancel_event=self.cancel_event,
        )
        if answer is None:
            if self.cancel_event.is_set():
                self.waiting_nodes.discard(nid)
                await self._emit_node_status(
                    nid,
                    NodeStatus.CANCELED,
                    attempt=attempt,
                    error="canceled",
                    finished_at=time.time(),
                )
                return False, True
            return False, False

        await self._emit_occurrence(
            "checkpoint_resolved",
            CheckpointResolvedData(
                run_id=self.active_run_id,
                node_id=nid,
                checkpoint_id=cp.checkpoint_id,
                occurrence_id=occurrence_id,
            ),
        )
        self.resolved_answers[f"{nid}.{cp.checkpoint_id}"] = (
            json.loads(answer) if cp.is_batch or cp.typed else answer
        )
        self.waiting_nodes.discard(nid)
        self.runnable_nodes.add(nid)
        if not await self._sync_run_status():
            self.runnable_nodes.discard(nid)
            self.waiting_nodes.add(nid)
            return False, False
        return True, False

    async def _try_cache_hit(self, nid: str, node_dir: Path, cache_key: str) -> bool:
        cached_result = await asyncio.to_thread(self.scheduler._lookup_cache, cache_key)
        if cached_result is None:
            return False
        hit_manifest = ResultManifest(
            status="SUCCESS",
            cache_key=cache_key,
            cache_hit=True,
            started_at=cached_result.started_at,
            finished_at=cached_result.finished_at,
            outputs=cached_result.outputs,
            warnings=list(cached_result.warnings),
            run_title=cached_result.run_title,
        )
        await asyncio.to_thread(write_result_manifest, node_dir, hit_manifest)
        await self._apply_run_title(nid, hit_manifest.run_title)
        self.completed_outputs[nid] = dict(cached_result.outputs)
        await self._emit_node_status(
            nid,
            NodeStatus.SUCCESS,
            cache_hit=True,
            cache_key=cache_key,
            attempt=0,
            warnings=hit_manifest.warnings,
            started_at=cached_result.started_at,
            finished_at=cached_result.finished_at,
        )
        return True

    def _items_env_sync(
        self,
        nid: str,
        node_dir: Path,
        spec: NodeSpec,
        inputs: InputsManifest,
        agent_own_config: Mapping[str, str] | None,
        *,
        fresh: bool,
    ) -> dict[str, str]:
        """Describe the saved items of this attempt. The SDK helper creates the folder on use."""
        # Not the shared cache: the environment build can have written uv.lock since the cache key.
        file_sha256, uv_lock_sha256 = self.scheduler._op_digests(spec, SourceHashCache())
        parts = items_hash_parts(
            op_entrypoint=spec.op,
            file_sha256=file_sha256,
            uv_lock_sha256=uv_lock_sha256,
            inputs=inputs,
            own_agent_config=agent_own_config,
        )
        items_hash = compute_items_hash(parts)
        private = node_dir / ITEMS_DIRNAME
        if private.is_dir() and (
            fresh or read_json_object(private / ITEMS_OWNER_FILENAME).get("hash") != items_hash
        ):
            safe_rmtree(private)
        folder = self.store.items_dir(items_hash)
        if fresh and folder.is_dir():
            # A crash can leave this folder behind. It is deleted with the run.
            discarded = node_dir / ".items.discarded"
            safe_rmtree(discarded)
            self.store.take_items(self.active_run_id, nid, items_hash, discarded)
            safe_rmtree(discarded)
        owner_token = (
            IN_USE
            if fresh and folder.is_dir()
            else self.store.items_owner_token(self.active_run_id, nid, items_hash)
        )
        resolved = {
            name: value.value
            for name in ("provider", "model")
            if isinstance(value := inputs.inputs.get(name), ScalarValue)
        }
        context = {
            "run_id": self.active_run_id,
            "node_id": nid,
            "node_dir": str(node_dir.resolve()),
            "workspace_root": str(self.store.workspace_root),
            "hash": items_hash,
            # Short digests are enough to name a change, and environments have a size limit.
            "parts": {name: digest[:16] for name, digest in parts.items()},
            "owner_token": owner_token,
            **resolved,
        }
        return {ITEMS_DIR_ENV: str(folder), ITEMS_CONTEXT_ENV: json.dumps(context)}

    def _evaluate_stage_validator_skip(self, val_nid: str) -> tuple[bool, bool, str]:
        """Return ``(should_skip, skip_as_cache_hit, summary_message)``."""
        sid = self.validator_stage_by_nid[val_nid]
        val_spec = self.validator_specs[val_nid]
        handled = self.validator_handled_nodes.get(sid, set())
        active_regular = [
            n for n in self.stage_regular_nodes.get(sid, []) if n not in self.superseded_nodes
        ]
        unhandled = [n for n in active_regular if n not in handled]

        # Rule 1: 100% CAS cache hit across all stage nodes with zero warnings -> skip as cache hit
        if (
            val_nid not in self.bypass_cache
            and active_regular
            and all(
                self.node_cache_hits.get(value.from_node, False)
                for value in val_spec.inputs.values()
                if isinstance(value, NodeRef)
            )
            and all(self.node_statuses.get(n) == NodeStatus.SUCCESS for n in active_regular)
            and all(self.node_cache_hits.get(n, False) for n in active_regular)
            and all(not self.node_warnings.get(n) for n in active_regular)
        ):
            return True, True, "Skipped: all stage nodes hit cache with no warnings."

        target_nodes = unhandled if handled else active_regular
        any_failed = any(self.node_statuses.get(n) == NodeStatus.FAILED for n in target_nodes)
        any_warn = any(bool(self.node_warnings.get(n)) for n in target_nodes)

        if val_spec.mode == ValidatorMode.ON_ANOMALY:
            if not any_failed and not any_warn:
                return True, False, "Passed: no stage anomalies or warnings."
            return False, False, ""

        if val_spec.mode == ValidatorMode.ON_FAILURE:
            if not any_failed:
                return True, False, "Passed: no stage failures."
            return False, False, ""

        # ValidatorMode.ALWAYS: skip only if re-checking an already-validated stage with no new nodes
        if handled and not unhandled:
            return True, False, "Passed: stage already validated."
        return False, False, ""

    def _write_stage_context_sync(self, val_nid: str, node_dir: Path) -> None:
        sid = self.validator_stage_by_nid[val_nid]
        val_spec = self.validator_specs[val_nid]
        logs_dir = self.store.run_dir(self.active_run_id) / "logs"
        snap_path = self.store.run_dir(self.active_run_id) / "workflow.snapshot.yaml"
        snap_text = (
            snap_path.read_text(encoding="utf-8", errors="replace") if snap_path.is_file() else ""
        )

        nodes_ctx: dict[str, Any] = {}
        for s_nid in self.stage_regular_nodes.get(sid, []):
            if s_nid in self.superseded_nodes:
                continue
            s_dir = self.store.node_dir(self.active_run_id, s_nid)
            outputs_info: dict[str, Any] = {}
            res_file = s_dir / "result.json"
            if res_file.is_file():
                try:
                    res_man = ResultManifest.from_json(res_file.read_bytes())
                    for p_name, out_val in res_man.outputs.items():
                        entry_dict = out_val.to_dict()
                        if isinstance(out_val, ResultFileValue):
                            media = out_val.media or ""
                            if any(media.startswith(pref) for pref in _TEXT_MEDIA_PREFIXES):
                                blob_p = self.scheduler.blob_store.blob_path(out_val.sha256)
                                if blob_p.is_file():
                                    try:
                                        with blob_p.open("rb") as fh:
                                            raw_preview = fh.read(_PREVIEW_TEXT_MAX_BYTES)
                                        entry_dict["preview"] = raw_preview.decode(
                                            "utf-8", errors="replace"
                                        )
                                    except OSError:
                                        pass
                        outputs_info[p_name] = entry_dict
                except Exception:
                    pass

            nodes_ctx[s_nid] = {
                "op": self.workflow.nodes[s_nid].op,
                "status": self.node_statuses.get(s_nid, NodeStatus.PENDING).value,
                "cache_hit": self.node_cache_hits.get(s_nid, False),
                "attempt": self.node_attempts.get(s_nid, 0),
                "error": self.node_errors.get(s_nid),
                "warnings": list(self.node_warnings.get(s_nid, [])),
                "outputs": outputs_info,
                "stdout_tail": _read_log_tail(logs_dir / f"{s_nid}.stdout.log"),
                "stderr_tail": _read_log_tail(logs_dir / f"{s_nid}.stderr.log"),
            }

        packs_list = [
            {"pack": p.pack, "op_count": p.op_count, "description": p.description}
            for p in self.scheduler.registry.list_packs()
        ]
        ops_list = [
            _compact_stage_context_op(op) for op in self.scheduler.registry.list_ops() if op.valid
        ]
        ctx_payload = {
            "schema": 1,
            "run_id": self.active_run_id,
            "stage_id": sid,
            "stage_title": self.workflow.stages[sid].title or sid,
            "mode": val_spec.mode.value,
            "allow_graph_edits": val_spec.allow_graph_edits.value,
            "max_injected_nodes": self.max_injected_nodes,
            "nodes": nodes_ctx,
            "completed_output_refs": [
                f"${nid}.{port}"
                for nid, outputs in self.completed_outputs.items()
                if nid in self.workflow.nodes and nid not in self.superseded_nodes
                for port in outputs
            ],
            "workflow_snapshot_yaml": snap_text,
            "packs": packs_list,
            "registered_ops": ops_list,
        }
        atomic_write_text(
            node_dir / "stage_context.json",
            json.dumps(ctx_payload, indent=2, ensure_ascii=False) + "\n",
        )

    def _append_gate_log_sync(self, nid: str, message: str) -> None:
        logs_dir = self.store.run_dir(self.active_run_id) / "logs"
        append_node_log_line(logs_dir, nid, CombinedLogSource.STDOUT, f"[gate] {message}")

    async def _run_node_attempt(self, nid: str, node_dir: Path) -> tuple[bool, bool]:
        """Run one attempt for ``nid``. Returns ``(finished, mark_done)``."""
        is_validator = nid in self.validator_specs
        if is_validator:
            should_skip, skip_cache_hit, skip_msg = self._evaluate_stage_validator_skip(nid)
            if should_skip:
                sid = self.validator_stage_by_nid[nid]
                val_mode = self.validator_specs[nid].mode.value
                await asyncio.to_thread(
                    self._append_gate_log_sync,
                    nid,
                    f"Stage '{sid}' validator skipped (mode={val_mode}): {skip_msg}",
                )
                now_ts = time.time()
                skip_manifest = ResultManifest(
                    status="SUCCESS",
                    cache_key="stage-validator-skipped",
                    cache_hit=skip_cache_hit,
                    started_at=now_ts,
                    finished_at=now_ts,
                    outputs={"summary": ScalarValue(value=skip_msg)},
                    warnings=[],
                )
                await asyncio.to_thread(write_result_manifest, node_dir, skip_manifest)
                self.completed_outputs[nid] = dict(skip_manifest.outputs)
                await self._emit_node_status(
                    nid,
                    NodeStatus.SUCCESS,
                    cache_hit=skip_cache_hit,
                    cache_key=skip_manifest.cache_key,
                    attempt=self.node_attempts[nid],
                    started_at=now_ts,
                    finished_at=now_ts,
                )
                return True, True

        spec = self._spec_for_node(nid)
        op_entry = self.scheduler.registry.get(spec.op)
        is_agent_op = bool(
            is_validator or (op_entry is not None and op_entry.agent_role is not None)
        )
        agent_guard: contextlib.AbstractAsyncContextManager[Any] = (
            self.agent_semaphore if is_agent_op else contextlib.nullcontext()
        )
        async with self.semaphore, agent_guard:
            if self.cancel_event.is_set():
                await self._emit_node_status(
                    nid,
                    NodeStatus.CANCELED,
                    attempt=self.node_attempts[nid],
                    error="canceled",
                    finished_at=time.time(),
                )
                return True, True
            attempt = self.node_attempts[nid] + 1
            self.node_attempts[nid] = attempt
            # An attempt can fail or hit the cache before the runner starts.
            await asyncio.to_thread((node_dir / PROGRESS_FILENAME).unlink, missing_ok=True)

            if is_validator:
                sid = self.validator_stage_by_nid[nid]
                vspec = self.validator_specs[nid]
                await asyncio.to_thread(
                    self._append_gate_log_sync,
                    nid,
                    f"Stage '{sid}' validator triggered (mode={vspec.mode.value}, "
                    f"allow_graph_edits={vspec.allow_graph_edits.value}, attempt={attempt})",
                )
                await asyncio.to_thread(self._write_stage_context_sync, nid, node_dir)

            try:
                inputs_manifest = await asyncio.to_thread(
                    self.scheduler._build_inputs_manifest,
                    self.active_run_id,
                    nid,
                    spec,
                    self.completed_outputs,
                    self.opts,
                    self.resolved_answers,
                    self.workflow,
                )
            except (
                FileNotFoundError,
                IsADirectoryError,
                NotADirectoryError,
                ValueError,
            ) as exc:
                now_ts = time.time()
                await self._emit_node_status(
                    nid,
                    NodeStatus.FAILED,
                    attempt=attempt,
                    exit_code=2,
                    error=str(exc),
                    started_at=now_ts,
                    finished_at=now_ts,
                )
                return True, True

            await asyncio.to_thread(
                atomic_write_text,
                node_dir / "inputs.json",
                inputs_manifest.to_json(),
            )
            is_cacheable = (
                False if is_validator else (op_entry.cacheable if op_entry is not None else True)
            )
            cache_key = await asyncio.to_thread(
                self.scheduler._compute_node_cache_key,
                spec,
                inputs_manifest,
                self.source_hash_cache,
            )

            if (
                not self.opts.no_cache
                and nid not in self.bypass_cache
                and is_cacheable
                and await self._try_cache_hit(nid, node_dir, cache_key)
            ):
                return True, True

            agent_own_config = (
                resolve_own_agent_config(nid, spec, self.completed_outputs, self.opts.run_inputs)
                if is_agent_op
                else None
            )
            built_items_env: dict[str, str] = {}

            async def _items_env() -> dict[str, str]:
                built_items_env.update(
                    await asyncio.to_thread(
                        self._items_env_sync,
                        nid,
                        node_dir,
                        spec,
                        inputs_manifest,
                        agent_own_config,
                        # A selected reset root and ``run --no-cache`` start without items, once.
                        # Resume can turn on no_cache by itself, so only a new run counts.
                        fresh=attempt == 1
                        and (
                            nid in self.start_over or bool(self.is_new_run and self.opts.no_cache)
                        ),
                    )
                )
                return built_items_env

            emitted_running = False

            async def _on_attempt_status(st: NodeStatus) -> None:
                nonlocal emitted_running
                if st == NodeStatus.RUNNING:
                    if emitted_running:
                        return
                    emitted_running = True
                    await self._emit_node_status(
                        nid,
                        NodeStatus.RUNNING,
                        attempt=attempt,
                        started_at=time.time(),
                    )
                elif st == NodeStatus.BUILDING_ENVIRONMENT:
                    await self._emit_node_status(
                        nid,
                        NodeStatus.BUILDING_ENVIRONMENT,
                        attempt=attempt,
                    )

            req = ExecutionRequest(
                run_id=self.active_run_id,
                node_id=nid,
                op=spec.op,
                attempt=attempt,
                node_dir=node_dir,
                inputs=inputs_manifest,
                cancel_event=self.cancel_event,
                on_status=_on_attempt_status,
                agent_own_config=agent_own_config,
                # A validator also reads the stage context, which no hash covers.
                items_env=None if is_validator else _items_env,
            )
            result = await self.scheduler.executor.run(req)
            if not emitted_running and result.status != NodeStatus.CANCELED:
                await _on_attempt_status(NodeStatus.RUNNING)

            if result.status == NodeStatus.SUCCESS:
                patch_path = node_dir / "graph_patch.json"
                if patch_path.is_file():
                    effective_policy = self._effective_graph_edit_policy(nid, spec)
                    if effective_policy == GraphEditPolicy.FORBIDDEN:
                        with contextlib.suppress(OSError):
                            await asyncio.to_thread(patch_path.unlink)
                        await self._emit_node_status(
                            nid,
                            NodeStatus.FAILED,
                            attempt=attempt,
                            exit_code=2,
                            error=(
                                f"Node '{nid}' proposed a graph_patch while "
                                "allow_graph_edits is 'forbidden'"
                            ),
                            started_at=result.started_at,
                            finished_at=result.finished_at,
                        )
                        return True, True
                    try:
                        raw_patch_bytes = await asyncio.to_thread(patch_path.read_bytes)
                        parsed_patch = GraphPatchPayload.from_json(raw_patch_bytes)
                    except (ProtocolError, OSError) as exc:
                        await self._emit_node_status(
                            nid,
                            NodeStatus.FAILED,
                            attempt=attempt,
                            exit_code=2,
                            error=f"Invalid graph_patch.json: {exc}",
                            started_at=result.started_at,
                            finished_at=result.finished_at,
                        )
                        return True, True

                    await self._apply_run_title(
                        nid, result.outputs.run_title if result.outputs is not None else None
                    )
                    self.pending_patches[nid] = _PendingGraphPatch(
                        node_id=nid,
                        node_dir=node_dir,
                        attempt=attempt,
                        result=result,
                        cache_key=cache_key,
                        is_cacheable=False,
                        patch=parsed_patch,
                        policy=effective_policy,
                    )
                    return True, False

                outs = result.outputs.outputs if result.outputs is not None else {}
                result_manifest = await asyncio.to_thread(
                    self.scheduler._ingest_and_write_result,
                    node_dir,
                    result,
                    outs,
                    cache_key,
                    is_cacheable=is_cacheable,
                )
                await self._apply_run_title(nid, result_manifest.run_title)
                self.completed_outputs[nid] = dict(result_manifest.outputs)
                await self._emit_node_status(
                    nid,
                    NodeStatus.SUCCESS,
                    cache_key=cache_key,
                    attempt=attempt,
                    exit_code=result.exit_code,
                    warnings=result_manifest.warnings,
                    started_at=result.started_at,
                    finished_at=result.finished_at,
                )
                if is_cacheable and built_items_env:
                    # The node cache holds the result now.
                    await asyncio.to_thread(
                        delete_finished_items,
                        self.store,
                        node_dir,
                        self.active_run_id,
                        nid,
                        Path(built_items_env[ITEMS_DIR_ENV]).name,
                    )
                return True, True

        # Semaphore is released while waiting for user input so other branches proceed.
        if result.status == NodeStatus.WAITING_FOR_USER and result.checkpoint is not None:
            return await self._handle_node_checkpoint(nid, attempt, result, inputs_manifest)

        await self._emit_node_status(
            nid,
            result.status,
            attempt=attempt,
            exit_code=result.exit_code,
            error=result.error,
            started_at=result.started_at,
            finished_at=result.finished_at,
        )
        return True, True

    async def _handle_node_checkpoint(
        self,
        nid: str,
        attempt: int,
        result: NodeResult,
        inputs_manifest: InputsManifest,
    ) -> tuple[bool, bool]:
        """Persist a new checkpoint, emit its event, and await resolution."""
        cp = result.checkpoint
        assert cp is not None
        await self._apply_run_title(nid, cp.run_title)
        if cp.typed is not None:
            cp.typed = await asyncio.to_thread(
                freeze_review,
                self.store.workspace_root,
                self._spec_for_node(nid).op,
                cp.typed,
                inputs_manifest,
                self.source_hash_cache,
            )
        question_states = [CheckpointQuestionState(**asdict(q)) for q in cp.questions]
        saved = await asyncio.to_thread(
            self.store.create_checkpoint,
            self.active_run_id,
            nid,
            cp.checkpoint_id,
            cp.display_question(),
            stage_id=self._spec_for_node(nid).stage,
            options=cp.options,
            allow_freeform=cp.allow_freeform,
            questions=question_states,
            typed=cp.typed,
        )
        await self._emit_node_status(
            nid,
            NodeStatus.WAITING_FOR_USER,
            attempt=attempt,
            exit_code=result.exit_code,
            started_at=result.started_at,
            finished_at=result.finished_at,
        )
        answered, mark_done = await self._await_checkpoint_resolution(
            nid,
            cp,
            saved=saved,
            already_passed=cp.checkpoint_id in inputs_manifest.checkpoint_answers,
            attempt=attempt,
        )
        return (False, False) if answered else (True, mark_done)

    async def _execute_node(self, nid: str) -> tuple[str, bool]:
        node_dir = self.store.node_dir(self.active_run_id, nid)

        pending_cp = self.resuming_waiting_nodes.pop(nid, None)
        if pending_cp is not None:
            patch_path = node_dir / "graph_patch.json"
            outputs_path = node_dir / "outputs.json"
            if (
                is_patch_approval_options(pending_cp.options)
                and patch_path.is_file()
                and outputs_path.is_file()
            ):
                try:
                    raw_patch = await asyncio.to_thread(patch_path.read_bytes)
                    raw_outs = await asyncio.to_thread(outputs_path.read_bytes)
                    parsed_patch = GraphPatchPayload.from_json(raw_patch)
                    outs_manifest = OutputsManifest.from_json(raw_outs)
                    spec = self._spec_for_node(nid)
                    self.pending_patches[nid] = _PendingGraphPatch(
                        node_id=nid,
                        node_dir=node_dir,
                        attempt=self.node_attempts[nid] or 1,
                        result=NodeResult(
                            status=NodeStatus.SUCCESS,
                            exit_code=0,
                            started_at=outs_manifest.started_at,
                            finished_at=outs_manifest.finished_at,
                            outputs=outs_manifest,
                        ),
                        cache_key="graph-patch",
                        is_cacheable=False,
                        patch=parsed_patch,
                        policy=self._effective_graph_edit_policy(nid, spec),
                        existing_checkpoint=pending_cp,
                    )
                    return nid, False
                except Exception:
                    pass

            is_batch = is_batch_checkpoint(pending_cp.questions)
            cp_manifest = CheckpointManifest(
                checkpoint_id=pending_cp.checkpoint_id,
                typed=pending_cp.typed,
                question="" if is_batch else pending_cp.question,
                options=None if is_batch else pending_cp.options,
                allow_freeform=pending_cp.allow_freeform,
                questions=[CheckpointQuestion(**q.model_dump()) for q in pending_cp.questions],
            )
            answered, mark_done = await self._await_checkpoint_resolution(
                nid,
                cp_manifest,
                already_passed=False,
                attempt=self.node_attempts[nid],
                saved=pending_cp,
            )
            if not answered:
                return nid, mark_done

        while True:
            if self.cancel_event.is_set():
                await self._emit_node_status(
                    nid,
                    NodeStatus.CANCELED,
                    attempt=self.node_attempts[nid],
                    error="canceled",
                    finished_at=time.time(),
                )
                return nid, True
            finished, mark_done = await self._run_node_attempt(nid, node_dir)
            if finished:
                return nid, mark_done

    async def _next_patch_checkpoint_id(self, nid: str) -> str:
        state = await asyncio.to_thread(self.store.get_run_state, self.active_run_id)
        if state is None:
            return "cp_0"
        indices = (int(cp.checkpoint_id[3:]) for cp in state.checkpoints if cp.node_id == nid)
        return f"cp_{max(indices, default=-1) + 1}"

    async def _archive_patch_file(self, node_dir: Path, suffix: str) -> None:
        src = node_dir / "graph_patch.json"
        dst = node_dir / f"graph_patch.{suffix}.json"
        if src.is_file():
            await asyncio.to_thread(os.replace, src, dst)

    async def _process_pending_patches(self) -> bool:
        """Quiesce active workers, validate proposed patches, confirm if required, and reload DAG."""
        if not self.pending_patches:
            return False

        # Step 1: Quiesce all running child subprocesses before touching workflow/TopologicalSorter
        while self.running_tasks:
            done_running, _ = await asyncio.wait(
                self.running_tasks.keys(),
                return_when=asyncio.FIRST_COMPLETED,
            )
            for completed_task in done_running:
                self.running_tasks.pop(completed_task, None)
                finished_nid, mark_done = await completed_task
                self.pending_discard.append(finished_nid)
                if mark_done and not self.cancel_event.is_set():
                    self.sorter.done(finished_nid)
            if self.cancel_event.is_set():
                return False

        patch_nid = next(iter(self.pending_patches.keys()))
        pending = self.pending_patches.pop(patch_nid)
        for done_nid in self.pending_discard:
            self.runnable_nodes.discard(done_nid)
        self.pending_discard.clear()

        snap_path = self.store.run_dir(self.active_run_id) / "workflow.snapshot.yaml"
        raw_yaml_bytes = await asyncio.to_thread(snap_path.read_bytes)
        default_stage = self._spec_for_node(patch_nid).stage

        # Step 2: Validate the proposed snapshot mutation against all 4 guardrails
        mutation_res, candidate_bytes, candidate_wf = await asyncio.to_thread(
            prepare_and_validate_patch,
            raw_yaml_bytes=raw_yaml_bytes,
            old_snapshot=self.workflow,
            patch=pending.patch,
            injected_by=patch_nid,
            default_stage=default_stage,
            registry=self.scheduler.registry,
            node_statuses=self.node_statuses,
            max_injected_nodes=self.max_injected_nodes,
            baseline_node_ids=self.baseline_node_ids,
            completed_outputs=self.completed_outputs,
            run_inputs=self.opts.run_inputs,
        )

        if not mutation_res.valid or candidate_bytes is None or candidate_wf is None:
            await self._archive_patch_file(pending.node_dir, "rejected")
            err_msg = "; ".join(
                issue.message for issue in mutation_res.issues if issue.severity == "error"
            )
            await self._emit_node_status(
                patch_nid,
                NodeStatus.FAILED,
                attempt=pending.attempt,
                exit_code=1,
                error=f"Invalid graph patch: {err_msg}",
                started_at=pending.result.started_at,
                finished_at=time.time(),
            )
            self.sorter.done(patch_nid)
            return True

        # Step 3: Human confirmation gate when allow_graph_edits == GraphEditPolicy.CONFIRM
        # (or when an 'auto' patch attempts to inject external SideEffect.WRITE operations)
        added_write_nodes = [
            added_nid
            for added_nid in mutation_res.added_node_ids
            if added_nid in candidate_wf.nodes
            and (op_ent := self.scheduler.registry.get(candidate_wf.nodes[added_nid].op))
            is not None
            and op_ent.side_effects == SideEffect.WRITE
        ]
        effective_patch_policy = pending.policy
        if effective_patch_policy == GraphEditPolicy.AUTO and added_write_nodes:
            effective_patch_policy = GraphEditPolicy.CONFIRM
            await asyncio.to_thread(
                self._append_gate_log_sync,
                patch_nid,
                f"Graph patch adds external write node(s) {added_write_nodes}; "
                "requiring user confirmation despite allow_graph_edits='auto'.",
            )

        if effective_patch_policy == GraphEditPolicy.CONFIRM:
            saved_cp = pending.existing_checkpoint
            cp_id = (
                saved_cp.checkpoint_id
                if saved_cp
                else await self._next_patch_checkpoint_id(patch_nid)
            )
            summary = f"Proposed graph patch: {pending.patch.reason}"
            changes = pending.patch.to_dict(include_schema=False)
            del changes["reason"]
            cp_manifest = CheckpointManifest(
                checkpoint_id=cp_id,
                question=f"{summary}\n{json.dumps(changes, ensure_ascii=False, indent=2)}",
                options=list(PATCH_APPROVAL_OPTIONS),
                allow_freeform=False,
            )
            if saved_cp:
                saved = saved_cp
            else:
                question_states = [
                    CheckpointQuestionState(**{**asdict(q), "question": summary})
                    for q in cp_manifest.questions
                ]
                await asyncio.to_thread(
                    atomic_write_text,
                    pending.node_dir / "checkpoint.json",
                    cp_manifest.to_json(),
                )
                saved = await asyncio.to_thread(
                    self.store.create_checkpoint,
                    self.active_run_id,
                    patch_nid,
                    cp_id,
                    summary,
                    stage_id=self._spec_for_node(patch_nid).stage,
                    options=cp_manifest.options,
                    allow_freeform=False,
                    questions=question_states,
                )
                await asyncio.to_thread(
                    self._append_gate_log_sync,
                    patch_nid,
                    f"Proposed graph patch validated; awaiting user confirmation: {pending.patch.reason}",
                )
                await self._emit_node_status(
                    patch_nid,
                    NodeStatus.WAITING_FOR_USER,
                    attempt=pending.attempt,
                    exit_code=10,
                    started_at=pending.result.started_at,
                    finished_at=pending.result.finished_at,
                )

            answered, mark_done = await self._await_checkpoint_resolution(
                patch_nid,
                cp_manifest,
                already_passed=False,
                attempt=pending.attempt,
                saved=saved,
                graph_patch=GraphPatchModel.model_validate(
                    pending.patch.to_dict(include_schema=False)
                ),
            )
            if not answered:
                self.runnable_nodes.discard(patch_nid)
                if mark_done:
                    self.sorter.done(patch_nid)
                return False

            chosen = self.resolved_answers.get(f"{patch_nid}.{cp_id}")
            if chosen in ("Ignore", "Reject"):
                is_reject = chosen == "Reject"
                await asyncio.to_thread(
                    self._append_gate_log_sync,
                    patch_nid,
                    "Graph patch rejected by user; failing run."
                    if is_reject
                    else "Graph patch ignored by user; continuing without patch.",
                )
                outs = pending.result.outputs.outputs if pending.result.outputs else {}
                res_manifest = await asyncio.to_thread(
                    self.scheduler._ingest_and_write_result,
                    pending.node_dir,
                    pending.result,
                    outs,
                    pending.cache_key,
                    is_cacheable=False,
                )
                decision_warning = (
                    "Graph patch rejected by user." if is_reject else "Graph patch ignored by user."
                )
                decision_warnings = [*res_manifest.warnings, decision_warning]
                self.completed_outputs[patch_nid] = dict(res_manifest.outputs)
                self.runnable_nodes.discard(patch_nid)

                val_stage = self.validator_stage_by_nid.get(patch_nid)
                stage_has_unrepaired_failure = bool(
                    val_stage is not None
                    and any(
                        n not in self.superseded_nodes
                        and self.node_statuses.get(n) in (NodeStatus.FAILED, NodeStatus.BLOCKED)
                        for n in self.stage_regular_nodes.get(val_stage, [])
                    )
                )
                if is_reject or stage_has_unrepaired_failure:
                    fail_error = (
                        "Graph patch rejected by user."
                        if is_reject
                        else "Graph patch ignored while stage had failed node(s)."
                    )
                    await self._emit_node_status(
                        patch_nid,
                        NodeStatus.FAILED,
                        attempt=pending.attempt,
                        exit_code=1,
                        error=fail_error,
                        warnings=decision_warnings,
                        started_at=pending.result.started_at,
                        finished_at=time.time(),
                    )
                else:
                    await self._emit_node_status(
                        patch_nid,
                        NodeStatus.SUCCESS,
                        cache_key=pending.cache_key,
                        attempt=pending.attempt,
                        exit_code=0,
                        warnings=decision_warnings,
                        started_at=pending.result.started_at,
                        finished_at=time.time(),
                    )
                await self._archive_patch_file(
                    pending.node_dir, "rejected" if is_reject else "ignored"
                )
                self.sorter.done(patch_nid)
                return True

        # Step 4: Apply accepted patch to workflow.snapshot.yaml and dynamically reload the DAG
        await asyncio.to_thread(
            self._append_gate_log_sync,
            patch_nid,
            f"Applying graph patch (added={list(pending.patch.add_nodes.keys())}, "
            f"rewired={list(pending.patch.rewire_inputs.keys())}) and reloading DAG.",
        )
        try:
            await self._apply_patch_and_reload(
                patch_nid=patch_nid,
                pending=pending,
                mutation_res=mutation_res,
                candidate_bytes=candidate_bytes,
                candidate_wf=candidate_wf,
                before_sha256=hashlib.sha256(raw_yaml_bytes).hexdigest(),
                approval_id=saved.occurrence_id
                if effective_patch_policy == GraphEditPolicy.CONFIRM
                else None,
            )
        except (OSError, sqlite3.Error, StoreError, ValueError) as exc:
            self.patch_application_failed = True
            await self._emit_node_status(
                patch_nid,
                NodeStatus.FAILED,
                attempt=pending.attempt,
                error=f"Patch application failed: {exc}",
                finished_at=time.time(),
            )
            self.sorter.done(patch_nid)
        return True

    async def _apply_patch_and_reload(
        self,
        *,
        patch_nid: str,
        pending: _PendingGraphPatch,
        mutation_res: SnapshotMutationResult,
        candidate_bytes: bytes,
        candidate_wf: Workflow,
        before_sha256: str,
        approval_id: str | None,
    ) -> None:
        outs = pending.result.outputs.outputs if pending.result.outputs else {}
        res_manifest = await asyncio.to_thread(
            self.scheduler._ingest_and_write_result,
            pending.node_dir,
            pending.result,
            outs,
            pending.cache_key,
            is_cacheable=False,
        )
        self.completed_outputs[patch_nid] = dict(res_manifest.outputs)
        self.runnable_nodes.discard(patch_nid)
        statuses = {**self.node_statuses, patch_nid: NodeStatus.SUCCESS}
        inactive = self.superseded_nodes.union(mutation_res.superseded_failed_node_ids)
        reset_nodes = set(mutation_res.added_node_ids)
        reset_nodes.update(
            n
            for n in mutation_res.rewired_node_ids
            if statuses.get(n) in (NodeStatus.FAILED, NodeStatus.BLOCKED, NodeStatus.CANCELED)
        )
        for nid in reset_nodes:
            statuses[nid] = NodeStatus.PENDING
        for nid, upstream in compute_ancestors(candidate_wf).items():
            if (
                nid not in inactive
                and statuses.get(nid) == NodeStatus.BLOCKED
                and not any(
                    statuses.get(u) in (NodeStatus.FAILED, NodeStatus.CANCELED)
                    for u in upstream - inactive
                )
            ):
                reset_nodes.add(nid)
                statuses[nid] = NodeStatus.PENDING
        for nid, spec in candidate_wf.nodes.items():
            validator = stage_validator_node_id(spec.stage)
            if (
                nid not in inactive
                and statuses.get(nid) == NodeStatus.PENDING
                and statuses.get(validator) == NodeStatus.SUCCESS
            ):
                reset_nodes.add(validator)

        stage_id = self._spec_for_node(patch_nid).stage
        handled = {
            n for n in self.stage_regular_nodes[stage_id] if statuses.get(n) == NodeStatus.SUCCESS
        }
        if patch_nid in self.validator_stage_by_nid:
            self.validator_handled_nodes[stage_id] = handled
        turns = await asyncio.to_thread(load_agent_turns, pending.node_dir)
        next_cp = await self._next_patch_checkpoint_id(patch_nid)
        application = PatchApplication(
            node_id=patch_nid,
            stage_id=stage_id,
            attempt=pending.attempt,
            occurrence_id=approval_id or secrets.token_hex(16),
            source="approval" if approval_id else "auto",
            reason=pending.patch.reason,
            before_sha256=before_sha256,
            snapshot=candidate_bytes.decode(),
            superseded=mutation_res.superseded_failed_node_ids,
            added=mutation_res.added_node_ids,
            reset_nodes=sorted(reset_nodes),
            handled=sorted(handled),
            next_turn=len(turns.turns),
            next_checkpoint=int(next_cp.removeprefix("cp_")),
            cache_key=pending.cache_key,
            warnings=res_manifest.warnings,
            started_at=pending.result.started_at,
            finished_at=time.time(),
        )
        await asyncio.to_thread(
            atomic_write_text,
            self.store.run_dir(self.active_run_id) / ".patch-application.json",
            application.model_dump_json(),
        )
        await asyncio.to_thread(self.store.reconcile_patch_application, self.active_run_id)

        self.bypass_cache.discard(patch_nid)
        self._rebuild_dag_topology(candidate_wf)
        if patch_nid not in reset_nodes:
            await self._emit_node_status(
                patch_nid,
                NodeStatus.SUCCESS,
                attempt=pending.attempt,
                cache_key=pending.cache_key,
                exit_code=0,
                warnings=res_manifest.warnings,
                started_at=pending.result.started_at,
                finished_at=application.finished_at,
            )
        for nid in sorted(reset_nodes):
            await self._emit_node_status(nid, NodeStatus.PENDING, attempt=self.node_attempts[nid])

        self.precompleted_nodes = {
            nid
            for nid in self.node_ids
            if self.node_statuses.get(nid) == NodeStatus.SUCCESS or nid in self.superseded_nodes
        }
        self.deferred_ready.clear()
        self.runnable_nodes.clear()
        self.pending_discard.clear()

    async def _wait_for_stage_gate(
        self,
        gate: StageGateState,
    ) -> tuple[str, StageGateKind, bool]:
        stage_id, kind = gate.stage_id, gate.kind
        title = self.workflow.stages[stage_id].title or stage_id
        if kind == StageGateKind.INPUT:
            approved = await self.scheduler._resolve_stage_inputs(
                self.active_run_id,
                stage_id,
                title,
                gate.occurrence_id,
                gate.fields or self._stage_review_fields(stage_id),
                self.opts,
                cancel_event=self.cancel_event,
            )
        else:
            approved = await self.scheduler._resolve_stage_approval(
                self.active_run_id,
                stage_id,
                title,
                gate.occurrence_id,
                self.opts,
                cancel_event=self.cancel_event,
            )
        if not approved:
            return stage_id, kind, False

        latest_state = await asyncio.to_thread(self.store.get_run_state, self.active_run_id)
        if latest_state is not None:
            self.opts.run_inputs.update(latest_state.run_inputs)

        await self._emit_stage_resolution(gate)
        return stage_id, kind, True

    async def _emit_occurrence(
        self,
        event_type: EventType,
        data: NodeCheckpointData | CheckpointResolvedData | StageApprovalData | StageResolvedData,
    ) -> None:
        if data.occurrence_id is not None:
            key = (event_type, data.occurrence_id)
            if key in self.emitted_occurrences:
                return
            self.emitted_occurrences.add(key)
        await asyncio.to_thread(self.event_log.append, event_type, data)

    async def _emit_stage_resolution(self, gate: StageGateState) -> None:
        await self._emit_occurrence(
            "stage_resolved",
            StageResolvedData(
                run_id=self.active_run_id,
                stage_id=gate.stage_id,
                kind=gate.kind,
                occurrence_id=gate.occurrence_id,
            ),
        )

    async def _open_stage_gate(self, sid: str, kind: StageGateKind, title: str) -> None:
        gate = await asyncio.to_thread(
            self.store.create_stage_gate,
            self.active_run_id,
            sid,
            kind=kind,
            label=title,
            fields=self._stage_review_fields(sid) if kind == StageGateKind.INPUT else [],
        )
        await self._emit_occurrence(
            "stage_approval",
            StageApprovalData(
                run_id=self.active_run_id,
                stage_id=sid,
                title=title,
                kind=kind,
                occurrence_id=gate.occurrence_id,
                fields=gate.fields,
            ),
        )
        if kind == StageGateKind.INPUT:
            self.reset_fields.pop(sid, None)
            self.opened_input_gates.add(sid)
        else:
            self.opened_approval_gates.add(sid)
        self.waiting_gates.add((sid, kind))
        if not self.opts.non_interactive:
            gtask = asyncio.create_task(self._wait_for_stage_gate(gate))
            self.gate_tasks[gtask] = (sid, kind)

    async def _open_ready_stage_gates(self) -> bool:
        if await asyncio.to_thread(self.store.handoff_requested, self.active_run_id):
            return False
        progressed = False
        active_running = set(self.running_tasks.values())
        for sid in self.stage_order:
            stage = self.workflow.stages[sid]
            s_idx = self.stage_index[sid]
            prior_finished = all(
                all(
                    n not in active_running and self.node_statuses.get(n) == NodeStatus.SUCCESS
                    for n in self._active_stage_nodes(prev_sid)
                )
                and (
                    not self.workflow.stages[prev_sid].require_approval
                    or prev_sid in self.approved_approval_gates
                )
                for prev_sid in self.stage_order[:s_idx]
            )
            if not prior_finished:
                break

            # 1. Check if this stage requires inputs before running its nodes
            if sid not in self.approved_input_gates and self._stage_review_fields(sid):
                if sid not in self.opened_input_gates:
                    await self._open_stage_gate(sid, StageGateKind.INPUT, stage.title or sid)
                    progressed = True
                break

            # 2. Check if this stage has finished execution and requires approval
            if not stage.require_approval or sid in self.approved_approval_gates:
                continue
            if sid in self.opened_approval_gates:
                break
            nodes_in_stage = self._active_stage_nodes(sid)
            if not all(
                n not in active_running and self.node_statuses.get(n) == NodeStatus.SUCCESS
                for n in nodes_in_stage
            ):
                break

            await self._open_stage_gate(sid, StageGateKind.APPROVAL, stage.title or sid)
            progressed = True
            break
        return progressed

    async def _drain_on_cancel(self) -> bool:
        """Drain active tasks during cancellation. Returns True when all tasks have drained."""
        all_tasks: set[asyncio.Task[Any]] = set(self.running_tasks.keys()) | set(
            self.gate_tasks.keys()
        )
        if not all_tasks:
            return True
        done_cancel, _ = await asyncio.wait(all_tasks, return_when=asyncio.FIRST_COMPLETED)
        for completed_task in done_cancel:
            if completed_task in self.running_tasks:
                self.running_tasks.pop(completed_task, None)
                finished_nid, _ = await completed_task
                self.pending_discard.append(finished_nid)
            elif completed_task in self.gate_tasks:
                self.gate_tasks.pop(completed_task, None)
                await completed_task
        return False

    def _should_block_ready_node(self, nid: str) -> bool:
        deps = self.dep_graph[nid]
        if any(self.node_statuses.get(dep) == NodeStatus.CANCELED for dep in deps):
            return True

        if nid in self.validator_specs:
            # Stage validator intercepts failures in its own stage (ON_ANOMALY / ON_FAILURE / ALWAYS),
            # blocking only if an *earlier* stage failed or a direct cross-stage NodeRef failed.
            sid = self.validator_stage_by_nid[nid]
            own_stage_nodes = set(self.stage_regular_nodes.get(sid, []))
            val_input_refs = {
                val.from_node
                for val in self.validator_specs[nid].inputs.values()
                if isinstance(val, NodeRef)
            }
            for dep in deps:
                if dep in self.superseded_nodes:
                    continue
                dep_st = self.node_statuses.get(dep)
                if dep_st not in (NodeStatus.FAILED, NodeStatus.BLOCKED):
                    continue
                if dep not in own_stage_nodes or dep in val_input_refs:
                    return True
            return self._has_unrepaired_earlier_stage_failure(nid)

        if any(
            dep not in self.superseded_nodes
            and self.node_statuses.get(dep)
            in (NodeStatus.FAILED, NodeStatus.CANCELED, NodeStatus.BLOCKED)
            for dep in deps
        ):
            return True
        return self._has_unrepaired_earlier_stage_failure(nid)

    async def _dispatch_ready_nodes(self) -> bool:
        """Schedule ready nodes that are not stage-gated. Returns True if immediate progress occurred."""
        if self.pending_patches:
            return False

        progressed_immediately = False
        still_deferred: list[str] = []
        to_launch: list[str] = []
        for nid in self.deferred_ready:
            if nid in self.precompleted_nodes:
                self.sorter.done(nid)
                progressed_immediately = True
            elif self._should_block_ready_node(nid):
                await self._emit_node_status(nid, NodeStatus.BLOCKED, attempt=0)
                self.sorter.done(nid)
                progressed_immediately = True
            elif self._is_node_stage_gated(nid):
                still_deferred.append(nid)
            else:
                self.runnable_nodes.add(nid)
                to_launch.append(nid)
        self.deferred_ready = still_deferred

        for done_nid in self.pending_discard:
            self.runnable_nodes.discard(done_nid)
        self.pending_discard.clear()

        if to_launch and not self.cancel_event.is_set():
            if not await self._sync_run_status():
                self.runnable_nodes.difference_update(to_launch)
                return False
            for nid in to_launch:
                task = asyncio.create_task(self._execute_node(nid))
                self.running_tasks[task] = nid

        return progressed_immediately

    async def _run_main_loop(self) -> None:
        while not self.patch_application_failed:
            if self.cancel_event.is_set():
                if await self._drain_on_cancel():
                    break
                continue

            if self.pending_patches:
                if await self._process_pending_patches():
                    continue
                if not self.running_tasks and not self.gate_tasks:
                    break

            if not self.pending_patches and self.sorter.is_active():
                self.deferred_ready.extend(self.sorter.get_ready())

            if not self.pending_patches:
                await self._open_ready_stage_gates()
                if await self._dispatch_ready_nodes():
                    continue

            all_tasks: set[asyncio.Task[Any]] = set(self.running_tasks.keys()) | set(
                self.gate_tasks.keys()
            )
            if not all_tasks:
                if self.pending_patches:
                    continue
                break

            await self._sync_run_status()

            done, _ = await asyncio.wait(all_tasks, return_when=asyncio.FIRST_COMPLETED)
            for completed_task in done:
                if completed_task in self.running_tasks:
                    self.running_tasks.pop(completed_task, None)
                    finished_nid, mark_done = await completed_task
                    self.pending_discard.append(finished_nid)
                    if mark_done and not self.cancel_event.is_set():
                        self.sorter.done(finished_nid)
                elif completed_task in self.gate_tasks:
                    self.gate_tasks.pop(completed_task, None)
                    gate_sid, gate_kind, approved = await completed_task
                    if approved:
                        self.waiting_gates.discard((gate_sid, gate_kind))
                        if gate_kind == StageGateKind.INPUT and gate_sid in self.reset_fields:
                            self.opened_input_gates.discard(gate_sid)
                        elif gate_kind == StageGateKind.INPUT:
                            self.approved_input_gates.add(gate_sid)
                        else:
                            self.approved_approval_gates.add(gate_sid)

    async def _final_status(self) -> tuple[RunStatus, str | None]:
        handoff = await asyncio.to_thread(self.store.handoff_requested, self.active_run_id)
        if self.cancel_event.is_set() and not handoff:
            try:
                await asyncio.to_thread(self.store.request_cancel, self.active_run_id)
            except RunOwnershipError:
                handoff = await asyncio.to_thread(self.store.handoff_requested, self.active_run_id)
                if not handoff:
                    raise
        if self.cancel_event.is_set() and not handoff:
            cancel_ts = time.time()
            for nid in self.node_ids:
                if nid in self.superseded_nodes:
                    continue
                if self.node_statuses.get(nid) in (
                    NodeStatus.PENDING,
                    NodeStatus.WAITING_FOR_USER,
                    NodeStatus.RUNNING,
                    NodeStatus.BUILDING_ENVIRONMENT,
                ):
                    await self._emit_node_status(
                        nid,
                        NodeStatus.CANCELED,
                        attempt=self.node_attempts[nid],
                        error="canceled",
                        finished_at=cancel_ts,
                    )

        stages_awaiting_validator = {
            sid
            for val_nid, sid in self.validator_stage_by_nid.items()
            if self.node_statuses.get(val_nid) == NodeStatus.WAITING_FOR_USER
        }
        active_statuses = {
            nid: st
            for nid, st in self.node_statuses.items()
            if nid not in self.superseded_nodes
            and not (
                st in (NodeStatus.FAILED, NodeStatus.BLOCKED)
                and nid not in self.validator_specs
                and self._spec_for_node(nid).stage in stages_awaiting_validator
            )
        }
        final_status = (
            RunStatus.WAITING_FOR_USER
            if handoff
            else (
                RunStatus.CANCELED
                if self.cancel_event.is_set()
                else self.scheduler._compute_final_run_status(
                    active_statuses,
                    has_waiting_gate=bool(self.waiting_gates),
                )
            )
        )
        if (
            not handoff
            and not self.cancel_event.is_set()
            and await asyncio.to_thread(self.store.handoff_requested, self.active_run_id)
        ):
            final_status = RunStatus.WAITING_FOR_USER
        run_error: str | None = None
        if final_status == RunStatus.FAILED:
            failed_nodes = [nid for nid, st in active_statuses.items() if st == NodeStatus.FAILED]
            run_error = f"Failed node(s): {', '.join(failed_nodes)}"

        return final_status, run_error

    def _commit_final_status(
        self, status: RunStatus, error: str | None, finished_at: float | None
    ) -> None:
        self.store.update_run_status(
            self.active_run_id, status, finished_at=finished_at, error=error
        )
        try:
            if finished_at is not None or status != self.current_run_status:
                self.event_log.append(
                    "run_status",
                    RunStatusData(run_id=self.active_run_id, status=status, error=error),
                )
        finally:
            # The polling loop has exited, including when yielding a waiting run.
            if self.owner_token is not None:
                self.store.release_ownership(self.active_run_id, self.owner_token)

    def _finalize_run(self, status: RunStatus, error: str | None) -> RunState:
        terminal = status in (RunStatus.SUCCESS, RunStatus.FAILED, RunStatus.CANCELED)
        self._commit_final_status(status, error, time.time() if terminal else None)
        final_state = self.store.get_run_state(self.active_run_id)
        assert final_state is not None
        return final_state


class Scheduler:
    """Executes a validated ``Workflow`` DAG against a ``RunStore`` and an ``Executor``."""

    def __init__(
        self,
        store: RunStore,
        executor: Executor,
        registry: OpRegistry | None = None,
        blob_store: BlobStore | None = None,
    ) -> None:
        self.store = store
        self.executor = executor
        self.registry: OpRegistry = (
            PackRegistry(store.workspace_root) if registry is None else registry
        )
        self.blob_store = blob_store or BlobStore.from_workspace(store.workspace_root)
        self._stale_review_retries: set[str] = set()

    async def validate_and_prepare_resume_snapshot(
        self,
        run_id: str,
        existing_state: RunState,
        *,
        max_injected_nodes: int | None = None,
    ) -> tuple[Workflow, bytes]:
        """Validate outer-agent edits to ``workflow.snapshot.yaml`` (if any) before resuming."""
        rdir = self.store.run_dir(run_id)
        try:
            await asyncio.to_thread(self.store.reconcile_patch_application, run_id)
        except OSError as exc:
            raise StoreError(f"Patch application failed: {exc}") from exc
        snapshot_path = rdir / "workflow.snapshot.yaml"
        if not snapshot_path.is_file():
            raise RunNotFoundError(f"Workflow snapshot missing for run {run_id!r}")

        wf_bytes = await asyncio.to_thread(snapshot_path.read_bytes)
        default_name = Path(existing_state.workflow_path).stem
        try:
            new_wf = parse_workflow_yaml(wf_bytes, default_name=default_name)
        except (ValidationError, ValueError) as exc:
            raise StoreError(f"Invalid workflow.snapshot.yaml: {exc}") from exc

        accepted_path = rdir / ".workflow.accepted.yaml"
        if accepted_path.is_file():
            accepted_bytes = await asyncio.to_thread(accepted_path.read_bytes)
            if hashlib.sha256(wf_bytes).hexdigest() != hashlib.sha256(accepted_bytes).hexdigest():
                old_wf = parse_workflow_yaml(accepted_bytes, default_name=default_name)
                base_path = rdir / ".workflow.baseline.yaml"
                baseline_ids: set[str] | None = None
                if base_path.is_file():
                    with contextlib.suppress(Exception):
                        base_wf = parse_workflow_yaml(
                            await asyncio.to_thread(base_path.read_bytes),
                            default_name=default_name,
                        )
                        baseline_ids = set(base_wf.nodes.keys())

                ws_cfg = await asyncio.to_thread(load_workspace_config, self.store.workspace_root)
                stored_max = existing_state.run_inputs.get("__max_injected_nodes__")
                cli_max = (
                    max_injected_nodes
                    if max_injected_nodes is not None
                    else (
                        int(stored_max)
                        if isinstance(stored_max, int) and not isinstance(stored_max, bool)
                        else None
                    )
                )
                eff_max = resolve_max_injected_nodes(
                    workspace_config=ws_cfg,
                    workflow_max=new_wf.effective_max_injected_nodes(),
                    cli_max=cli_max,
                )
                node_statuses = {
                    nid: st.status
                    for nid, st in existing_state.nodes.items()
                    if not is_stage_validator_node_id(nid)
                }
                mutation_res = await asyncio.to_thread(
                    validate_snapshot_mutation,
                    old_wf,
                    new_wf,
                    self.registry,
                    node_statuses,
                    max_injected_nodes=eff_max,
                    baseline_node_ids=baseline_ids,
                    run_inputs=existing_state.run_inputs,
                )
                if not mutation_res.valid:
                    err_text = "; ".join(
                        i.message for i in mutation_res.issues if i.severity == "error"
                    )
                    raise StoreError(f"Invalid workflow.snapshot.yaml mutation: {err_text}")

                if mutation_res.superseded_failed_node_ids:
                    yaml_rt = YAML()
                    yaml_rt.preserve_quotes = True
                    doc_data = yaml_rt.load(StringIO(wf_bytes.decode("utf-8")))
                    if isinstance(doc_data, Mapping) and isinstance(doc_data.get("nodes"), Mapping):
                        for sup_nid in mutation_res.superseded_failed_node_ids:
                            if sup_nid in doc_data["nodes"]:
                                entry = doc_data["nodes"][sup_nid]
                                if "meta" not in entry or not isinstance(entry["meta"], Mapping):
                                    entry["meta"] = {}
                                entry["meta"]["superseded_by"] = "outer_agent"
                        buf = StringIO()
                        yaml_rt.dump(doc_data, buf)
                        wf_bytes = buf.getvalue().encode("utf-8")
                        new_wf = parse_workflow_yaml(wf_bytes, default_name=default_name)

                await asyncio.to_thread(
                    self.store.add_node_runs,
                    run_id,
                    execution_node_ids(new_wf),
                )
                event_log = self.store.event_log(run_id)
                for added_nid in mutation_res.added_node_ids:
                    await asyncio.to_thread(
                        event_log.append,
                        "node_status",
                        NodeStatusData(
                            run_id=run_id,
                            node_id=added_nid,
                            status=NodeStatus.PENDING,
                            cache_hit=False,
                            attempt=0,
                        ),
                    )
                await asyncio.to_thread(
                    self.store.update_workflow_snapshot,
                    run_id,
                    wf_bytes,
                    superseded_nodes=mutation_res.superseded_failed_node_ids,
                )
                return new_wf, wf_bytes

        await asyncio.to_thread(self.store.add_node_runs, run_id, execution_node_ids(new_wf))
        return new_wf, wf_bytes

    def _resolve_resume_decisions(
        self,
        workflow: Workflow,
        state: RunState,
        supplied: dict[str, Any],
        gates: Sequence[StageGateState],
        patch_answers: Sequence[tuple[CheckpointState, str]],
    ) -> dict[str, Any]:
        """Resolve observed gates and return overrides that still need persisting."""
        fields_by_stage = {s.stage_id: s.inputs for s in get_stage_fields(workflow, self.registry)}
        remaining = dict(supplied)
        submissions = []
        partials = []
        for gate in gates:
            current = state.stage_gates.get(gate.stage_id)
            if (
                not current
                or current.occurrence_id != gate.occurrence_id
                or current.status != StageGateStatus.WAITING
            ):
                raise StoreError(f"Stage {gate.stage_id!r} gate is already closed")
            fields = gate.fields or fields_by_stage.get(gate.stage_id, [])
            values: dict[str, Any] = {}
            sources: dict[str, InputSource] = {}
            submitted = {}
            if gate.kind == StageGateKind.INPUT:
                submitted = {
                    f.ref[1:]: supplied[f.ref[1:]] for f in fields if f.ref[1:] in supplied
                }
                if not submitted:
                    continue
                values, sources = resolve_stage_inputs(
                    fields,
                    submitted,
                    state.run_inputs,
                    self.store.workspace_root,
                    source="cli",
                    allow_missing=True,
                )
                for key in submitted:
                    remaining.pop(key)
                if any(needs_value(f, values) for f in fields):
                    partials.append((gate, submitted))
                    continue
            submissions.append((gate, values, sources, submitted))

        open_patches = {
            cp.occurrence_id
            for cp in state.checkpoints
            if cp.answer is None and cp.graph_patch is not None
        }
        for cp, _ in patch_answers:
            if cp.occurrence_id not in open_patches:
                raise StoreError(
                    f"Patch checkpoint {cp.node_id}.{cp.checkpoint_id} is already closed"
                )

        for gate, submitted in partials:
            self.store.update_run_inputs(
                state.id, submitted, sources={k: "cli" for k in submitted}, waiting_gate=gate
            )
        for gate, values, sources, submitted in submissions:
            if not self.store.approve_stage_gate(
                state.id,
                gate.stage_id,
                kind=gate.kind,
                occurrence_id=gate.occurrence_id,
                inputs=values,
                sources=sources,
                submitted=submitted,
                source="cli",
                allow_retry=False,
            ):
                raise StoreError(f"Stage {gate.stage_id!r} gate is already closed")
        for cp, answer in patch_answers:
            if not self.store.answer_checkpoint(
                state.id,
                cp.node_id,
                cp.checkpoint_id,
                answer,
                occurrence_id=cp.occurrence_id,
                source="cli",
                allow_retry=False,
            ):
                raise StoreError(
                    f"Patch checkpoint {cp.node_id}.{cp.checkpoint_id} is already closed"
                )
        return remaining

    async def claim_resume(self, run_id: str, *, automatic: bool = False) -> str:
        acquire = asyncio.create_task(
            asyncio.to_thread(
                self.store.claim_run, run_id, "auto_resume" if automatic else "resume"
            )
        )
        try:
            return await asyncio.shield(acquire)
        except asyncio.CancelledError:
            # A canceled request can still win the SQLite transaction in its thread.
            token = await acquire
            self.store.release_ownership(run_id, token)
            raise

    async def resume(
        self,
        run_id: str,
        *,
        options: SchedulerOptions | None = None,
        gates: Sequence[StageGateState] = (),
        patch_answers: Sequence[tuple[CheckpointState, str]] = (),
        observed_answers: Mapping[str, str] | None = None,
        claim: str | None = None,
        prepared: Workflow | None = None,
    ) -> RunState:
        """Resume an existing failed, canceled, or waiting run, taking ownership."""
        resolved_id = run_id
        if claim is None:
            await asyncio.to_thread(self.store.reconcile_dead_owners)
            resolved_id = await asyncio.to_thread(self.store.resolve_run_id, run_id)
            claim = await self.claim_resume(resolved_id)
        try:
            return await self._resume_claimed(
                resolved_id,
                claim,
                options or SchedulerOptions(),
                gates,
                patch_answers,
                observed_answers,
                prepared,
            )
        finally:
            await asyncio.to_thread(self.store.release_ownership, resolved_id, claim)

    def _review_revision(self, op: str) -> list[str] | None:
        try:
            return revision(PackRegistry(self.store.workspace_root), op)
        except ReviewChanged:
            return None

    def _changed_review_nodes(self, workflow: Workflow, state: RunState) -> set[str]:
        waiting = [
            cp
            for cp in state.checkpoints
            if cp.typed and state.nodes[cp.node_id].status == NodeStatus.WAITING_FOR_USER
        ]
        if not waiting:
            return set()
        registry = PackRegistry(self.store.workspace_root)
        ancestors = compute_ancestors(workflow)
        stale = set()
        checked: set[str] = set()
        for cp in waiting:
            assert cp.typed is not None
            try:
                current_rev = revision(registry, cp.typed["op"])
            except ReviewChanged:
                stale.add(cp.node_id)
                continue
            if current_rev != cp.typed["revision"]:
                stale.add(cp.node_id)
            for nid in ancestors.get(cp.node_id, set()) - checked:
                checked.add(nid)
                node = state.nodes[nid]
                directory = self.store.node_dir(state.id, nid)
                if node.status == NodeStatus.SUCCESS and node.cache_key:
                    inputs = InputsManifest.from_json((directory / "inputs.json").read_bytes())
                    current = self._compute_node_cache_key(
                        workflow.nodes[nid], inputs, SourceHashCache()
                    )
                    if current != node.cache_key:
                        stale.add(nid)
        return stale

    async def _resume_claimed(
        self,
        resolved_id: str,
        claim: str,
        base_opts: SchedulerOptions,
        gates: Sequence[StageGateState],
        patch_answers: Sequence[tuple[CheckpointState, str]],
        observed_answers: Mapping[str, str] | None,
        prepared: Workflow | None,
    ) -> RunState:
        claimed_state = await asyncio.to_thread(
            self.store.get_run_state, resolved_id, owner_token=claim
        )
        if claimed_state is None:
            raise RunNotFoundError(f"No run matching {resolved_id!r}")
        if observed_answers:
            current = {
                f"{cp.node_id}.{cp.checkpoint_id}": cp.occurrence_id
                for cp in claimed_state.checkpoints
            }
            for key, occurrence in observed_answers.items():
                if current.get(key) != occurrence:
                    raise StoreError(f"Checkpoint {key!r} belongs to a different occurrence")
        for key, value in base_opts.run_inputs.items():
            node = claimed_state.nodes.get(key.partition(".")[0])
            if (
                node
                and node.status == NodeStatus.SUCCESS
                and (key not in claimed_state.run_inputs or claimed_state.run_inputs[key] != value)
            ):
                raise StoreError(f"Cannot change {key!r} on a completed node")
        if prepared is None:
            prepared = await self.prepare_resume(resolved_id, claimed_state, base_opts)
        workflow = prepared
        stale_nodes = await asyncio.to_thread(self._changed_review_nodes, workflow, claimed_state)
        if stale_nodes:
            roots = sorted(stale_nodes)
            affected = sorted(
                stale_nodes
                | {
                    nid
                    for nid, ancestors in compute_ancestors(workflow).items()
                    if ancestors & stale_nodes
                }
            )
            application = ResetApplication(
                reset_id=secrets.token_hex(32),
                detail=NodeResetDetail(roots=roots, affected_nodes=affected),
                input_fields={},
                approvals=[],
                created_at=time.time(),
            )
            await asyncio.to_thread(self.store.apply_node_reset, resolved_id, claim, application)
            base_opts = replace(
                base_opts,
                answers={
                    k: v
                    for k, v in base_opts.answers.items()
                    if k.partition(".")[0] not in affected
                },
            )
        existing_state = await asyncio.to_thread(self.store.begin_resume, resolved_id, claim)
        try:
            if gates or patch_answers:
                remaining = await asyncio.to_thread(
                    self._resolve_resume_decisions,
                    workflow,
                    existing_state,
                    base_opts.run_inputs,
                    gates,
                    patch_answers,
                )
                base_opts = replace(base_opts, run_inputs=remaining)
                refreshed = await asyncio.to_thread(self.store.get_run_state, resolved_id)
                assert refreshed is not None
                existing_state = refreshed
        except (StoreError, StageInputError):
            await asyncio.to_thread(
                self.store.update_run_status,
                resolved_id,
                claimed_state.status,
                finished_at=claimed_state.finished_at,
                error=claimed_state.error,
            )
            raise

        merged_inputs = dict(existing_state.run_inputs)
        merged_inputs.update(base_opts.run_inputs)
        if base_opts.agent_provider is not None:
            prov_str = (
                base_opts.agent_provider.value
                if isinstance(base_opts.agent_provider, AgentProvider)
                else str(base_opts.agent_provider)
            )
            merged_inputs["__agent_provider__"] = prov_str
        if base_opts.agent_model is not None:
            merged_inputs["__agent_model__"] = base_opts.agent_model
        if base_opts.max_injected_nodes is not None:
            merged_inputs["__max_injected_nodes__"] = base_opts.max_injected_nodes
        origins: dict[str, InputSource] = {key: "cli" for key in base_opts.run_inputs if "." in key}
        changed_inputs = {
            key: value
            for key, value in merged_inputs.items()
            if key in base_opts.run_inputs
            or key not in existing_state.run_inputs
            or value != existing_state.run_inputs[key]
        }
        if changed_inputs:
            merged_inputs = await asyncio.to_thread(
                self.store.update_run_inputs, resolved_id, changed_inputs, sources=origins
            )
        no_cache = base_opts.no_cache
        if no_cache is None:
            bypass_cache, reset_fields = await asyncio.to_thread(
                self.store.reset_execution_state, resolved_id
            )
            no_cache = not (
                bypass_cache
                or reset_fields
                or any(d.kind == "node_reset" for d in existing_state.decisions)
            )
        merged_opts = replace(
            base_opts,
            no_cache=no_cache,
            input_review_mode=existing_state.input_review_mode,
            run_inputs=merged_inputs,
        )
        return await self._execute_claimed(
            workflow, resolved_id, merged_opts, existing_state, resume=True, owner_token=claim
        )

    async def prepare_resume(
        self, run_id: str, state: RunState, opts: SchedulerOptions
    ) -> Workflow:
        refresh = getattr(self.registry, "refresh", None)
        if callable(refresh):
            await asyncio.to_thread(refresh)
        prepare = asyncio.create_task(
            self.validate_and_prepare_resume_snapshot(
                run_id, state, max_injected_nodes=opts.max_injected_nodes
            )
        )
        # Snapshot recovery writes from worker threads. Finish those writes under the claim
        # even if the HTTP request or scheduler is canceled during preparation.
        try:
            workflow, _ = await asyncio.shield(prepare)
        except asyncio.CancelledError:
            await prepare
            raise
        return workflow

    async def run(
        self,
        workflow: Workflow,
        *,
        workflow_path: str = "workflow.yaml",
        workflow_bytes: bytes | None = None,
        layout_bytes: bytes | None = None,
        run_id: str | None = None,
        resume: bool = False,
        claim: str | None = None,
        options: SchedulerOptions | None = None,
    ) -> RunState:
        """Schedule and run ``workflow``, writing statuses and events to ``self.store``."""
        if resume:
            if run_id is None:
                raise ValueError("run_id is required when resume=True")
            return await self.resume(run_id, options=options)
        token = claim or secrets.token_hex(16)
        active_id = run_id or generate_run_id()
        opts = options or SchedulerOptions()
        effective_run_inputs = dict(opts.run_inputs)
        if opts.agent_provider is not None:
            prov_str = (
                opts.agent_provider.value
                if isinstance(opts.agent_provider, AgentProvider)
                else str(opts.agent_provider)
            )
            effective_run_inputs["__agent_provider__"] = prov_str
        if opts.agent_model is not None:
            effective_run_inputs["__agent_model__"] = opts.agent_model
        if opts.max_injected_nodes is not None:
            effective_run_inputs["__max_injected_nodes__"] = opts.max_injected_nodes
        if effective_run_inputs != opts.run_inputs:
            opts = replace(opts, run_inputs=effective_run_inputs)
        try:
            existing_state = None
            if claim is not None:
                existing_state = self.store.get_run_state(active_id, owner_token=claim)
                if existing_state is None:
                    raise RunNotFoundError(f"No run matching {active_id!r}")
            else:
                if workflow_bytes is None:
                    from plynx.server.routes.workflows import dump_workflow_yaml

                    workflow_bytes = dump_workflow_yaml(workflow)
                values, sources = launch_inputs(
                    get_stage_fields(workflow, self.registry),
                    opts.run_inputs,
                    self.store.workspace_root,
                    "cli",
                    None,
                    opts.input_review_mode,
                )
                opts = replace(opts, run_inputs=values)
                await asyncio.to_thread(
                    self.store.create_run,
                    input_review_mode=opts.input_review_mode,
                    input_sources={
                        k: v for k, v in sources.items() if not k.startswith("__") or "." in k
                    },
                    workflow_path=workflow_path,
                    workflow_bytes=workflow_bytes,
                    layout_bytes=layout_bytes,
                    node_ids=execution_node_ids(workflow),
                    run_inputs=opts.run_inputs,
                    run_id=active_id,
                    owner_token=token,
                    title=opts.title,
                )
            return await self._execute_claimed(
                workflow, active_id, opts, existing_state, resume=False, owner_token=token
            )
        finally:
            await asyncio.to_thread(self.store.release_ownership, active_id, token)

    async def _execute_claimed(
        self,
        workflow: Workflow,
        run_id: str,
        opts: SchedulerOptions,
        existing_state: RunState | None,
        *,
        resume: bool,
        owner_token: str | None,
    ) -> RunState:
        ws_concurrency = load_workspace_config(self.store.workspace_root).concurrency
        concurrency = (
            opts.concurrency or workflow.concurrency or ws_concurrency or (os.cpu_count() or 1)
        )
        if concurrency < 1:
            concurrency = 1

        execution = _RunExecution(self, workflow, run_id, concurrency, opts, owner_token)
        try:
            status, run_error = await execution.execute(
                resume=resume, existing_state=existing_state
            )
        except asyncio.CancelledError:
            tasks = [*execution.running_tasks, *execution.gate_tasks]
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            raise
        except Exception as exc:
            tasks = [*execution.running_tasks, *execution.gate_tasks]
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            error = f"Unexpected engine error: {type(exc).__name__}: {exc}"
            finished = time.time()
            for nid, node_status in execution.node_statuses.items():
                if node_status in (NodeStatus.RUNNING, NodeStatus.BUILDING_ENVIRONMENT):
                    await execution._emit_node_status(
                        nid,
                        NodeStatus.FAILED,
                        attempt=execution.node_attempts[nid],
                        error=error,
                        finished_at=finished,
                    )
            await _await_finalizer(
                asyncio.to_thread(execution._commit_final_status, RunStatus.FAILED, error, finished)
            )
            raise

        final_state = await _await_finalizer(
            asyncio.to_thread(execution._finalize_run, status, run_error)
        )
        await asyncio.to_thread(delete_abandoned_items, self.store)
        await asyncio.to_thread(
            enforce_cache_budget,
            self.store.workspace_root,
            store=self.store,
            blob_store=self.blob_store,
        )
        if (
            status == RunStatus.WAITING_FOR_USER
            and run_id not in self._stale_review_retries
            and bool(await asyncio.to_thread(self._changed_review_nodes, workflow, final_state))
        ):
            self._stale_review_retries.add(run_id)
            try:
                return await self.resume(run_id, options=opts)
            except RunOwnershipError:
                pass
            finally:
                self._stale_review_retries.discard(run_id)
        return final_state

    def _build_inputs_manifest(
        self,
        run_id: str,
        node_id: str,
        spec: NodeSpec,
        completed_outputs: Mapping[str, Mapping[str, ResultValue | OutputValue]],
        opts: SchedulerOptions,
        resolved_answers: Mapping[str, CheckpointAnswer],
        workflow: Workflow | None = None,
    ) -> InputsManifest:
        dst_node_dir = self.store.node_dir(run_id, node_id)
        state = self.store.get_run_state(run_id)
        db_checkpoints = state.checkpoints if state is not None else None
        wf_prov = workflow.agent.provider if workflow is not None and workflow.agent else None
        wf_model = workflow.agent.model if workflow is not None and workflow.agent else None
        return materialize_inputs(
            node_id=node_id,
            spec=spec,
            dst_node_dir=dst_node_dir,
            completed_outputs=completed_outputs,
            blob_store=self.blob_store,
            workspace_root=self.store.workspace_root,
            registry=self.registry,
            run_inputs=opts.run_inputs,
            # Let validator prompts enter decision history before consuming CLI answers.
            answers={} if is_stage_validator_node_id(node_id) else resolved_answers,
            db_checkpoints=db_checkpoints,
            input_sources=state.input_sources if state is not None else None,
            workflow_agent_provider=wf_prov,
            workflow_agent_model=wf_model,
            cli_agent_provider=opts.agent_provider,
            cli_agent_model=opts.agent_model,
        )

    def _op_source(self, spec: NodeSpec) -> tuple[Path, Path | None] | None:
        """Return the source file and pack directory of an operation."""
        op_entry = self.registry.get(spec.op)
        if op_entry is None:
            return None
        source_file = (self.store.workspace_root / op_entry.source).resolve()
        if not source_file.is_file():
            return None
        pack_dir = None
        if hasattr(self.registry, "discovered_packs"):
            discovered = self.registry.discovered_packs
            packs_dict = discovered() if callable(discovered) else discovered
            if isinstance(packs_dict, dict):
                pack_dir = packs_dict.get(op_entry.pack)
        return source_file, pack_dir

    def _op_digests(self, spec: NodeSpec, source_hash_cache: SourceHashCache) -> tuple[str, str]:
        """Return the code and dependency digests of an operation."""
        source = self._op_source(spec)
        if source is None:
            return "00" * 32, ""
        source_file, pack_dir = source
        return source_hash_cache.digests(source_file, pack_dir, None, spec.op)

    def _compute_node_cache_key(
        self,
        spec: NodeSpec,
        inputs: InputsManifest,
        source_hash_cache: SourceHashCache,
    ) -> str:
        source = self._op_source(spec)
        if source is not None:
            source_file, pack_dir = source
            return compute_cache_key(
                op_entrypoint=spec.op,
                op_source_file=source_file,
                inputs=inputs,
                pack_dir=pack_dir,
                source_cache=source_hash_cache,
            )

        file_and_dir = {
            k: v.sha256 if isinstance(v, InputFileValue) else v.tree_sha256
            for k, v in inputs.inputs.items()
            if not isinstance(v, ScalarValue)
        }
        scalars = {k: v.value for k, v in inputs.inputs.items() if isinstance(v, ScalarValue)}
        return compute_cache_key_raw(
            op_entrypoint=spec.op,
            file_sha256="00" * 32,
            uv_lock_sha256="",
            inputs_hash=compute_inputs_hash(file_and_dir),
            params_hash=compute_params_hash(
                scalars,
                checkpoint_answers=inputs.checkpoint_answers,
                allow_graph_edits=inputs.allow_graph_edits,
            ),
        )

    def _lookup_cache(self, cache_key: str) -> ResultManifest | None:
        raw_json = self.store.get_cache_entry(cache_key)
        if raw_json is None:
            return None
        try:
            manifest = ResultManifest.from_json(raw_json)
        except Exception:
            return None

        return manifest if self.blob_store.has_result_outputs(manifest) else None

    def _ingest_and_write_result(
        self,
        node_dir: Path,
        result: NodeResult,
        outs: Mapping[str, OutputValue],
        cache_key: str,
        *,
        is_cacheable: bool = True,
    ) -> ResultManifest:
        result_outputs = ingest_outputs(
            outs,
            node_dir=node_dir,
            blob_store=self.blob_store,
        )
        result_manifest = ResultManifest(
            status="SUCCESS",
            cache_key=cache_key,
            cache_hit=False,
            started_at=result.started_at,
            finished_at=result.finished_at,
            outputs=result_outputs,
            warnings=list(result.outputs.warnings) if result.outputs is not None else [],
            run_title=result.outputs.run_title if result.outputs is not None else None,
        )
        write_result_manifest(node_dir, result_manifest)
        if is_cacheable:
            self.store.put_cache_entry(cache_key, result_manifest.to_json())
        return result_manifest

    async def _record_answer_first_wins(
        self,
        run_id: str,
        node_id: str,
        checkpoint_id: str,
        candidate: str,
        occurrence_id: str | None,
    ) -> str | None:
        won = await asyncio.to_thread(
            self.store.answer_checkpoint,
            run_id,
            node_id,
            checkpoint_id,
            candidate,
            occurrence_id=occurrence_id,
            source="cli",
        )
        if won:
            return candidate
        existing = await asyncio.to_thread(
            self.store.get_checkpoint,
            run_id,
            node_id,
            checkpoint_id,
        )
        if (
            existing is not None
            and existing.occurrence_id == occurrence_id
            and existing.answer is not None
        ):
            return existing.answer
        return None

    async def _resolve_checkpoint_answer(
        self,
        run_id: str,
        node_id: str,
        cp: CheckpointManifest,
        opts: SchedulerOptions,
        resolved_answers: Mapping[str, CheckpointAnswer],
        *,
        occurrence_id: str | None,
        already_passed: bool = False,
        cancel_event: asyncio.Event | None = None,
    ) -> str | None:
        if cancel_event is not None and cancel_event.is_set():
            return None

        existing = await asyncio.to_thread(
            self.store.get_checkpoint,
            run_id,
            node_id,
            cp.checkpoint_id,
        )
        if (
            existing is not None
            and existing.occurrence_id == occurrence_id
            and existing.answer is not None
        ):
            return existing.answer

        key = f"{node_id}.{cp.checkpoint_id}"
        if (cp.typed is not None or not already_passed) and key in resolved_answers:
            encoded = _encode_answer(cp, resolved_answers[key])
            if encoded is not None:
                try:
                    return await self._record_answer_first_wins(
                        run_id,
                        node_id,
                        cp.checkpoint_id,
                        encoded,
                        occurrence_id,
                    )
                except (ValueError, RuntimeError) as exc:
                    print(f"Checkpoint {key}: {exc}", file=sys.stderr)

        if opts.non_interactive:
            return None

        poll_sleep = max(opts.poll_interval, 0.005)

        async def _poll_db_answer() -> str | None:
            next_check = time.monotonic() + 1
            while True:
                await asyncio.sleep(poll_sleep)
                if await asyncio.to_thread(self.store.handoff_requested, run_id):
                    return None
                if cp.typed and time.monotonic() >= next_check:
                    installed = await asyncio.to_thread(self._review_revision, cp.typed["op"])
                    if installed != cp.typed["revision"]:
                        return None
                    next_check = time.monotonic() + 1
                row = await asyncio.to_thread(
                    self.store.get_checkpoint,
                    run_id,
                    node_id,
                    cp.checkpoint_id,
                )
                if (
                    row is not None
                    and row.occurrence_id == occurrence_id
                    and row.answer is not None
                ):
                    return row.answer

        poll_task: asyncio.Task[str | None] = asyncio.create_task(_poll_db_answer())
        cb_task: asyncio.Task[str | None] | None = None
        cancel_task: asyncio.Task[bool] | None = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )

        if opts.checkpoint_callback is not None:
            callback = opts.checkpoint_callback

            async def _invoke_callback() -> str | None:
                while True:
                    result = callback(node_id, cp.checkpoint_id, cp)
                    candidate = await result if isinstance(result, Awaitable) else result
                    if candidate is None:
                        return None
                    try:
                        return await self._record_answer_first_wins(
                            run_id, node_id, cp.checkpoint_id, candidate, occurrence_id
                        )
                    except ValueError as exc:
                        print(f"Checkpoint {key}: {exc}", file=sys.stderr)
                    except RuntimeError as exc:
                        print(f"Checkpoint {key}: {exc}", file=sys.stderr)
                        return None

            cb_task = asyncio.create_task(_invoke_callback())

        wait_set: set[asyncio.Task[Any]] = {poll_task}
        if cb_task is not None:
            wait_set.add(cb_task)
        if cancel_task is not None:
            wait_set.add(cancel_task)

        try:
            done, pending = await asyncio.wait(
                wait_set,
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p_task in pending:
                p_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await p_task

            if cancel_task is not None and cancel_task in done and not cancel_task.cancelled():
                return None

            if poll_task in done and not poll_task.cancelled():
                return poll_task.result()

            if cb_task is not None and cb_task in done and not cb_task.cancelled():
                cb_ans = cb_task.result()
                if cb_ans is None:
                    latest = await asyncio.to_thread(
                        self.store.get_checkpoint,
                        run_id,
                        node_id,
                        cp.checkpoint_id,
                    )
                    return latest.answer if latest is not None else None
                return cb_ans
            return None
        finally:
            for task in wait_set:
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

    async def _wait_and_resolve_gate(
        self,
        run_id: str,
        stage_id: str,
        kind: StageGateKind,
        occurrence_id: str,
        opts: SchedulerOptions,
        cancel_event: asyncio.Event | None,
        cb_coro: Callable[[], Coroutine[Any, Any, Any]] | None,
        on_cb_result: Callable[[Any], Awaitable[bool]] | None,
    ) -> bool:
        if cancel_event is not None and cancel_event.is_set():
            return False

        existing = await asyncio.to_thread(
            self.store.get_stage_gate,
            run_id,
            stage_id,
            kind=kind,
        )
        if existing is None or existing.occurrence_id != occurrence_id:
            return False
        if existing.status == StageGateStatus.APPROVED:
            return True

        if opts.non_interactive:
            return False

        poll_sleep = max(opts.poll_interval, 0.005)

        async def _poll_db_gate() -> bool:
            while True:
                await asyncio.sleep(poll_sleep)
                if await asyncio.to_thread(self.store.handoff_requested, run_id):
                    return False
                row = await asyncio.to_thread(
                    self.store.get_stage_gate,
                    run_id,
                    stage_id,
                    kind=kind,
                )
                if row is None or row.occurrence_id != occurrence_id:
                    return False
                if row.status == StageGateStatus.APPROVED:
                    return True

        poll_task: asyncio.Task[bool] = asyncio.create_task(_poll_db_gate())
        cb_task: asyncio.Task[Any] | None = (
            asyncio.create_task(cb_coro()) if cb_coro is not None else None
        )
        cancel_task: asyncio.Task[bool] | None = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )

        wait_set: set[asyncio.Task[Any]] = {poll_task}
        if cb_task is not None:
            wait_set.add(cb_task)
        if cancel_task is not None:
            wait_set.add(cancel_task)

        try:
            done, pending = await asyncio.wait(wait_set, return_when=asyncio.FIRST_COMPLETED)
            for p_task in pending:
                p_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await p_task

            if cancel_task is not None and cancel_task in done and not cancel_task.cancelled():
                return False
            if poll_task in done and not poll_task.cancelled():
                return poll_task.result()
            if (
                cb_task is not None
                and cb_task in done
                and not cb_task.cancelled()
                and on_cb_result is not None
            ):
                return await on_cb_result(cb_task.result())
            return False
        finally:
            for task in wait_set:
                if not task.done():
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await task

    async def _resolve_stage_inputs(
        self,
        run_id: str,
        stage_id: str,
        title: str,
        occurrence_id: str,
        fields: list[StageInputField],
        opts: SchedulerOptions,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> bool:
        cb_coro: Callable[[], Coroutine[Any, Any, Any]] | None = None
        on_cb_result: Callable[[Any], Awaitable[bool]] | None = None
        if opts.stage_inputs_callback is not None:
            callback = opts.stage_inputs_callback

            async def _invoke() -> dict[str, Any] | None:
                maybe_coro = callback(stage_id, title, fields)
                if isinstance(maybe_coro, Awaitable):
                    return await maybe_coro
                return maybe_coro

            async def _handle(provided: Any) -> bool:
                if provided is not None:
                    values, sources = resolve_stage_inputs(
                        fields,
                        provided,
                        opts.run_inputs,
                        self.store.workspace_root,
                        source="stage",
                    )
                    if await asyncio.to_thread(
                        self.store.approve_stage_gate,
                        run_id,
                        stage_id,
                        kind=StageGateKind.INPUT,
                        occurrence_id=occurrence_id,
                        inputs=values,
                        sources=sources,
                        submitted=provided,
                        source="cli",
                    ):
                        return True
                latest = await asyncio.to_thread(
                    self.store.get_stage_gate,
                    run_id,
                    stage_id,
                    kind=StageGateKind.INPUT,
                )
                return (
                    latest is not None
                    and latest.occurrence_id == occurrence_id
                    and latest.status == StageGateStatus.APPROVED
                )

            cb_coro = _invoke
            on_cb_result = _handle

        return await self._wait_and_resolve_gate(
            run_id,
            stage_id,
            StageGateKind.INPUT,
            occurrence_id,
            opts,
            cancel_event,
            cb_coro,
            on_cb_result,
        )

    async def _resolve_stage_approval(
        self,
        run_id: str,
        stage_id: str,
        title: str,
        occurrence_id: str,
        opts: SchedulerOptions,
        *,
        cancel_event: asyncio.Event | None = None,
    ) -> bool:
        cb_coro: Callable[[], Coroutine[Any, Any, Any]] | None = None
        on_cb_result: Callable[[Any], Awaitable[bool]] | None = None
        if opts.stage_approval_callback is not None:
            callback = opts.stage_approval_callback

            async def _invoke() -> bool:
                maybe_coro = callback(stage_id, title)
                if isinstance(maybe_coro, Awaitable):
                    return bool(await maybe_coro)
                return bool(maybe_coro)

            async def _handle(approved: Any) -> bool:
                if approved and await asyncio.to_thread(
                    self.store.approve_stage_gate,
                    run_id,
                    stage_id,
                    kind=StageGateKind.APPROVAL,
                    occurrence_id=occurrence_id,
                    source="cli",
                ):
                    return True
                latest = await asyncio.to_thread(
                    self.store.get_stage_gate,
                    run_id,
                    stage_id,
                    kind=StageGateKind.APPROVAL,
                )
                return (
                    latest is not None
                    and latest.occurrence_id == occurrence_id
                    and latest.status == StageGateStatus.APPROVED
                )

            cb_coro = _invoke
            on_cb_result = _handle

        return await self._wait_and_resolve_gate(
            run_id,
            stage_id,
            StageGateKind.APPROVAL,
            occurrence_id,
            opts,
            cancel_event,
            cb_coro,
            on_cb_result,
        )

    @staticmethod
    def _compute_final_run_status(
        node_statuses: Mapping[str, NodeStatus],
        *,
        has_waiting_gate: bool = False,
    ) -> RunStatus:
        statuses = set(node_statuses.values())
        if NodeStatus.CANCELED in statuses:
            return RunStatus.CANCELED
        if NodeStatus.FAILED in statuses:
            return RunStatus.FAILED
        if NodeStatus.WAITING_FOR_USER in statuses or has_waiting_gate:
            return RunStatus.WAITING_FOR_USER
        return RunStatus.SUCCESS
