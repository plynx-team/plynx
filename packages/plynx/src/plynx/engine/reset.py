"""Plan a node reset and claim the run for a confirmed plan."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from contextlib import contextmanager

from plynx_sdk.protocol import SideEffect
from pydantic import BaseModel

from plynx.api_models import StageInputField
from plynx.registry import OpRegistry
from plynx.store import RunNotFoundError, RunOwnershipError, RunStore
from plynx.store.decisions import fingerprint
from plynx.workflow.models import NodeRef, stage_validator_node_id
from plynx.workflow.mutation import compute_ancestors
from plynx.workflow.validator import get_stage_fields


class ResetPlanError(ValueError):
    """The selection or operation metadata cannot produce a reset plan."""


class ResetWrite(BaseModel):
    node_id: str
    op: str


class ResetPlan(BaseModel):
    """Impact of a node reset and the identifier for the observed preview."""

    run_id: str
    roots: list[str]
    downstream_nodes: list[str]
    validators: list[str]
    stage_input_fields: dict[str, list[StageInputField]]
    stage_approvals: list[str]
    external_writes: list[ResetWrite]
    plan_id: str = ""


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
        validators=list(validators),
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
                    "pinned",
                    "owner_pid",
                },
            ),
        }
    )
    return plan


@contextmanager
def claim_reset(
    store: RunStore, registry: OpRegistry, run_id: str, node_ids: Sequence[str], plan_id: str
) -> Iterator[ResetPlan]:
    """Hold the run for recovery or commit after checking the confirmed preview.

    Async callers run the entire operation in a worker thread so a local scheduler
    can drain its waiters while acquisition waits for the reserved handoff.
    """
    token = store.claim_run(run_id, "reset")
    try:
        try:
            plan = plan_reset(store, registry, run_id, node_ids)
        except ResetPlanError as exc:
            raise RunOwnershipError(f"Reset plan changed: {exc}") from exc
        if plan.plan_id != plan_id:
            raise RunOwnershipError("Reset plan changed; preview the run again")
        yield plan
    finally:
        store.release_ownership(run_id, token)
