"""Read-only reset planning against an accepted run snapshot."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import pytest
from plynx.api_models import (
    InputPortSpec,
    NodeStatus,
    OpEntry,
    OutputPortSpec,
    RunStatus,
    StageGateKind,
)
from plynx.engine.reset import ResetPlanError, apply_reset, plan_reset
from plynx.store import RunOwnershipError, RunStore, StoreError
from plynx.workflow.models import execution_node_ids, parse_workflow_yaml
from plynx_sdk.protocol import InputsManifest, ScalarValue, SideEffect

from tests.fakes.fake_registry import FakeRegistry

BASELINE = b"""
stages:
  prepare:
    require_approval: true
    inputs:
      - {ref: $producer.style, label: Producer style}
      - {ref: $sibling.style, label: Sibling style}
    validator: {op: 'test/ops:Check'}
  consume: {}
  audit:
    require_approval: true
    validator:
      op: 'test/ops:Check'
      inputs: {text: $local.text}
  publish:
    require_approval: true
    validator: {op: 'test/ops:Check'}
nodes:
  producer: {op: 'test/ops:Transform', stage: prepare, inputs: {text: Hello}}
  sibling: {op: 'test/ops:Transform', stage: prepare, inputs: {text: Other}}
  local: {op: 'test/ops:Transform', stage: prepare, inputs: {text: $producer.text}}
  retired: {op: 'test/ops:Transform', stage: consume, inputs: {text: $producer.text}}
  delivery: {op: 'test/ops:Write', stage: consume, inputs: {text: $retired.text}}
  independent: {op: 'test/ops:Write', stage: publish, inputs: {text: Independent}}
"""


def _answer_input_form(store: RunStore, run_id: str) -> None:
    store.update_run_status(run_id, RunStatus.WAITING_FOR_USER)
    gate = store.create_stage_gate(run_id, "prepare", kind=StageGateKind.INPUT)
    assert store.approve_stage_gate(
        run_id, "prepare", kind=gate.kind, occurrence_id=gate.occurrence_id
    )
    store.update_run_status(run_id, RunStatus.SUCCESS)


@pytest.fixture
def accepted_run(tmp_path: Path) -> tuple[RunStore, FakeRegistry, str]:
    transform = OpEntry(
        id="test/ops:Transform",
        pack="test",
        module="ops",
        name="Transform",
        kind="class",
        title="Transform",
        inputs=[
            InputPortSpec(name="text", type="str", required=True),
            InputPortSpec(name="style", type="str", required=False, default="plain"),
        ],
        outputs=[OutputPortSpec(name="text", type="str")],
        source="ops.py",
    )
    write = transform.model_copy(
        update={
            "id": "test/ops:Write",
            "name": "Write",
            "side_effects": SideEffect.WRITE,
            "cacheable": False,
        }
    )
    check = transform.model_copy(
        update={"id": "test/ops:Check", "name": "Check", "agent_role": "validator"}
    )
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="workflows/demo.yaml",
        workflow_bytes=BASELINE,
        node_ids=execution_node_ids(parse_workflow_yaml(BASELINE)),
    )
    accepted = BASELINE.replace(
        b"  retired: {op: 'test/ops:Transform', stage: consume, inputs: {text: $producer.text}}",
        b"  retired: {op: 'test/ops:Transform', stage: consume, inputs: {text: $producer.text},"
        b" meta: {superseded_by: injected}}\n"
        b"  injected: {op: 'test/ops:Transform', stage: consume, inputs: {text: $producer.text},"
        b" meta: {injected_by: __stage_validator__prepare}}",
    ).replace(b"$retired.text", b"$injected.text")
    store.update_workflow_snapshot(run_id, accepted, superseded_nodes=["retired"])
    store.add_node_runs(run_id, ["injected"])
    for nid in execution_node_ids(parse_workflow_yaml(accepted)):
        status = NodeStatus.FAILED if nid == "retired" else NodeStatus.SUCCESS
        store.update_node_status(run_id, nid, status, attempt=1)
    store.update_run_status(run_id, RunStatus.SUCCESS)
    return store, FakeRegistry([transform, write, check]), run_id


def test_reset_follows_accepted_data_edges_and_preserves_independent_write(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    rdir = store.run_dir(run_id)
    # A draft rewires the independent write and omits the accepted injection.
    draft = BASELINE.replace(b"{text: Independent}", b"{text: $producer.text}")
    (rdir / "workflow.snapshot.yaml").write_bytes(draft)
    _answer_input_form(store, run_id)
    before = store.get_run_state(run_id)
    assert before is not None and before.nodes["independent"].status == NodeStatus.SUCCESS
    files_before = {path: path.read_bytes() for path in rdir.rglob("*") if path.is_file()}

    plan = plan_reset(store, registry, run_id, ["producer"])

    assert plan.roots == ["producer"]
    assert plan.downstream_nodes == ["delivery", "injected", "local"]
    assert plan.validators == ["__stage_validator__prepare", "__stage_validator__audit"]
    assert plan.stage_approvals == ["prepare", "audit"]
    assert [(write.node_id, write.op) for write in plan.external_writes] == [
        ("delivery", "test/ops:Write")
    ]
    assert {
        sid: [field.ref for field in fields] for sid, fields in plan.stage_input_fields.items()
    } == {"prepare": ["$__stage_validator__prepare.text"]}
    assert store.get_run_state(run_id) == before
    assert {path: path.read_bytes() for path in rdir.rglob("*") if path.is_file()} == files_before


def test_overlapping_roots_are_deduplicated_and_order_independent(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    plan = plan_reset(store, registry, run_id, ["producer", "local", "producer"])
    assert plan.roots == ["producer"]
    assert plan.downstream_nodes == ["delivery", "injected", "local"]
    assert plan == plan_reset(store, registry, run_id, ["local", "producer"])
    assert plan == plan_reset(store, registry, run_id, ["producer"])


@pytest.mark.parametrize(
    ("roots", "error"),
    [
        ([], "Select at least one node"),
        (["unknown"], "Unknown node 'unknown'"),
        (["producer", "retired"], "superseded node 'retired'"),
    ],
)
def test_invalid_reset_selection(
    accepted_run: tuple[RunStore, FakeRegistry, str], roots: list[str], error: str
) -> None:
    store, registry, run_id = accepted_run
    with pytest.raises(ResetPlanError, match=error):
        plan_reset(store, registry, run_id, roots)


def test_validator_can_be_selected_without_resetting_stage_nodes(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    _answer_input_form(store, run_id)
    validator = "__stage_validator__prepare"
    plan = plan_reset(store, registry, run_id, [validator])
    assert plan.roots == [validator]
    assert plan.validators == []
    assert plan.downstream_nodes == []
    assert plan.stage_approvals == ["prepare"]
    assert [field.ref for field in plan.stage_input_fields["prepare"]] == [f"${validator}.text"]
    assert plan.external_writes == []


def test_preview_rejects_running_or_active_nodes(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    store.update_run_status(run_id, RunStatus.RUNNING)
    with pytest.raises(RunOwnershipError, match="RUNNING"):
        plan_reset(store, registry, run_id, ["producer"])

    store.update_run_status(run_id, RunStatus.WAITING_FOR_USER)
    for active in (NodeStatus.RUNNING, NodeStatus.BUILDING_ENVIRONMENT):
        store.update_node_status(run_id, "sibling", active)
        with pytest.raises(RunOwnershipError, match="active node 'sibling'"):
            plan_reset(store, registry, run_id, ["producer"])


def test_preview_changes_when_observed_state_changes(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    store.update_run_status(run_id, RunStatus.WAITING_FOR_USER)
    gate = store.create_stage_gate(run_id, "prepare")
    before = plan_reset(store, registry, run_id, ["producer"])
    assert store.approve_stage_gate(
        run_id, "prepare", kind=gate.kind, occurrence_id=gate.occurrence_id
    )
    after_approval = plan_reset(store, registry, run_id, ["producer"])
    assert before.model_dump(exclude={"plan_id"}) == after_approval.model_dump(exclude={"plan_id"})
    assert before.plan_id != after_approval.plan_id

    store.update_node_status(run_id, "independent", NodeStatus.SUCCESS, attempt=2)
    after_attempt = plan_reset(store, registry, run_id, ["producer"])
    assert after_attempt.plan_id != after_approval.plan_id

    accepted = store.run_dir(run_id) / ".workflow.accepted.yaml"
    store.update_workflow_snapshot(run_id, accepted.read_bytes().replace(b"Hello", b"Updated"))
    after_snapshot = plan_reset(store, registry, run_id, ["producer"])
    assert after_snapshot.plan_id != after_attempt.plan_id


def test_preview_requires_snapshot_with_committed_digest(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    rdir = store.run_dir(run_id)
    before = plan_reset(store, registry, run_id, ["producer"])
    (rdir / ".workflow.accepted.yaml").unlink()
    assert plan_reset(store, registry, run_id, ["producer"]) == before

    (rdir / "workflow.snapshot.yaml").write_bytes(BASELINE)
    with pytest.raises(StoreError, match="does not match the committed digest"):
        plan_reset(store, registry, run_id, ["producer"])


def test_preview_leaves_unfinished_patch_application_for_recovery(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    journal = store.run_dir(run_id) / ".patch-application.json"
    journal.write_bytes(b"{}")
    with pytest.raises(StoreError, match="unfinished patch application"):
        plan_reset(store, registry, run_id, ["producer"])
    assert journal.read_bytes() == b"{}"


def test_preview_accounts_for_write_metadata_on_affected_validators(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, run_id = accepted_run
    before = plan_reset(store, registry, run_id, ["producer"])
    check = registry.get("test/ops:Check")
    assert check is not None
    registry.register(
        check.model_copy(update={"side_effects": SideEffect.WRITE, "cacheable": False})
    )

    after = plan_reset(store, registry, run_id, ["producer"])
    assert [write.node_id for write in after.external_writes] == [
        "__stage_validator__audit",
        "__stage_validator__prepare",
        "delivery",
    ]
    assert before.plan_id != after.plan_id

    without_writes = FakeRegistry(op for op in registry.list_ops() if op.id != "test/ops:Write")
    with pytest.raises(ResetPlanError, match="Operation metadata unavailable for 'delivery'"):
        plan_reset(store, without_writes, run_id, ["producer"])


def test_reset_inputs_use_accepted_graph_and_effective_values(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, rid = accepted_run
    op = registry.get("test/ops:Transform")
    assert op
    op.inputs.extend(
        [
            InputPortSpec(name="count", type="int", required=False, default=2),
            InputPortSpec(name="enabled", type="bool", required=False, default=True),
            InputPortSpec(
                name="optional", type="str", nullable=True, required=False, default="abc"
            ),
            InputPortSpec(name="items", type="json", required=False, default=[1]),
        ]
    )
    saved = {
        "producer.style": "",
        "producer.count": 0,
        "producer.enabled": False,
        "producer.optional": None,
        "producer.items": [],
    }
    store.update_run_inputs(rid, saved)
    (store.node_dir(rid, "producer") / "inputs.json").write_text(
        InputsManifest(
            inputs={"text": ScalarValue(value="recorded"), "style": ScalarValue(value="older")}
        ).to_json()
    )
    (store.run_dir(rid) / "workflow.snapshot.yaml").write_bytes(BASELINE)
    edits = {"producer.style": "new", "injected.style": "new"}
    plan = plan_reset(store, registry, rid, ["producer", "local"], overrides=edits)
    assert plan.roots == ["producer"] and plan.overrides == edits
    assert plan.prefill.items() >= saved.items()
    assert plan.prefill["producer.text"] == "recorded"
    assert plan.prefill["local.style"] == "plain"
    assert "local.text" not in plan.editable_inputs
    assert plan_reset(store, registry, rid, ["sibling"]).prefill["sibling.text"] == "Other"
    assert plan.plan_id != plan_reset(store, registry, rid, ["producer"]).plan_id
    for invalid in (
        {"local.text": "wired"},
        {"sibling.style": "done"},
        {"retired.style": "old"},
        {"producer.count": False},
        {"producer.nope": 5},
    ):
        with pytest.raises(ResetPlanError):
            plan_reset(store, registry, rid, ["producer"], overrides=invalid)


def test_reset_rechecks_non_stage_schema_under_claim(
    accepted_run: tuple[RunStore, FakeRegistry, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store, registry, rid = accepted_run
    overrides = {"producer.text": "changed"}
    plan = plan_reset(store, registry, rid, ["producer"], overrides=overrides)
    before = store.get_run_state(rid)
    claim = store.claim_run

    def change_schema(run_id: str, operation: Literal["reset"]) -> str:
        token = claim(run_id, operation)
        op = registry.get("test/ops:Transform")
        assert op
        op.inputs.append(InputPortSpec(name="new", type="bool", required=False, default=False))
        return token

    monkeypatch.setattr(store, "claim_run", change_schema)
    with pytest.raises(RunOwnershipError, match="plan changed"):
        apply_reset(
            store,
            registry,
            rid,
            plan.roots,
            plan.plan_id,
            overrides=overrides,
            acknowledged_writes=plan.external_writes,
        )
    assert store.get_run_state(rid) == before
    assert not (store.run_dir(rid) / ".node-reset.json").exists()


def test_reset_detects_incompatible_wiring_and_removed_stage_port(
    accepted_run: tuple[RunStore, FakeRegistry, str],
) -> None:
    store, registry, rid = accepted_run
    op = registry.get("test/ops:Transform")
    assert op
    op.outputs[0].type = "int"
    with pytest.raises(ResetPlanError, match="Incompatible connection"):
        plan_reset(store, registry, rid, ["local"])
    op.outputs[0].type = "str"
    op.inputs.pop()
    with pytest.raises(ResetPlanError, match="Unresolved stage port"):
        plan_reset(store, registry, rid, ["sibling"])
