"""A reset keeps saved inputs. A stage asks again only for a value it cannot use."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Never

import pytest
from plynx.api_models import (
    InputPortSpec,
    InputReviewMode,
    OpEntry,
    OutputPortSpec,
    RunState,
    RunStatus,
    StageGateKind,
    StageGateStatus,
)
from plynx.engine import Scheduler, SchedulerOptions
from plynx.engine.reset import InvalidResetInput, ResetPlanError, apply_reset, plan_reset
from plynx.store import RunStore
from plynx.store.node_reset import JOURNAL, ResetApplication
from plynx.workflow.models import execution_node_ids, parse_workflow_yaml
from plynx.workflow.stage_inputs import StageInputError

from tests.fakes import FakeExecutor, FakeNodeScript
from tests.fakes.fake_registry import FakeRegistry

# The later stage has an empty preset on a listed folder field.
FLOW = b"""
stages:
  scan:
    inputs: [{ref: $scan.text}]
  export:
    inputs: [{ref: $export.vault_dir}, {ref: $export.note}]
    require_approval: true
nodes:
  scan: {op: 'test/ops:Scan', stage: scan, inputs: {text: hello}}
  export:
    op: test/ops:Export
    stage: export
    inputs: {text: $scan.text, vault_dir: "", note: keep}
"""
MODES: list[InputReviewMode] = ["review", "missing"]


def _op(name: str, *inputs: InputPortSpec) -> OpEntry:
    return OpEntry(
        id=f"test/ops:{name}",
        pack="test",
        module="ops",
        name=name,
        kind="class",
        title=name,
        inputs=list(inputs),
        outputs=[OutputPortSpec(name="text", type="str")],
        source="ops.py",
    )


def _registry() -> FakeRegistry:
    text = InputPortSpec(name="text", type="str", required=True)
    return FakeRegistry(
        [
            _op("Scan", text),
            _op(
                "Export",
                text,
                InputPortSpec(name="vault_dir", type="str", uri_kind="directory", required=True),
                InputPortSpec(name="note", type="str", required=False, default="plain"),
            ),
        ]
    )


class Harness:
    """One run, with a record of every stage form and its answers."""

    def __init__(self, root: Path, mode: InputReviewMode) -> None:
        self.root = root
        self.mode: InputReviewMode = mode
        self.folder = root / "vault"
        self.folder.mkdir()
        self.store = RunStore(root)
        self.registry = _registry()
        self.executor = FakeExecutor()
        self.scheduler = Scheduler(self.store, self.executor, self.registry)
        self.asked: list[tuple[str, list[str]]] = []

    def _answer(self, stage_id: str, title: str, fields: list[Any]) -> dict[str, Any]:
        keys = [field.ref[1:] for field in fields]
        self.asked.append((stage_id, keys))
        return {key: self.folder.as_uri() for key in keys if key == "export.vault_dir"}

    async def _approve(self, stage_id: str, title: str) -> bool:
        return True

    def options(self, *, answer: bool) -> SchedulerOptions:
        return SchedulerOptions(
            input_review_mode=self.mode,
            non_interactive=not answer,
            stage_inputs_callback=self._answer if answer else None,
            stage_approval_callback=self._approve if answer else None,
            poll_interval=0.01,
        )

    def run(self, flow: bytes = FLOW, *, answer: bool = True) -> RunState:
        workflow = parse_workflow_yaml(flow)
        return asyncio.run(
            self.scheduler.run(workflow, workflow_bytes=flow, options=self.options(answer=answer))
        )

    def resume(self, run_id: str, *, answer: bool = False, **kwargs: Any) -> RunState:
        options = self.options(answer=answer)
        options.run_inputs = kwargs.pop("run_inputs", {})
        return asyncio.run(self.scheduler.resume(run_id, options=options, **kwargs))

    def reset(self, run_id: str, edits: dict[str, Any] | None = None) -> Any:
        plan = plan_reset(self.store, self.registry, run_id, ["scan"], overrides=edits)
        apply_reset(
            self.store, self.registry, run_id, ["scan"], plan.plan_id, overrides=edits or {}
        )
        return plan

    def state(self, run_id: str) -> RunState:
        state = self.store.get_run_state(run_id)
        assert state is not None
        return state

    def folders_used(self) -> list[str]:
        return [
            str(record.inputs.inputs["vault_dir"].value)  # type: ignore[union-attr]
            for record in self.executor.executions
            if record.node_id == "export"
        ]


@pytest.mark.parametrize("edits", [None, {"scan.text": "edited"}])
@pytest.mark.parametrize("mode", MODES)
def test_reset_after_finish_keeps_inputs_and_does_not_ask(
    tmp_path: Path, mode: InputReviewMode, edits: dict[str, Any] | None
) -> None:
    run = Harness(tmp_path, mode)
    first = run.run()
    assert first.status == RunStatus.SUCCESS
    before = run.state(first.id)
    snapshot = run.store.run_dir(first.id) / "workflow.snapshot.yaml"
    accepted = snapshot.read_bytes()

    plan = run.reset(first.id, edits)
    assert plan.stage_input_fields == {} and plan.stage_approvals == ["export"]
    saved = run.state(first.id)
    assert saved.run_inputs == {**before.run_inputs, **(edits or {})}
    assert saved.input_sources == {**before.input_sources, **dict.fromkeys(edits or {}, "api")}
    receipt = saved.decisions[-1]
    assert receipt.reset and receipt.reset.cleared_inputs == {} and receipt.input_sources == {}
    assert run.store.reset_execution_state(first.id)[1] == {}

    run.asked.clear()
    resumed = run.resume(first.id)
    # Only the stage approval opens again.
    assert resumed.status == RunStatus.WAITING_FOR_USER
    gate = resumed.stage_gates["export"]
    assert gate.kind == StageGateKind.APPROVAL and run.asked == []
    used = run.folders_used()
    assert len(used) == (2 if edits else 1)  # Without edits the export comes from cache.
    assert set(used) == {run.folder.as_uri()}
    assert resumed.run_inputs == saved.run_inputs
    assert snapshot.read_bytes() == accepted


@pytest.mark.parametrize("edits", [None, {"scan.text": "edited"}])
@pytest.mark.parametrize("mode", MODES)
def test_later_stage_that_was_never_reached_asks_and_rejects_empty(
    tmp_path: Path, mode: InputReviewMode, edits: dict[str, Any] | None
) -> None:
    run = Harness(tmp_path, mode)
    run.executor.scripts["scan"] = FakeNodeScript(fail=True)
    first = run.run()
    assert first.status == RunStatus.FAILED and "export" not in first.stage_gates
    assert "export.vault_dir" not in first.run_inputs

    plan = run.reset(first.id, edits)
    assert plan.stage_input_fields == {}
    assert run.store.reset_execution_state(first.id)[1] == {}

    run.executor.scripts.clear()
    waiting = run.resume(first.id)
    assert waiting.status == RunStatus.WAITING_FOR_USER
    gate = waiting.stage_gates["export"]
    assert gate.kind == StageGateKind.INPUT
    assert [f.ref for f in gate.fields] == ["$export.vault_dir", "$export.note"]
    for empty in ("", "  "):
        with pytest.raises(StageInputError, match="Enter a directory path"):
            run.resume(first.id, gates=[gate], run_inputs={"export.vault_dir": empty})
    # Submitting only the other field keeps the form open.
    partial = run.resume(first.id, gates=[gate], run_inputs={"export.note": "later"})
    assert partial.stage_gates["export"].status == StageGateStatus.WAITING
    assert run.folders_used() == []

    folder = {"export.vault_dir": run.folder.as_uri()}
    done = run.resume(first.id, gates=[partial.stage_gates["export"]], run_inputs=folder)
    assert done.stage_gates["export"].kind == StageGateKind.APPROVAL
    assert run.folders_used() == [run.folder.as_uri()]


@pytest.mark.parametrize("edits", [None, {"scan.text": "edited"}])
@pytest.mark.parametrize("mode", MODES)
def test_deleted_folder_is_asked_again_and_nothing_else(
    tmp_path: Path, mode: InputReviewMode, edits: dict[str, Any] | None
) -> None:
    run = Harness(tmp_path, mode)
    first = run.run()
    before = run.state(first.id)
    old = run.folder.as_uri()
    run.folder.rmdir()

    plan = run.reset(first.id, edits)
    assert [f.ref for f in plan.stage_input_fields["export"]] == ["$export.vault_dir"]
    assert list(plan.stage_input_fields) == ["export"]
    saved = run.state(first.id)
    assert saved.run_inputs == {**before.run_inputs, **(edits or {})}
    assert saved.input_sources["export.vault_dir"] == before.input_sources["export.vault_dir"]

    run.executor.executions.clear()
    waiting = run.resume(first.id)
    gate = waiting.stage_gates["export"]
    assert gate.kind == StageGateKind.INPUT
    assert [f.ref for f in gate.fields] == ["$export.vault_dir"]
    assert run.folders_used() == []
    with pytest.raises(StageInputError, match="does not exist"):
        run.resume(first.id, gates=[gate], run_inputs={"export.vault_dir": old})

    replacement = tmp_path / "other"
    replacement.mkdir()
    run.resume(first.id, gates=[gate], run_inputs={"export.vault_dir": str(replacement)})
    assert run.folders_used() == [replacement.as_uri()]


@pytest.mark.parametrize("mode", MODES)
def test_deleted_folder_supplied_for_a_stage_that_was_never_reached(
    tmp_path: Path, mode: InputReviewMode
) -> None:
    run = Harness(tmp_path, mode)
    run.executor.scripts["scan"] = FakeNodeScript(fail=True)
    options = run.options(answer=True)
    options.run_inputs = {"export.vault_dir": str(run.folder)}
    first = asyncio.run(
        run.scheduler.run(parse_workflow_yaml(FLOW), workflow_bytes=FLOW, options=options)
    )
    run.folder.rmdir()

    run.reset(first.id)
    assert run.state(first.id).run_inputs["export.vault_dir"] == str(run.folder)
    run.executor.scripts.clear()
    gate = run.resume(first.id).stage_gates["export"]
    # Review mode shows the whole new form. The other mode asks for the unusable value.
    expected = ["vault_dir", "note"] if mode == "review" else ["vault_dir"]
    assert [f.name for f in gate.fields] == expected
    assert run.folders_used() == []


@pytest.mark.parametrize("edits", [None, {"scan.text": "edited"}])
def test_reached_stage_asks_for_a_field_without_a_saved_value(
    tmp_path: Path, edits: dict[str, Any] | None
) -> None:
    run = Harness(tmp_path, "review")
    first = run.run()
    export = run.registry.get("test/ops:Export")
    assert export
    export.inputs.append(InputPortSpec(name="quality", type="int"))

    plan = run.reset(first.id, edits)
    assert [f.name for f in plan.stage_input_fields["export"]] == ["quality"]
    gate = run.resume(first.id).stage_gates["export"]
    assert gate.kind == StageGateKind.INPUT and [f.name for f in gate.fields] == ["quality"]


def _existing_run(run: Harness, flow: bytes, run_inputs: dict[str, Any] | None = None) -> str:
    return run.store.create_run(
        workflow_path="workflow.yaml",
        workflow_bytes=flow,
        node_ids=execution_node_ids(parse_workflow_yaml(flow)),
        run_inputs=run_inputs,
        status=RunStatus.FAILED,
    )


@pytest.mark.parametrize("preset", ['""', "https://example.test/vault", "missing"])
def test_invalid_value_on_a_field_no_stage_asks_for_is_rejected(
    tmp_path: Path, preset: str
) -> None:
    run = Harness(tmp_path, "review")
    flow = FLOW.replace(b"{ref: $export.vault_dir}, ", b"").replace(
        b'vault_dir: ""', f"vault_dir: {preset}".encode()
    )
    rid = _existing_run(run, flow)
    with pytest.raises(ResetPlanError, match=r"export\.vault_dir"):
        plan_reset(run.store, run.registry, rid, ["scan"])

    saved = _existing_run(run, flow, {"export.vault_dir": str(tmp_path / "gone")})
    with pytest.raises(ResetPlanError, match=r"export\.vault_dir: Path does not exist"):
        plan_reset(run.store, run.registry, saved, ["scan"])


def test_invalid_edit_of_a_stage_field_is_rejected(tmp_path: Path) -> None:
    run = Harness(tmp_path, "review")
    first = run.run()
    before = run.state(first.id)
    for value in ("", str(tmp_path / "gone")):
        with pytest.raises(InvalidResetInput, match=r"export\.vault_dir"):
            plan_reset(
                run.store,
                run.registry,
                first.id,
                ["scan"],
                overrides={"export.vault_dir": value},
            )
    assert run.state(first.id) == before


@pytest.mark.parametrize("after_commit", [False, True])
def test_recovered_reset_keeps_inputs_and_queues_the_unusable_field(
    tmp_path: Path, after_commit: bool
) -> None:
    run = Harness(tmp_path, "review")
    first = run.run()
    before = run.state(first.id)
    run.folder.rmdir()
    plan = plan_reset(run.store, run.registry, first.id, ["scan"])

    def interrupt(*_: Any) -> Never:
        raise OSError("save interrupted")

    with pytest.MonkeyPatch.context() as patch:
        if after_commit:
            patch.setattr(run.store, "_write_manifest_inputs", interrupt)
        else:
            patch.setattr(ResetApplication, "commit_state", interrupt)
        with pytest.raises(OSError, match="save interrupted"):
            apply_reset(run.store, run.registry, first.id, ["scan"], plan.plan_id)

    reopened = RunStore(tmp_path)
    saved = reopened.get_run_state(first.id)
    assert saved and saved.status == RunStatus.PENDING
    assert not (reopened.run_dir(first.id) / JOURNAL).exists()
    assert saved.run_inputs == before.run_inputs
    assert saved.input_sources == before.input_sources
    manifest = json.loads((reopened.run_dir(first.id) / "run_manifest.json").read_bytes())
    assert manifest["run_inputs"] == before.run_inputs
    assert reopened.reset_execution_state(first.id)[1] == {"export": {"$export.vault_dir"}}


def test_open_form_stays_and_a_new_field_gets_its_own_form(tmp_path: Path) -> None:
    run = Harness(tmp_path, "review")
    first = run.run(answer=False)
    scan_form = first.stage_gates["scan"]
    export_waiting = run.resume(first.id, gates=[scan_form], run_inputs={"scan.text": "hello"})
    form = export_waiting.stage_gates["export"]
    export = run.registry.get("test/ops:Export")
    assert export
    export.inputs.append(InputPortSpec(name="quality", type="int"))

    run.reset(first.id)
    assert run.state(first.id).stage_gates["export"] == form
    folder = {"export.vault_dir": str(run.folder)}
    again = run.resume(first.id, gates=[form], run_inputs=folder)
    fresh = again.stage_gates["export"]
    assert fresh.occurrence_id != form.occurrence_id
    assert [f.name for f in fresh.fields] == ["quality"]
