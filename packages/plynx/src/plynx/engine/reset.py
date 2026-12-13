"""Plan and apply a durable reset to an idle run."""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from plynx_sdk.protocol import SideEffect

from plynx.api_models import (
    DecisionOccurrence,
    NodeResetDetail,
    NodeStatus,
    ResetPlan,
    ResetWrite,
    RunStatus,
)
from plynx.registry import OpRegistry
from plynx.store import RunNotFoundError, RunOwnershipError, RunStore
from plynx.store.decisions import fingerprint
from plynx.store.node_reset import ResetApplication
from plynx.workflow.models import NodeRef, stage_validator_node_id
from plynx.workflow.mutation import compute_ancestors
from plynx.workflow.validator import get_stage_fields


class ResetPlanError(ValueError):
    """The selection or operation metadata cannot produce a reset plan."""


def plan_reset(
    store: RunStore, registry: OpRegistry, run_id: str, node_ids: Sequence[str]
) -> ResetPlan:
    """Preview a reset. Recompute and compare ``plan_id`` to detect stale previews."""
    roots = set(node_ids)
    if not roots:
        raise ResetPlanError("Select at least one node to reset")

    state = store.get_run_state(run_id, accepted_snapshot=True)
    if state is None:
        raise RunNotFoundError(f"Run {run_id!r} not found")
    if state.status == RunStatus.RUNNING:
        raise RunOwnershipError(f"Run {run_id!r} is {state.status}")
    for nid, node_state in state.nodes.items():
        if node_state.status in (NodeStatus.RUNNING, NodeStatus.BUILDING_ENVIRONMENT):
            raise RunOwnershipError(f"Run {run_id!r} has active node {nid!r}")
    workflow = state.workflow_snapshot
    assert workflow is not None  # The store requires a committed snapshot for this read.
    active_nodes = {
        nid: node
        for nid, node in workflow.nodes.items()
        if not (node.meta and node.meta.superseded_by)
    }
    validator_ids = {
        stage_validator_node_id(sid) for sid, stage in workflow.stages.items() if stage.validator
    }
    if invalid_roots := roots - active_nodes.keys() - validator_ids:
        nid = min(invalid_roots)
        if nid in workflow.nodes:
            raise ResetPlanError(f"Cannot reset superseded node {nid!r}")
        raise ResetPlanError(f"Unknown node {nid!r}")

    active_workflow = workflow.model_copy(update={"nodes": active_nodes})
    ancestors = compute_ancestors(active_workflow)
    roots -= {nid for nid in roots if ancestors.get(nid, set()) & roots}
    affected_nodes = {
        nid for nid, upstream in ancestors.items() if nid in roots or upstream & roots
    }
    affected_stages = {active_nodes[nid].stage for nid in affected_nodes}
    validators: dict[str, str] = {}
    for sid, stage in workflow.stages.items():
        if stage.validator is None:
            continue
        nid = stage_validator_node_id(sid)
        if (
            nid in roots
            or sid in affected_stages
            or any(
                isinstance(value, NodeRef) and value.from_node in affected_nodes
                for value in stage.validator.inputs.values()
            )
        ):
            validators[nid] = stage.validator.op
            affected_stages.add(sid)

    affected_ids = affected_nodes | validators.keys()
    affected_ops = {nid: active_nodes[nid].op for nid in affected_nodes} | validators
    writes = []
    for nid, op_id in sorted(affected_ops.items()):
        op = registry.get(op_id)
        if op is None or not op.valid:
            raise ResetPlanError(f"Operation metadata unavailable for {nid!r} ({op_id})")
        if op.side_effects == SideEffect.WRITE:
            writes.append(ResetWrite(node_id=nid, op=op_id))

    stage_input_fields = {}
    for stage_fields in get_stage_fields(active_workflow, registry):
        fields = [field for field in stage_fields.inputs if field.node_id in affected_ids]
        if fields:
            stage_input_fields[stage_fields.stage_id] = fields

    plan = ResetPlan(
        run_id=state.id,
        roots=sorted(roots),
        downstream_nodes=sorted(affected_nodes - roots),
        validators=[nid for nid in validators if nid not in roots],
        stage_input_fields=stage_input_fields,
        stage_approvals=[
            sid
            for sid, stage in workflow.stages.items()
            if sid in affected_stages and stage.require_approval
        ],
        external_writes=writes,
    )
    plan.plan_id = fingerprint(
        {
            "plan": plan.model_dump(mode="json", exclude={"plan_id"}),
            "run": state.model_dump(
                mode="json",
                exclude={
                    "workflow_snapshot",
                    "layout_snapshot",
                    "recorded_ports",
                    "event_seq",
                    "pinned",
                    "owner_pid",
                },
            ),
        }
    )
    return plan


def _confirmed_plan(
    store: RunStore, registry: OpRegistry, run_id: str, node_ids: Sequence[str], plan_id: str
) -> ResetPlan:
    try:
        plan = plan_reset(store, registry, run_id, node_ids)
    except ResetPlanError as exc:
        raise RunOwnershipError(f"Reset plan changed: {exc}") from exc
    if plan.plan_id != plan_id:
        raise RunOwnershipError("Reset plan changed; preview the run again")
    return plan


@contextmanager
def _reset_claim(store: RunStore, run_id: str) -> Iterator[str]:
    token = store.claim_run(run_id, "reset")
    try:
        yield token
    finally:
        store.release_ownership(run_id, token)


@contextmanager
def claim_reset(
    store: RunStore, registry: OpRegistry, run_id: str, node_ids: Sequence[str], plan_id: str
) -> Iterator[ResetPlan]:
    """Hold the run for a confirmed plan. Async callers acquire in a worker thread."""
    with _reset_claim(store, run_id):
        yield _confirmed_plan(store, registry, run_id, node_ids, plan_id)


def apply_reset(
    store: RunStore,
    registry: OpRegistry,
    run_id: str,
    node_ids: Sequence[str],
    plan_id: str,
    *,
    acknowledged_writes: Sequence[ResetWrite] = (),
) -> DecisionOccurrence:
    """Apply a confirmed plan once, returning its committed decision on retries."""

    def check_writes(expected: list[ResetWrite]) -> None:
        if sorted(acknowledged_writes, key=lambda w: w.node_id) != expected:
            raise ResetPlanError("Acknowledge the external writes listed in the reset preview")

    def prior_receipt() -> DecisionOccurrence | None:
        receipt = store.reset_receipt(run_id, plan_id)
        if receipt and (
            receipt.reset is None
            or not (set(receipt.reset.roots) <= set(node_ids) <= set(receipt.reset.affected_nodes))
        ):
            raise RunOwnershipError("Reset confirmation belongs to a different selection")
        if receipt and receipt.reset:
            check_writes(receipt.reset.external_writes)
        return receipt

    # A delayed retry must not drain a scheduler that has since resumed.
    store.recover_reset(run_id)
    if receipt := prior_receipt():
        return receipt
    # Reject missing acknowledgement before asking a waiting scheduler to step aside.
    check_writes(_confirmed_plan(store, registry, run_id, node_ids, plan_id).external_writes)
    with _reset_claim(store, run_id) as token:
        if receipt := prior_receipt():
            return receipt
        plan = _confirmed_plan(store, registry, run_id, node_ids, plan_id)
        check_writes(plan.external_writes)
        affected = sorted(set(plan.roots + plan.downstream_nodes + plan.validators))
        application = ResetApplication(
            reset_id=plan_id,
            detail=NodeResetDetail(
                roots=plan.roots, affected_nodes=affected, external_writes=plan.external_writes
            ),
            input_fields={
                sid: [f.ref for f in fields] for sid, fields in plan.stage_input_fields.items()
            },
            approvals=plan.stage_approvals,
            created_at=time.time(),
        )
        store.apply_node_reset(run_id, token, application)
        receipt = store.reset_receipt(run_id, plan_id)
        assert receipt is not None
        return receipt
