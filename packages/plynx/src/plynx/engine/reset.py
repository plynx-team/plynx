"""Plan and confirm an in-place reset against a run's accepted graph."""

from __future__ import annotations

import secrets
import time
from collections.abc import Sequence
from pathlib import Path

from plynx_sdk.protocol import SideEffect

from plynx.api_models import (
    NodeStatus,
    ResetPlan,
    ResetReceipt,
    ResetRequest,
    ResetWrite,
    RunState,
    RunStatus,
    StageInputField,
)
from plynx.registry import OpRegistry
from plynx.store.decisions import fingerprint
from plynx.store.reset import apply_reset, start_reset
from plynx.store.run_store import RunNotFoundError, RunOwnershipError, RunStore, StoreError
from plynx.workflow.models import NodeRef, parse_workflow_yaml, stage_validator_node_id
from plynx.workflow.mutation import compute_ancestors
from plynx.workflow.validator import get_stage_fields


class ResetSelectionError(StoreError):
    """The reset selection cannot be resolved against the accepted graph."""


class ResetConflict(StoreError):
    """The confirmation needs a fresh preview or write acknowledgement."""


def _plan_reset(
    store: RunStore, registry: OpRegistry, state: RunState, selected: Sequence[str]
) -> tuple[ResetPlan, dict[str, list[StageInputField]]]:
    if state.status not in (
        RunStatus.WAITING_FOR_USER,
        RunStatus.FAILED,
        RunStatus.CANCELED,
        RunStatus.SUCCESS,
    ):
        raise RunOwnershipError(f"Run {state.id!r} is {state.status.value.lower()}")
    if any(
        n.status in (NodeStatus.RUNNING, NodeStatus.BUILDING_ENVIRONMENT)
        for n in state.nodes.values()
    ):
        raise RunOwnershipError(f"Run {state.id!r} has active work")
    if not selected:
        raise ResetSelectionError("Select at least one node to reset")

    run_dir = store.run_dir(state.id)
    accepted = run_dir / ".workflow.accepted.yaml"
    if (run_dir / ".patch-application.json").exists():
        raise RunOwnershipError(
            "Resume this run to finish the accepted graph patch before resetting"
        )
    try:
        raw = (accepted if accepted.is_file() else run_dir / "workflow.snapshot.yaml").read_bytes()
        workflow = parse_workflow_yaml(raw, default_name=Path(state.workflow_path).stem)
    except (OSError, ValueError) as exc:
        raise ResetSelectionError(f"Cannot read the accepted workflow snapshot: {exc}") from exc

    active = {
        nid: node
        for nid, node in workflow.nodes.items()
        if not (node.meta and node.meta.superseded_by)
    }
    validators = {
        stage_validator_node_id(sid): (sid, stage.validator)
        for sid, stage in workflow.stages.items()
        if stage.validator is not None
    }
    unknown = set(selected) - active.keys() - validators.keys()
    if unknown:
        raise ResetSelectionError(f"Unknown or superseded nodes: {', '.join(sorted(unknown))}")

    ancestors = compute_ancestors(workflow.model_copy(update={"nodes": active}))
    roots = set(selected)
    roots -= {nid for nid in roots if ancestors.get(nid, set()) & roots}
    affected = {nid for nid, deps in ancestors.items() if nid in roots or deps & roots}
    stages = {active[nid].stage for nid in affected}
    affected_validators = {
        nid
        for nid, (sid, spec) in validators.items()
        if nid in roots
        or sid in stages
        or any(
            isinstance(value, NodeRef) and value.from_node in affected
            for value in spec.inputs.values()
        )
    }
    stages.update(validators[nid][0] for nid in affected_validators)
    affected.update(affected_validators)

    stage_fields = get_stage_fields(workflow, registry)
    stage_inputs = {
        stage.stage_id: fields
        for stage in stage_fields
        if (fields := [field for field in stage.inputs if field.node_id in affected])
    }
    legacy_gate_ids = {
        d.stage_id
        for d in state.decisions
        if d.kind == "input" and d.outcome == "open" and not d.fields
    }
    legacy_fields = {
        stage.stage_id: stage.inputs
        for stage in stage_fields
        if stage.stage_id in stage_inputs and stage.stage_id in legacy_gate_ids
    }
    writes = []
    for nid in sorted(affected):
        op = active[nid].op if nid in active else validators[nid][1].op
        entry = registry.get(op)
        if entry is None:
            raise ResetSelectionError(f"Operation {op!r} is unavailable for node {nid!r}")
        if entry.side_effects == SideEffect.WRITE:
            writes.append(ResetWrite(node_id=nid, op=op))
    plan = ResetPlan(
        plan_id="",
        roots=sorted(roots),
        downstream=sorted(affected - roots - affected_validators),
        validators=sorted(affected_validators - roots),
        stage_inputs=stage_inputs,
        approvals=[
            sid
            for sid, stage in workflow.stages.items()
            if sid in stages and stage.require_approval
        ],
        writes=writes,
    )
    plan.plan_id = fingerprint(
        [
            state.model_dump(
                mode="json",
                exclude={"owner_pid", "workflow_snapshot", "layout_snapshot", "recorded_ports"},
            ),
            raw.decode(),
            plan.model_dump(mode="json"),
            {
                sid: [field.model_dump(mode="json") for field in fields]
                for sid, fields in legacy_fields.items()
            },
        ]
    )
    return plan, legacy_fields


def preview_reset(
    store: RunStore, registry: OpRegistry, run_id: str, nodes: Sequence[str]
) -> ResetPlan:
    """Compute a read-only plan from the current run and its accepted workflow."""
    with store.read_attempt_files(run_id):
        state = store.get_run_state_from_disk(run_id)
        if state is None:
            raise RunNotFoundError(f"Run {run_id!r} not found")
        return _plan_reset(store, registry, state, nodes)[0]


def reset_run(
    store: RunStore, registry: OpRegistry, run_id: str, request: ResetRequest, *, source: str
) -> ResetReceipt:
    """Apply a confirmed plan, leaving the same run idle for explicit resume."""

    def confirmed(state: RunState) -> tuple[ResetReceipt, dict[str, list[StageInputField]]]:
        legacy_fields: dict[str, list[StageInputField]] = {}
        for decision in state.decisions:
            plan = decision.reset
            if decision.kind == "node_reset" and plan and plan.plan_id == request.plan_id:
                if not set(plan.roots) <= set(request.nodes) <= set(plan.roots + plan.downstream):
                    raise ResetConflict("Reset selection differs from the confirmed plan")
                receipt = ResetReceipt(run_id=run_id, reset_id=decision.occurrence_id, plan=plan)
                break
        else:
            try:
                plan, legacy_fields = _plan_reset(store, registry, state, request.nodes)
            except ResetSelectionError as exc:
                raise ResetConflict(f"Reset preview is stale. Preview again. {exc}") from exc
            if plan.plan_id != request.plan_id:
                raise ResetConflict("Reset preview is stale. Preview again.")
            receipt = ResetReceipt(run_id=run_id, reset_id=secrets.token_hex(16), plan=plan)
        if plan.writes and not request.acknowledge_writes:
            raise ResetConflict(
                "Acknowledge that rerunning the listed operations can repeat external writes"
            )
        return receipt, legacy_fields

    state = store.get_run_state(run_id)
    if state is None:
        raise RunNotFoundError(f"Run {run_id!r} not found")
    initial, _ = confirmed(state)
    if any(d.occurrence_id == initial.reset_id for d in state.decisions):
        return initial

    token = f"reset:{secrets.token_hex(16)}"
    deadline = time.monotonic() + 3
    try:
        while not store.acquire_claim(run_id, token):
            if time.monotonic() >= deadline:
                raise RunOwnershipError(f"Run {run_id!r} did not release its waiting scheduler")
            time.sleep(0.05)
        with store.attempt_files():
            state = store.get_run_state_from_disk(run_id)
            assert state is not None
            receipt, legacy_fields = confirmed(state)
            if not any(d.occurrence_id == receipt.reset_id for d in state.decisions):
                journal = start_reset(store, receipt, source, legacy_fields)
                apply_reset(store, journal, token)
            store.release_claim(run_id, token)
            return receipt
    finally:
        store.release_claim(run_id, token)
