"""Plan and apply a durable reset to an idle run."""

from __future__ import annotations

import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any, Literal

from plynx_sdk.protocol import SideEffect

from plynx.api_models import (
    DecisionOccurrence,
    InputPortSpec,
    NodeResetDetail,
    NodeStatus,
    ResetPlan,
    ResetWrite,
    RunState,
    RunStatus,
    StageGateKind,
)
from plynx.registry import OpRegistry, PackRegistry
from plynx.store import RunNotFoundError, RunOwnershipError, RunStore
from plynx.store.decisions import fingerprint
from plynx.store.node_reset import ResetApplication
from plynx.workflow.models import NodeRef, Workflow, stage_validator_node_id
from plynx.workflow.mutation import compute_ancestors
from plynx.workflow.stage_inputs import field_error, needs_value
from plynx.workflow.validator import get_stage_fields, ports_compatible


class ResetPlanError(ValueError):
    """The selection or operation metadata cannot produce a reset plan."""


class InvalidResetInput(ResetPlanError):
    """An edit cannot be applied to this input."""


def _reset_inputs(
    store: RunStore,
    registry: OpRegistry,
    workflow: Workflow,
    state: RunState,
    affected: set[str],
    overrides: dict[str, Any],
    asked: set[str],
) -> tuple[dict[str, InputPortSpec], dict[str, Any], list[ResetWrite], dict[str, Any], set[str]]:
    """Check the inputs of affected nodes.

    The last result holds the ``asked`` stage fields whose saved value can no longer be used.
    """
    specs = {nid: node.inputs for nid, node in workflow.nodes.items()}
    ops = {nid: node.op for nid, node in workflow.nodes.items()}
    for sid, stage in workflow.stages.items():
        if stage.validator:
            nid = stage_validator_node_id(sid)
            specs[nid] = stage.validator.inputs
            ops[nid] = stage.validator.op

    recorded = {
        f"{item.node_id}.{item.port}": item.value["value"]
        for item in state.recorded_ports
        if item.direction == "input"
        and item.status == "consumed"
        and item.value["kind"] == "scalar"
    }
    editable: dict[str, InputPortSpec] = {}
    prefill: dict[str, Any] = {}
    writes = []
    schemas: dict[str, Any] = {}
    unusable: set[str] = set()
    for nid in sorted(affected):
        op_id = ops[nid]
        op = registry.get(op_id)
        if op is None or not op.valid:
            raise ResetPlanError(f"Operation metadata unavailable for {nid!r} ({op_id})")
        if op.side_effects == SideEffect.WRITE:
            writes.append(ResetWrite(node_id=nid, op=op_id))
        schemas[op_id] = op.model_dump(
            mode="json", include={"inputs", "outputs", "allow_extra_inputs", "extra_inputs_type"}
        )
        ports = {port.name: port for port in op.inputs}
        bindings = specs[nid]
        saved = {k.split(".", 1)[1] for k in state.run_inputs if k.startswith(f"{nid}.")}
        for name in (bindings.keys() | saved) - ports.keys():
            if not op.allow_extra_inputs:
                raise ResetPlanError(f"Unknown input {nid}.{name} on {op_id}")
            if op.extra_inputs_type:
                ports[name] = op.extra_inputs_type.model_copy(update={"name": name})
        for name, port in ports.items():
            key = f"{nid}.{name}"
            binding = bindings.get(name)
            if isinstance(binding, NodeRef):
                producer = registry.get(ops.get(binding.from_node, ""))
                output = (
                    next((p for p in producer.outputs if p.name == binding.output), None)
                    if producer and producer.valid
                    else None
                )
                if not output or not ports_compatible(output, port)[0] or key in state.run_inputs:
                    raise ResetPlanError(f"Incompatible connection to {key}")
                schemas[key] = output.model_dump(mode="json")
                continue
            editable[key] = port
            if key in state.run_inputs:
                prefill[key] = state.run_inputs[key]
            elif key in recorded:
                prefill[key] = recorded[key]
            elif name in bindings:
                prefill[key] = binding
            elif not port.required:
                prefill[key] = port.default
            # A changed signature must still accept the values that survive this save.
            # A stage form checks its own presets, and can ask again for a saved value.
            is_saved = key in state.run_inputs
            if key not in overrides and (is_saved or (name in bindings and key not in asked)):
                value = state.run_inputs[key] if is_saved else binding
                if error := field_error(port, value, store.workspace_root):
                    if key not in asked:
                        raise ResetPlanError(f"{key}: {error}")
                    unusable.add(key)

    for key, value in overrides.items():
        if key not in editable:
            raise InvalidResetInput(
                f"{key}: expected an unconnected input on a pending or reset node"
            )
        if error := field_error(editable[key], value, store.workspace_root):
            raise InvalidResetInput(f"{key}: {error}")
    return editable, prefill, writes, schemas, unusable


def plan_reset(
    store: RunStore,
    registry: OpRegistry,
    run_id: str,
    node_ids: Sequence[str] = (),
    *,
    overrides: dict[str, Any] | None = None,
    owner_token: str | None = None,
) -> ResetPlan:
    """Preview a reset. Recompute and compare ``plan_id`` to detect stale previews."""
    roots = set(node_ids)
    overrides = overrides or {}
    if not roots and not overrides:
        raise InvalidResetInput("Select at least one node to reset or supply an input override")

    state = store.get_run_state(
        run_id, accepted_snapshot=True, include_recorded_ports=True, owner_token=owner_token
    )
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
    edited = {key.partition(".")[0] for key in overrides}
    if invalid_roots := (roots | edited) - active_nodes.keys() - validator_ids:
        nid = min(invalid_roots)
        if nid in workflow.nodes:
            raise ResetPlanError(f"Cannot reset superseded node {nid!r}")
        raise ResetPlanError(f"Unknown node {nid!r}")

    active_workflow = workflow.model_copy(update={"nodes": active_nodes})
    ancestors = compute_ancestors(active_workflow)
    roots -= {nid for nid in roots if ancestors.get(nid, set()) & roots}
    pending_edits = {
        nid
        for nid in edited
        if nid in state.nodes and state.nodes[nid].status == NodeStatus.PENDING
    } - roots
    seeds = roots | pending_edits
    affected_nodes = {
        nid for nid, upstream in ancestors.items() if nid in seeds or upstream & seeds
    }
    affected_stages = {active_nodes[nid].stage for nid in affected_nodes}
    validators: list[str] = []
    for sid, stage in workflow.stages.items():
        if stage.validator is None:
            continue
        nid = stage_validator_node_id(sid)
        if (
            nid in seeds
            or sid in affected_stages
            or any(
                isinstance(value, NodeRef) and value.from_node in affected_nodes
                for value in stage.validator.inputs.values()
            )
        ):
            validators.append(nid)
            affected_stages.add(sid)

    affected_ids = affected_nodes.union(validators)
    if invalid := edited - affected_ids:
        raise InvalidResetInput(f"Node {min(invalid)!r} is not pending or planned for reset")
    if isinstance(registry, PackRegistry):
        registry.refresh()
    stages = get_stage_fields(active_workflow, registry)
    asked = {f.ref[1:] for stage in stages for f in stage.inputs}
    editable, prefill, writes, schemas, unusable = _reset_inputs(
        store, registry, active_workflow, state, affected_ids, overrides, asked
    )
    # An answered form is not shown again unless fields are queued for it.
    gated = {g.stage_id for g in store.list_stage_gates(state.id) if g.kind == StageGateKind.INPUT}
    stage_input_fields = {}
    for stage_fields in stages:
        stage = workflow.stages[stage_fields.stage_id]
        for declarations, resolved in (
            (stage.inputs, {field.ref for field in stage_fields.inputs}),
            (stage.outputs, {field.ref for field in stage_fields.outputs}),
        ):
            for declaration in declarations:
                nid = declaration.ref[1:].partition(".")[0]
                if nid in affected_ids and declaration.ref not in resolved:
                    raise ResetPlanError(f"Unresolved stage port {declaration.ref}")
        fields = [
            field
            for field in stage_fields.inputs
            if field.node_id in affected_ids
            and (
                field.ref[1:] in unusable
                or (
                    stage_fields.stage_id in gated
                    and field.ref[1:] not in overrides
                    and needs_value(field, state.run_inputs)
                )
            )
        ]
        if fields:
            stage_input_fields[stage_fields.stage_id] = fields

    plan = ResetPlan(
        run_id=state.id,
        roots=sorted(roots),
        pending_edits=sorted(pending_edits),
        downstream_nodes=sorted(affected_nodes - seeds),
        validators=[nid for nid in validators if nid not in seeds],
        editable_inputs=editable,
        prefill=prefill,
        overrides=overrides,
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
            "schemas": schemas,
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
    store: RunStore,
    registry: OpRegistry,
    run_id: str,
    node_ids: Sequence[str],
    plan_id: str,
    overrides: dict[str, Any] | None,
    token: str | None = None,
) -> ResetPlan:
    try:
        plan = plan_reset(store, registry, run_id, node_ids, overrides=overrides, owner_token=token)
    except ResetPlanError as exc:
        if isinstance(exc, InvalidResetInput) and token is None:
            raise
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
    store: RunStore,
    registry: OpRegistry,
    run_id: str,
    node_ids: Sequence[str],
    plan_id: str,
    *,
    overrides: dict[str, Any] | None = None,
) -> Iterator[ResetPlan]:
    """Hold the run for a confirmed plan. Async callers acquire in a worker thread."""
    with _reset_claim(store, run_id) as token:
        yield _confirmed_plan(store, registry, run_id, node_ids, plan_id, overrides, token)


def apply_reset(
    store: RunStore,
    registry: OpRegistry,
    run_id: str,
    node_ids: Sequence[str],
    plan_id: str,
    *,
    acknowledged_writes: Sequence[ResetWrite] = (),
    overrides: dict[str, Any] | None = None,
    source: Literal["cli", "api"] = "api",
) -> DecisionOccurrence:
    """Apply a confirmed plan once, returning its committed decision on retries."""

    if not node_ids and not overrides:
        raise InvalidResetInput("Select at least one node to reset or supply an input override")

    def check_writes(expected: list[ResetWrite]) -> None:
        if sorted(acknowledged_writes, key=lambda w: w.node_id) != expected:
            raise ResetPlanError("Acknowledge the external writes listed in the reset preview")

    def prior_receipt() -> DecisionOccurrence | None:
        receipt = store.reset_receipt(run_id, plan_id)
        if receipt and (
            receipt.reset is None
            or bool(receipt.reset.roots) != bool(node_ids)
            or fingerprint(receipt.reset.overrides) != fingerprint(overrides or {})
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
    check_writes(
        _confirmed_plan(store, registry, run_id, node_ids, plan_id, overrides).external_writes
    )
    with _reset_claim(store, run_id) as token:
        if receipt := prior_receipt():
            return receipt
        plan = _confirmed_plan(store, registry, run_id, node_ids, plan_id, overrides, token)
        check_writes(plan.external_writes)
        affected = sorted(
            set(plan.roots + plan.pending_edits + plan.downstream_nodes + plan.validators)
        )
        application = ResetApplication(
            reset_id=plan_id,
            detail=NodeResetDetail(
                roots=plan.roots,
                affected_nodes=affected,
                external_writes=plan.external_writes,
                overrides=plan.overrides,
                override_sources={key: source for key in plan.overrides},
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
