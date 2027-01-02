"""Tests for Phase 4 (FEAT-AGT-3):
- StageValidatorSpec & NodeSpec.allow_graph_edits static validation
- Bounded snapshot mutation guardrails (PENDING-only, Lineage Preservation, max_injected_nodes, ruamel round-trip)
- 2-tier Stage Validator scheduling (0ms happy-path skip, 100% cache-hit skip, warning trigger, failure interception)
- GraphEditPolicy (FORBIDDEN, CONFIRM with Approve/Reject, AUTO) on StageValidatorOp and AgentOp
- Failed-node repair (both retry-via-rewire and fallback bypass via meta.superseded_by)
- Outer coding agent workflow.snapshot.yaml edit + `plynx resume` validation
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from collections.abc import Callable, Coroutine, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from plynx.api_models import NodeStatus, RunState, RunStatus
from plynx.cli import main as cli_main
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
from plynx.registry import PackRegistry
from plynx.store import RunStore, atomic_write_text
from plynx.workflow.models import (
    NodeSpec,
    Workflow,
    parse_workflow_yaml,
    stage_validator_node_id,
)
from plynx.workflow.mutation import (
    SnapshotMutationResult,
    prepare_and_validate_patch,
    validate_snapshot_mutation,
)
from plynx.workflow.validator import validate_workflow
from plynx_sdk.protocol import (
    GraphEditPolicy,
    GraphPatchPayload,
    ResultManifest,
    ScalarValue,
)


def _create_phase4_pack(workspace: Path) -> Path:
    """Create a stdlib-only custom pack for Phase 4 Stage Validator & mutation tests."""
    pack_dir = workspace / "custom_packs" / "phase4_ops"
    src_dir = pack_dir / "src" / "phase4_ops"
    src_dir.mkdir(parents=True, exist_ok=True)
    sdk_root = Path(__file__).resolve().parent.parent / "packages" / "plynx-sdk"
    (pack_dir / "pyproject.toml").write_text(
        '[project]\nname = "phase4-ops"\nversion = "0.1.0"\n'
        'requires-python = ">=3.11"\n'
        'dependencies = ["plynx-sdk"]\n\n'
        "[tool.uv.sources]\n"
        f'plynx-sdk = {{ path = "{sdk_root.as_posix()}", editable = true }}\n\n'
        "[build-system]\n"
        'requires = ["uv_build>=0.9.0,<0.10"]\n'
        'build-backend = "uv_build"\n\n'
        "[tool.uv.build-backend]\n"
        'module-name = "phase4_ops"\n',
        encoding="utf-8",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(
        "from typing import Any, TypedDict\n"
        "from plynx_sdk import (\n"
        "    AgentOp,\n"
        "    AgentProviderLiteral,\n"
        "    GraphEditPolicy,\n"
        "    MarkdownFile,\n"
        "    Op,\n"
        "    SideEffect,\n"
        "    StageValidatorOp,\n"
        ")\n\n"
        "class IngestDoc(Op):\n"
        '    """Emit text and optionally warn or fail."""\n'
        '    TITLE = "Ingest Doc"\n\n'
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(\n"
        "        self,\n"
        "        raw_text: str,\n"
        "        emit_warning: str = '',\n"
        "        fail_unless_clean: bool = False,\n"
        "    ) -> Outputs:\n"
        "        print(f'ingesting: {raw_text}')\n"
        "        if fail_unless_clean and 'BAD' in raw_text:\n"
        "            raise RuntimeError('Corrupt token BAD encountered')\n"
        "        if emit_warning:\n"
        "            self.warn(emit_warning)\n"
        "        return {'text': raw_text}\n\n"
        "class TranslateFr(Op):\n"
        '    """Translate French marker to English."""\n'
        '    TITLE = "Translate French"\n\n'
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(self, text: str) -> Outputs:\n"
        "        return {'text': text.replace('Bonjour', 'Hello')}\n\n"
        "class SanitizeText(Op):\n"
        '    """Strip BAD marker from raw text."""\n'
        '    TITLE = "Sanitize Text"\n\n'
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(self, text: str) -> Outputs:\n"
        "        return {'text': text.replace('BAD:', '').strip()}\n\n"
        "class FallbackExtract(Op):\n"
        '    """Fallback extractor consuming raw upstream output."""\n'
        '    TITLE = "Fallback Extract"\n\n'
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(self, text: str) -> Outputs:\n"
        "        return {'text': f'FALLBACK({text})'}\n\n"
        "class SummarizeText(Op):\n"
        '    """Downstream consumer producing final summary."""\n'
        '    TITLE = "Summarize Text"\n\n'
        "    class Outputs(TypedDict):\n"
        "        summary: str\n\n"
        "    def run(self, text: str) -> Outputs:\n"
        "        return {'summary': f'SUMMARY: {text}'}\n\n"
        "class MergePair(Op):\n"
        '    """N-to-1 aggregator op."""\n'
        '    TITLE = "Merge Pair"\n\n'
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(self, left: str, right: str) -> Outputs:\n"
        "        return {'text': f'{left}+{right}'}\n\n"
        "class VariadicCollector(Op):\n"
        '    """Variadic op accepting extra inputs."""\n'
        '    TITLE = "Variadic Collector"\n'
        "    ALLOW_EXTRA_INPUTS = True\n\n"
        "    class Outputs(TypedDict):\n"
        "        joined: str\n\n"
        "    def run(self, primary: str, **extra: Any) -> Outputs:\n"
        "        parts = [primary] + [str(v) for _, v in sorted(extra.items())]\n"
        "        return {'joined': '|'.join(parts)}\n\n"
        "class DemoSupervisor(StageValidatorOp):\n"
        '    """Stage supervisor driven by mock responses."""\n'
        '    TITLE = "Demo Stage Supervisor"\n\n'
        "class ExternalNotifyOp(Op):\n"
        '    """External write operation that must never auto-run via allow_graph_edits=auto."""\n'
        '    TITLE = "External Notify"\n'
        "    SIDE_EFFECTS = SideEffect.WRITE\n\n"
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(self, text: str) -> Outputs:\n"
        "        return {'text': f'SENT:{text}'}\n\n"
        "class PlannerAgent(AgentOp):\n"
        '    """Regular AgentOp that can propose graph edits when enabled."""\n'
        '    TITLE = "Planner Agent"\n'
        "    ALLOW_GRAPH_EDITS = GraphEditPolicy.FORBIDDEN\n\n"
        "    class Outputs(TypedDict):\n"
        "        text: str\n\n"
        "    def run(\n"
        "        self,\n"
        "        text: str,\n"
        "        prompt_file: MarkdownFile | None = None,\n"
        "        prompt: str = '',\n"
        "        provider: AgentProviderLiteral = 'default',\n"
        "        model: str = '',\n"
        "        **extra: Any,\n"
        "    ) -> Outputs:\n"
        "        res = self.run_agent(prompt=prompt or text, provider=provider, model=model)\n"
        "        return {'text': str(res.get('text', text))}\n",
        encoding="utf-8",
    )
    return pack_dir


def _init_workspace(tmp_path: Path) -> PackRegistry:
    _create_phase4_pack(tmp_path)
    (tmp_path / ".plynx").mkdir(parents=True, exist_ok=True)
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    (tmp_path / "plynx.yaml").write_text(
        "workflows: workflows\npacks:\n  - custom_packs\nagent:\n  provider: mock\n",
        encoding="utf-8",
    )
    return PackRegistry(tmp_path)


def test_static_validation_stage_validator_and_node_allow_graph_edits(tmp_path: Path) -> None:
    """Validate stage.validator rules, extractor defaults, and node.allow_graph_edits restrictions."""
    registry = _init_workspace(tmp_path)

    sup_entry = registry.get("phase4_ops/ops:DemoSupervisor")
    assert sup_entry is not None and sup_entry.valid is True
    assert sup_entry.agent_role == "validator"
    assert sup_entry.allow_graph_edits == GraphEditPolicy.CONFIRM

    agent_entry = registry.get("phase4_ops/ops:PlannerAgent")
    assert agent_entry is not None and agent_entry.valid is True
    assert agent_entry.agent_role == "agent"
    assert agent_entry.allow_graph_edits == GraphEditPolicy.FORBIDDEN

    # 1. Valid workflow with stage validator + AgentOp allow_graph_edits
    valid_wf = parse_workflow_yaml(
        b"version: 1\n"
        b"name: valid_p4\n"
        b"stages:\n"
        b"  s1:\n"
        b"    title: Stage 1\n"
        b"    validator:\n"
        b"      op: phase4_ops/ops:DemoSupervisor\n"
        b"      mode: on_anomaly\n"
        b"      allow_graph_edits: confirm\n"
        b"      inputs:\n"
        b"        prompt: Check anomalies\n"
        b"  s2:\n"
        b"    title: Stage 2\n"
        b"nodes:\n"
        b"  plan:\n"
        b"    op: phase4_ops/ops:PlannerAgent\n"
        b"    stage: s1\n"
        b"    allow_graph_edits: auto\n"
        b"    inputs:\n"
        b"      text: hello\n"
        b"  sum:\n"
        b"    op: phase4_ops/ops:SummarizeText\n"
        b"    stage: s2\n"
        b"    inputs:\n"
        b"      text: $plan.text\n"
    )
    issues_ok = validate_workflow(valid_wf, registry)
    errors_ok = [i for i in issues_ok if i.severity == "error"]
    assert errors_ok == []

    # 2. Reject deterministic Op used as stage.validator
    bad_val_wf = parse_workflow_yaml(
        b"version: 1\n"
        b"name: bad_val\n"
        b"stages:\n"
        b"  s1:\n"
        b"    validator:\n"
        b"      op: phase4_ops/ops:TranslateFr\n"
        b"nodes:\n"
        b"  ingest:\n"
        b"    op: phase4_ops/ops:IngestDoc\n"
        b"    stage: s1\n"
        b"    inputs:\n"
        b"      raw_text: hi\n"
    )
    issues_bad_val = validate_workflow(bad_val_wf, registry)
    assert any(i.severity == "error" and "StageValidatorOp" in i.message for i in issues_bad_val)

    # 3. Reject allow_graph_edits on non-AgentOp node
    bad_node_policy_wf = parse_workflow_yaml(
        b"version: 1\n"
        b"name: bad_policy\n"
        b"nodes:\n"
        b"  ingest:\n"
        b"    op: phase4_ops/ops:IngestDoc\n"
        b"    allow_graph_edits: auto\n"
        b"    inputs:\n"
        b"      raw_text: hi\n"
    )
    issues_bad_policy = validate_workflow(bad_node_policy_wf, registry)
    assert any(
        i.severity == "error" and "allow_graph_edits" in i.message for i in issues_bad_policy
    )


def test_patch_guardrails_lineage_immutability_budget_and_yaml_comments(tmp_path: Path) -> None:
    """Verify all 4 snapshot mutation guardrails and ruamel.yaml comment preservation."""
    registry = _init_workspace(tmp_path)

    raw_yaml = (
        b"# Top-level workflow comment\n"
        b"version: 1\n"
        b"name: guardrail_test\n"
        b"stages:\n"
        b"  s1:\n"
        b"    title: Ingest\n"
        b"  s2:\n"
        b"    title: Summarize\n"
        b"nodes:\n"
        b"  # Keep this node comment intact\n"
        b"  u1:\n"
        b"    op: phase4_ops/ops:IngestDoc\n"
        b"    stage: s1\n"
        b"    inputs:\n"
        b"      raw_text: Bonjour\n"
        b"  u2:\n"
        b"    op: phase4_ops/ops:IngestDoc\n"
        b"    stage: s1\n"
        b"    inputs:\n"
        b"      raw_text: Monde\n"
        b"  v_sum:\n"
        b"    op: phase4_ops/ops:SummarizeText\n"
        b"    stage: s2\n"
        b"    inputs:\n"
        b"      text: $u1.text\n"
        b"  v_var:\n"
        b"    op: phase4_ops/ops:VariadicCollector\n"
        b"    stage: s2\n"
        b"    inputs:\n"
        b"      primary: $u1.text\n"
    )

    old_wf = parse_workflow_yaml(raw_yaml)
    statuses = {
        "u1": NodeStatus.SUCCESS,
        "u2": NodeStatus.SUCCESS,
        "v_sum": NodeStatus.PENDING,
        "v_var": NodeStatus.PENDING,
    }

    # 1. Valid 1-to-1 splice + ruamel comment preservation + provenance meta
    patch_1to1 = GraphPatchPayload(
        reason="Translate French upstream text",
        add_nodes={
            "tr_1": {
                "op": "phase4_ops/ops:TranslateFr",
                "stage": "s1",
                "inputs": {"text": "$u1.text"},
            }
        },
        rewire_inputs={"v_sum": {"text": "$tr_1.text"}},
    )
    res1, new_bytes, new_wf = prepare_and_validate_patch(
        raw_yaml_bytes=raw_yaml,
        old_snapshot=old_wf,
        patch=patch_1to1,
        injected_by="__stage_validator__s1",
        default_stage="s1",
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=2,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res1.valid is True, res1.issues
    assert res1.added_node_ids == ["tr_1"]
    assert new_bytes is not None and new_wf is not None
    new_text = new_bytes.decode("utf-8")
    assert "# Top-level workflow comment" in new_text
    assert "# Keep this node comment intact" in new_text
    assert new_wf.nodes["tr_1"].meta is not None
    assert new_wf.nodes["tr_1"].meta.injected_by == "__stage_validator__s1"
    assert new_wf.nodes["tr_1"].meta.reason == "Translate French upstream text"

    # 2. Valid N-to-1 aggregator splice (u1, u2 -> agg -> v_sum)
    patch_nto1 = GraphPatchPayload(
        reason="Merge u1 and u2 before summarizing",
        add_nodes={
            "agg": {
                "op": "phase4_ops/ops:MergePair",
                "stage": "s1",
                "inputs": {"left": "$u1.text", "right": "$u2.text"},
            }
        },
        rewire_inputs={"v_sum": {"text": "$agg.text"}},
    )
    res_agg, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=raw_yaml,
        old_snapshot=old_wf,
        patch=patch_nto1,
        injected_by="__stage_validator__s1",
        default_stage="s1",
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=2,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res_agg.valid is True, res_agg.issues
    assert res_agg.added_node_ids == ["agg"]

    # 3. Valid variadic ALLOW_EXTRA_INPUTS splice on PENDING v_var
    patch_variadic = GraphPatchPayload(
        reason="Attach translated track to variadic collector",
        add_nodes={
            "extra_tr": {
                "op": "phase4_ops/ops:TranslateFr",
                "stage": "s1",
                "inputs": {"text": "$u2.text"},
            }
        },
        rewire_inputs={"v_var": {"secondary": "$extra_tr.text"}},
    )
    res_var, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=raw_yaml,
        old_snapshot=old_wf,
        patch=patch_variadic,
        injected_by="__stage_validator__s1",
        default_stage="s1",
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=2,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res_var.valid is True, res_var.issues
    assert res_var.added_node_ids == ["extra_tr"]

    # 4. Reject modifying a SUCCESS node
    bad_immutable = GraphPatchPayload(
        reason="Illegal edit to completed u1",
        add_nodes={
            "tr_bad": {
                "op": "phase4_ops/ops:TranslateFr",
                "stage": "s1",
                "inputs": {"text": "hi"},
            }
        },
        rewire_inputs={"u1": {"raw_text": "$tr_bad.text"}},
    )
    res_imm, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=raw_yaml,
        old_snapshot=old_wf,
        patch=bad_immutable,
        injected_by="__stage_validator__s1",
        default_stage="s1",
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=3,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res_imm.valid is False
    assert any("SUCCESS" in i.message for i in res_imm.issues)

    # 5. Reject Lineage Preservation violation (orphaning u1)
    bad_lineage = GraphPatchPayload(
        reason="Orphan u1 illegally",
        add_nodes={
            "orphan": {
                "op": "phase4_ops/ops:IngestDoc",
                "stage": "s1",
                "inputs": {"raw_text": "brand new unrelated input"},
            }
        },
        rewire_inputs={"v_sum": {"text": "$orphan.text"}},
    )
    res_lin, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=raw_yaml,
        old_snapshot=old_wf,
        patch=bad_lineage,
        injected_by="__stage_validator__s1",
        default_stage="s1",
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=3,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res_lin.valid is False
    assert any("Lineage violation" in i.message for i in res_lin.issues)

    # 6. Reject exceeding cumulative max_injected_nodes
    patch_over_budget = GraphPatchPayload(
        reason="Inject two nodes when max is 1",
        add_nodes={
            "step_a": {
                "op": "phase4_ops/ops:TranslateFr",
                "stage": "s1",
                "inputs": {"text": "$u1.text"},
            },
            "step_b": {
                "op": "phase4_ops/ops:TranslateFr",
                "stage": "s1",
                "inputs": {"text": "$step_a.text"},
            },
        },
        rewire_inputs={"v_sum": {"text": "$step_b.text"}},
    )
    res_budget, _, _ = prepare_and_validate_patch(
        raw_yaml_bytes=raw_yaml,
        old_snapshot=old_wf,
        patch=patch_over_budget,
        injected_by="__stage_validator__s1",
        default_stage="s1",
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=1,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res_budget.valid is False
    assert any("max_injected_nodes" in i.message for i in res_budget.issues)

    # 7. Reject deleting an existing node in direct snapshot mutation
    deleted_wf = Workflow(
        version=old_wf.version,
        name=old_wf.name,
        stages=dict(old_wf.stages),
        nodes={k: v for k, v in old_wf.nodes.items() if k != "v_var"},
    )
    res_del = validate_snapshot_mutation(
        old_snapshot=old_wf,
        new_snapshot=deleted_wf,
        registry=registry,
        node_statuses=statuses,
        max_injected_nodes=3,
        baseline_node_ids=set(old_wf.nodes.keys()),
    )
    assert res_del.valid is False
    assert any("delete" in i.message.lower() for i in res_del.issues)


def test_happy_path_skip_and_100_percent_cache_hit_skip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ON_ANOMALY skips in 0ms on clean stage; 100% cache hit skips even ALWAYS validator."""
    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)

    # Set an INVALID mock payload so any actual subprocess spawn of DemoSupervisor would fail immediately!
    bad_mock = tmp_path / "should_never_run.json"
    bad_mock.write_text(json.dumps({"status": "BOOM_SHOULD_NOT_RUN"}), encoding="utf-8")
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(bad_mock))

    wf_on_anomaly = tmp_path / "workflows" / "happy_skip.yaml"
    wf_on_anomaly.write_text(
        "version: 1\n"
        "name: happy_skip\n"
        "stages:\n"
        "  s1:\n"
        "    title: Ingest\n"
        "    validator:\n"
        "      op: phase4_ops/ops:DemoSupervisor\n"
        "      mode: on_anomaly\n"
        "  s2:\n"
        "    title: Summarize\n"
        "nodes:\n"
        "  ingest:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: Clean English text\n"
        "  sum:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $ingest.text\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    res1 = runner.invoke(cli_main, ["run", "--non-interactive", str(wf_on_anomaly)])
    assert res1.exit_code == 0, res1.output

    store = RunStore(tmp_path)
    run1_id = store.list_runs(limit=1)[0].id
    state1 = store.get_run_state(run1_id)
    assert state1 is not None
    val_id = stage_validator_node_id("s1")
    assert state1.nodes[val_id].status == NodeStatus.SUCCESS
    assert state1.nodes[val_id].attempt == 0

    # Run once more now that `uv.lock` exists so `ingest` is stored in CAS with the locked hash
    res1_warm = runner.invoke(cli_main, ["run", "--non-interactive", str(wf_on_anomaly)])
    assert res1_warm.exit_code == 0, res1_warm.output

    # Switch validator mode to `always`: on next run `ingest` is 100% CAS cache hit,
    # so validator must be skipped with cache_hit=True without invoking `bad_mock`!
    wf_always_cached = tmp_path / "workflows" / "always_cached.yaml"
    wf_always_cached.write_text(
        wf_on_anomaly.read_text(encoding="utf-8").replace("mode: on_anomaly", "mode: always"),
        encoding="utf-8",
    )
    res2 = runner.invoke(cli_main, ["run", "--non-interactive", str(wf_always_cached)])
    assert res2.exit_code == 0, res2.output
    run2_id = store.list_runs(limit=1)[0].id
    state2 = store.get_run_state(run2_id)
    assert state2 is not None
    assert state2.nodes["ingest"].cache_hit is True
    assert state2.nodes[val_id].status == NodeStatus.SUCCESS
    assert state2.nodes[val_id].cache_hit is True
    assert state2.nodes[val_id].attempt == 0


def test_warning_anomaly_confirm_approve_and_reject_flows(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Warning triggers validator, writes stage_context.json, pauses on CONFIRM, and handles Approve vs Reject."""
    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)

    val_id = stage_validator_node_id("s1")
    mock_file = tmp_path / "mock_validator.json"
    mock_file.write_text(
        json.dumps(
            {
                val_id: {
                    "status": "propose_patch",
                    "session_id": "sup_sess_1",
                    "graph_patch": {
                        "reason": "Detected French input; splicing TranslateFr before summarize.",
                        "add_nodes": {
                            "translate_fr": {
                                "op": "phase4_ops/ops:TranslateFr",
                                "title": "Translate French",
                                "stage": "s1",
                                "inputs": {"text": "$ingest.text"},
                            }
                        },
                        "rewire_inputs": {"summarize": {"text": "$translate_fr.text"}},
                    },
                    "outputs": {"summary": "Proposed French translation splice."},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_file))

    wf_yaml_text = (
        "# Original workflow file must remain untouched\n"
        "version: 1\n"
        "name: fr_pipeline\n"
        "stages:\n"
        "  s1:\n"
        "    title: 1. Ingest\n"
        "    validator:\n"
        "      op: phase4_ops/ops:DemoSupervisor\n"
        "      mode: on_anomaly\n"
        "      allow_graph_edits: confirm\n"
        "  s2:\n"
        "    title: 2. Summarize\n"
        "nodes:\n"
        "  ingest:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: Bonjour tout le monde\n"
        "      emit_warning: Detected French language (lang=fr)\n"
        "  summarize:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $ingest.text\n"
    )
    wf_file = tmp_path / "workflows" / "fr_pipeline.yaml"
    wf_file.write_text(wf_yaml_text, encoding="utf-8")

    runner = CliRunner()
    # Run 1: pauses for CONFIRM checkpoint (exit code 2)
    r_pause = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_file)])
    assert r_pause.exit_code == 2, r_pause.output

    store = RunStore(tmp_path)
    run_id = store.list_runs(limit=1)[0].id
    paused_state = store.get_run_state(run_id)
    assert paused_state is not None
    assert paused_state.status == RunStatus.WAITING_FOR_USER
    assert paused_state.nodes[val_id].status == NodeStatus.WAITING_FOR_USER

    # Verify stage_context.json contents
    ctx_path = store.node_dir(run_id, val_id) / "stage_context.json"
    assert ctx_path.is_file()
    stage_ctx = json.loads(ctx_path.read_text(encoding="utf-8"))
    assert stage_ctx["stage_id"] == "s1"
    assert stage_ctx["allow_graph_edits"] == "confirm"
    assert stage_ctx["nodes"]["ingest"]["status"] == "SUCCESS"
    assert "Detected French language (lang=fr)" in stage_ctx["nodes"]["ingest"]["warnings"]
    assert stage_ctx["nodes"]["ingest"]["outputs"]["text"]["value"] == "Bonjour tout le monde"
    assert any("ingesting: Bonjour" in ln for ln in stage_ctx["nodes"]["ingest"]["stdout_tail"])
    assert any(p["pack"] == "phase4_ops" for p in stage_ctx["packs"])
    tr_op = next(
        op for op in stage_ctx["registered_ops"] if op["id"] == "phase4_ops/ops:TranslateFr"
    )
    assert "summary" in tr_op
    assert "description" not in tr_op
    assert set(tr_op["outputs"][0].keys()) == {"name", "type", "media"}
    sup_op = next(
        op for op in stage_ctx["registered_ops"] if op["id"] == "phase4_ops/ops:DemoSupervisor"
    )
    assert sup_op["agent_role"] == "validator"

    # Verify checkpoint carries options=["Approve Patch", "Ignore", "Reject"] and structured graph_patch
    open_cps = [
        cp for cp in paused_state.checkpoints if cp.node_id == val_id and cp.answered_at is None
    ]
    assert len(open_cps) == 1
    cp = open_cps[0]
    assert cp.options == ["Approve Patch", "Ignore", "Reject"]
    assert cp.graph_patch is not None
    assert "translate_fr" in cp.graph_patch.add_nodes

    # Original workflow YAML on disk is untouched
    assert wf_file.read_text(encoding="utf-8") == wf_yaml_text

    # Resume with "Approve Patch" -> applies splice to snapshot, runs translate_fr + summarize (without re-running ingest!)
    r_approve = runner.invoke(
        cli_main,
        [
            "resume",
            run_id,
            "--non-interactive",
            "--answer",
            f"{val_id}.{cp.checkpoint_id}=Approve Patch",
        ],
    )
    assert r_approve.exit_code == 0, r_approve.output

    # Original workflow YAML STILL untouched!
    assert wf_file.read_text(encoding="utf-8") == wf_yaml_text

    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.nodes["ingest"].attempt == 1  # Not re-executed!
    assert final_state.nodes["translate_fr"].status == NodeStatus.SUCCESS
    assert final_state.nodes["summarize"].status == NodeStatus.SUCCESS
    assert final_state.workflow_snapshot is not None
    injected_spec: NodeSpec = final_state.workflow_snapshot.nodes["translate_fr"]
    assert injected_spec.meta is not None
    assert injected_spec.meta.injected_by == val_id

    sum_res = ResultManifest.from_json(
        (store.node_dir(run_id, "summarize") / "result.json").read_bytes()
    )
    sum_val = sum_res.outputs["summary"]
    assert isinstance(sum_val, ScalarValue)
    assert sum_val.value == "SUMMARY: Hello tout le monde"

    # Run 2: Test answering "Ignore" on warning-only stage -> skips patch and continues run to SUCCESS!
    r_pause2 = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_file)])
    assert r_pause2.exit_code == 2
    run2_id = store.list_runs(limit=1)[0].id
    state2_paused = store.get_run_state(run2_id)
    assert state2_paused is not None
    cp2 = next(
        c for c in state2_paused.checkpoints if c.node_id == val_id and c.answered_at is None
    )

    r_ignore = runner.invoke(
        cli_main,
        [
            "resume",
            run2_id,
            "--non-interactive",
            "--answer",
            f"{val_id}.{cp2.checkpoint_id}=Ignore",
        ],
    )
    assert r_ignore.exit_code == 0, r_ignore.output
    state2_final = store.get_run_state(run2_id)
    assert state2_final is not None
    assert state2_final.status == RunStatus.SUCCESS
    assert "translate_fr" not in state2_final.nodes
    assert (store.node_dir(run2_id, val_id) / "graph_patch.ignored.json").is_file()
    sum2_res = ResultManifest.from_json(
        (store.node_dir(run2_id, "summarize") / "result.json").read_bytes()
    )
    sum2_val = sum2_res.outputs["summary"]
    assert isinstance(sum2_val, ScalarValue)
    assert sum2_val.value == "SUMMARY: Bonjour tout le monde"

    # Run 3: Test answering "Reject" on warning-only stage -> fails validator, blocks downstream, and fails run!
    r_pause3 = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_file)])
    assert r_pause3.exit_code == 2
    run3_id = store.list_runs(limit=1)[0].id
    state3_paused = store.get_run_state(run3_id)
    assert state3_paused is not None
    cp3 = next(
        c for c in state3_paused.checkpoints if c.node_id == val_id and c.answered_at is None
    )

    r_reject = runner.invoke(
        cli_main,
        [
            "resume",
            run3_id,
            "--non-interactive",
            "--answer",
            f"{val_id}.{cp3.checkpoint_id}=Reject",
        ],
    )
    assert r_reject.exit_code == 1, r_reject.output
    state3_final = store.get_run_state(run3_id)
    assert state3_final is not None
    assert state3_final.status == RunStatus.FAILED
    assert "translate_fr" not in state3_final.nodes
    assert state3_final.nodes[val_id].status == NodeStatus.FAILED
    assert state3_final.nodes["summarize"].status == NodeStatus.BLOCKED
    assert (store.node_dir(run3_id, val_id) / "graph_patch.rejected.json").is_file()


def test_failure_interception_both_fallback_bypass_and_retry_rewire_plus_reject(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test failed-node interception: (a) fallback bypass, (b) retry via input rewire, and (c) Reject -> FAILED."""
    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    val_id = stage_validator_node_id("s1")
    runner = CliRunner()
    store = RunStore(tmp_path)

    # --- Case A: Bypass FAILED node `parse` with `fallback_parse` (allow_graph_edits: auto) ---
    wf_bypass = tmp_path / "workflows" / "bypass_repair.yaml"
    wf_bypass.write_text(
        "version: 1\n"
        "name: bypass_repair\n"
        "stages:\n"
        "  s1:\n"
        "    title: Parse\n"
        "    validator:\n"
        "      op: phase4_ops/ops:DemoSupervisor\n"
        "      mode: on_failure\n"
        "      allow_graph_edits: auto\n"
        "  s2:\n"
        "    title: Summarize\n"
        "nodes:\n"
        "  raw_src:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: 'BAD: raw payload'\n"
        "  parse:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: $raw_src.text\n"
        "      fail_unless_clean: true\n"
        "  summarize:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $parse.text\n",
        encoding="utf-8",
    )

    mock_bypass = tmp_path / "mock_bypass.json"
    mock_bypass.write_text(
        json.dumps(
            {
                val_id: {
                    "status": "propose_patch",
                    "session_id": "bypass_1",
                    "graph_patch": {
                        "reason": "parse failed on BAD token; bypassing with FallbackExtract.",
                        "add_nodes": {
                            "fallback_parse": {
                                "op": "phase4_ops/ops:FallbackExtract",
                                "stage": "s1",
                                "inputs": {"text": "$raw_src.text"},
                            }
                        },
                        "rewire_inputs": {"summarize": {"text": "$fallback_parse.text"}},
                    },
                    "outputs": {"summary": "Bypassed failed parse node with fallback_parse."},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_bypass))

    res_a = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_bypass)])
    assert res_a.exit_code == 0, res_a.output
    run_a = store.list_runs(limit=1)[0].id
    state_a = store.get_run_state(run_a)
    assert state_a is not None
    assert state_a.status == RunStatus.SUCCESS
    assert [(d.kind, d.source) for d in state_a.decisions] == [("dag_changed", "auto")]
    assert state_a.nodes["parse"].status == NodeStatus.FAILED
    assert state_a.nodes["fallback_parse"].status == NodeStatus.SUCCESS
    assert state_a.nodes["summarize"].status == NodeStatus.SUCCESS
    assert state_a.workflow_snapshot is not None
    assert state_a.workflow_snapshot.nodes["parse"].meta is not None
    assert state_a.workflow_snapshot.nodes["parse"].meta.superseded_by == "fallback_parse"

    # --- Case B: Rewire FAILED node `parse`'s input through `sanitize` so `parse` retries to SUCCESS ---
    mock_retry = tmp_path / "mock_retry.json"
    mock_retry.write_text(
        json.dumps(
            {
                val_id: {
                    "status": "propose_patch",
                    "session_id": "retry_1",
                    "graph_patch": {
                        "reason": "Sanitize raw_src before retrying parse.",
                        "add_nodes": {
                            "sanitize": {
                                "op": "phase4_ops/ops:SanitizeText",
                                "stage": "s1",
                                "inputs": {"text": "$raw_src.text"},
                            }
                        },
                        "rewire_inputs": {"parse": {"raw_text": "$sanitize.text"}},
                    },
                    "outputs": {"summary": "Spliced sanitize before parse for retry."},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_retry))

    res_b = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_bypass)])
    assert res_b.exit_code == 0, res_b.output
    run_b = store.list_runs(limit=1)[0].id
    state_b = store.get_run_state(run_b)
    assert state_b is not None
    assert state_b.status == RunStatus.SUCCESS
    assert state_b.nodes["sanitize"].status == NodeStatus.SUCCESS
    assert state_b.nodes["parse"].status == NodeStatus.SUCCESS
    assert state_b.nodes["summarize"].status == NodeStatus.SUCCESS

    # --- Case C: CONFIRM policy on failed stage + user answers "Reject" -> run ends FAILED and Stage 2 is BLOCKED ---
    wf_confirm_fail = tmp_path / "workflows" / "confirm_fail.yaml"
    wf_confirm_fail.write_text(
        wf_bypass.read_text(encoding="utf-8").replace(
            "allow_graph_edits: auto", "allow_graph_edits: confirm"
        ),
        encoding="utf-8",
    )
    res_c1 = runner.invoke(
        cli_main, ["run", "--non-interactive", "--no-cache", str(wf_confirm_fail)]
    )
    assert res_c1.exit_code == 2
    run_c = store.list_runs(limit=1)[0].id
    state_c_paused = store.get_run_state(run_c)
    assert state_c_paused is not None
    cp_c = next(
        c for c in state_c_paused.checkpoints if c.node_id == val_id and c.answered_at is None
    )

    res_c2 = runner.invoke(
        cli_main,
        [
            "resume",
            run_c,
            "--non-interactive",
            "--answer",
            f"{val_id}.{cp_c.checkpoint_id}=Reject",
        ],
    )
    assert res_c2.exit_code == 1
    state_c_final = store.get_run_state(run_c)
    assert state_c_final is not None
    assert [(d.kind, d.answer) for d in state_c_final.decisions] == [("checkpoint", "Reject")]
    assert state_c_final.status == RunStatus.FAILED
    assert state_c_final.nodes[val_id].status == NodeStatus.FAILED
    assert state_c_final.nodes["summarize"].status == NodeStatus.BLOCKED


def test_regular_agent_op_graph_edits_and_outer_agent_snapshot_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Test regular AgentOp with allow_graph_edits: auto AND outer coding agent editing workflow.snapshot.yaml."""
    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    store = RunStore(tmp_path)

    # 1. Regular AgentOp with `allow_graph_edits: auto` proposing a downstream splice
    wf_agent_auto = tmp_path / "workflows" / "agent_auto.yaml"
    wf_agent_auto.write_text(
        "version: 1\n"
        "name: agent_auto\n"
        "stages:\n"
        "  s1:\n"
        "    title: Plan\n"
        "  s2:\n"
        "    title: Summarize\n"
        "nodes:\n"
        "  planner:\n"
        "    op: phase4_ops/ops:PlannerAgent\n"
        "    stage: s1\n"
        "    allow_graph_edits: auto\n"
        "    inputs:\n"
        "      text: Bonjour agent\n"
        "  summarize:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $planner.text\n",
        encoding="utf-8",
    )
    mock_planner = tmp_path / "mock_planner.json"
    mock_planner.write_text(
        json.dumps(
            {
                "planner": {
                    "status": "propose_patch",
                    "session_id": "plan_1",
                    "graph_patch": {
                        "reason": "Translate planner output before summarize",
                        "add_nodes": {
                            "agent_tr": {
                                "op": "phase4_ops/ops:TranslateFr",
                                "stage": "s2",
                                "inputs": {"text": "$planner.text"},
                            }
                        },
                        "rewire_inputs": {"summarize": {"text": "$agent_tr.text"}},
                    },
                    "outputs": {"text": "Bonjour agent"},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_planner))

    res_auto = runner.invoke(
        cli_main, ["run", "--non-interactive", "--no-cache", str(wf_agent_auto)]
    )
    assert res_auto.exit_code == 0, res_auto.output
    run_auto_id = store.list_runs(limit=1)[0].id
    state_auto = store.get_run_state(run_auto_id)
    assert state_auto is not None
    assert state_auto.status == RunStatus.SUCCESS
    assert state_auto.nodes["agent_tr"].status == NodeStatus.SUCCESS
    assert state_auto.nodes["summarize"].status == NodeStatus.SUCCESS

    # 2. Outer coding agent flow (4.5): run pauses at Stage 1 approval gate -> outer agent edits
    # `.plynx/runs/<run_id>/workflow.snapshot.yaml` -> `plynx resume` validates & executes added node!
    wf_outer = tmp_path / "workflows" / "outer_agent.yaml"
    wf_outer.write_text(
        "version: 1\n"
        "name: outer_agent\n"
        "stages:\n"
        "  s1:\n"
        "    title: Ingest\n"
        "    require_approval: true\n"
        "  s2:\n"
        "    title: Summarize\n"
        "nodes:\n"
        "  ingest:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: Bonjour outer\n"
        "  summarize:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $ingest.text\n",
        encoding="utf-8",
    )
    r_gate = runner.invoke(cli_main, ["run", "--non-interactive", "--no-cache", str(wf_outer)])
    assert r_gate.exit_code == 2, r_gate.output
    outer_run_id = store.list_runs(limit=1)[0].id
    gate = store.get_stage_gate(outer_run_id, "s1")
    assert gate is not None
    store.approve_stage_gate(outer_run_id, "s1", kind=gate.kind, occurrence_id=gate.occurrence_id)
    snap_path = store.run_dir(outer_run_id) / "workflow.snapshot.yaml"

    # First try an ILLEGAL outer edit (mutating completed `ingest` node) -> `plynx resume` must reject!
    illegal_yaml = snap_path.read_text(encoding="utf-8").replace("Bonjour outer", "TAMPERED")
    snap_path.write_text(illegal_yaml, encoding="utf-8")
    r_bad_resume = runner.invoke(
        cli_main,
        ["resume", outer_run_id, "--non-interactive"],
    )
    assert r_bad_resume.exit_code != 0

    # Now write a VALID outer-agent splice into `workflow.snapshot.yaml` -> `plynx resume` succeeds!
    snap_path.write_text(
        "version: 1\n"
        "name: outer_agent\n"
        "stages:\n"
        "  s1:\n"
        "    title: Ingest\n"
        "    require_approval: true\n"
        "  s2:\n"
        "    title: Summarize\n"
        "nodes:\n"
        "  ingest:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: Bonjour outer\n"
        "  outer_tr:\n"
        "    op: phase4_ops/ops:TranslateFr\n"
        "    stage: s2\n"
        "    meta:\n"
        "      injected_by: outer_claude_code\n"
        "      reason: Outer agent spliced French translation\n"
        "    inputs:\n"
        "      text: $ingest.text\n"
        "  summarize:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $outer_tr.text\n",
        encoding="utf-8",
    )
    r_good_resume = runner.invoke(
        cli_main,
        ["resume", outer_run_id, "--non-interactive"],
    )
    assert r_good_resume.exit_code == 0, r_good_resume.output
    outer_final = store.get_run_state(outer_run_id)
    assert outer_final is not None
    assert outer_final.status == RunStatus.SUCCESS
    assert outer_final.nodes["outer_tr"].status == NodeStatus.SUCCESS
    assert outer_final.nodes["summarize"].status == NodeStatus.SUCCESS


def test_auto_graph_edits_downgrades_to_confirm_when_splicing_write_op(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """allow_graph_edits: auto pauses for human confirmation when a patch injects a SideEffect.WRITE op."""
    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    val_id = stage_validator_node_id("s1")
    runner = CliRunner()
    store = RunStore(tmp_path)

    wf_write_patch = tmp_path / "workflows" / "auto_write_guard.yaml"
    wf_write_patch.write_text(
        "version: 1\n"
        "name: auto_write_guard\n"
        "stages:\n"
        "  s1:\n"
        "    title: Ingest\n"
        "    validator:\n"
        "      op: phase4_ops/ops:DemoSupervisor\n"
        "      mode: on_anomaly\n"
        "      allow_graph_edits: auto\n"
        "  s2:\n"
        "    title: Summarize\n"
        "nodes:\n"
        "  ingest:\n"
        "    op: phase4_ops/ops:IngestDoc\n"
        "    stage: s1\n"
        "    inputs:\n"
        "      raw_text: Alert payload\n"
        "      emit_warning: Needs external notification\n"
        "  summarize:\n"
        "    op: phase4_ops/ops:SummarizeText\n"
        "    stage: s2\n"
        "    inputs:\n"
        "      text: $ingest.text\n",
        encoding="utf-8",
    )

    mock_write_patch = tmp_path / "mock_write_patch.json"
    mock_write_patch.write_text(
        json.dumps(
            {
                val_id: {
                    "status": "propose_patch",
                    "session_id": "write_guard_1",
                    "graph_patch": {
                        "reason": "Send external alert before summarizing.",
                        "add_nodes": {
                            "notify_ext": {
                                "op": "phase4_ops/ops:ExternalNotifyOp",
                                "stage": "s2",
                                "inputs": {"text": "$ingest.text"},
                            }
                        },
                        "rewire_inputs": {"summarize": {"text": "$notify_ext.text"}},
                    },
                    "outputs": {"summary": "Proposed external notify splice."},
                }
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_write_patch))

    # Even though allow_graph_edits is 'auto', injecting ExternalNotifyOp (WRITE) pauses in WAITING_FOR_USER (exit 2)
    r_paused = runner.invoke(
        cli_main, ["run", "--non-interactive", "--no-cache", str(wf_write_patch)]
    )
    assert r_paused.exit_code == 2, r_paused.output
    run_id = store.list_runs(limit=1)[0].id
    paused_state = store.get_run_state(run_id)
    assert paused_state is not None
    assert paused_state.status == RunStatus.WAITING_FOR_USER
    assert "notify_ext" not in paused_state.nodes
    cp = next(c for c in paused_state.checkpoints if c.node_id == val_id and c.answered_at is None)

    # Once explicitly approved by the user, notify_ext is spliced and runs
    r_approved = runner.invoke(
        cli_main,
        [
            "resume",
            run_id,
            "--non-interactive",
            "--answer",
            f"{val_id}.{cp.checkpoint_id}=Approve Patch",
        ],
    )
    assert r_approved.exit_code == 0, r_approved.output
    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.status == RunStatus.SUCCESS
    assert final_state.nodes["notify_ext"].status == NodeStatus.SUCCESS
    assert final_state.nodes["summarize"].status == NodeStatus.SUCCESS


def test_validator_retries_typed_answer_and_retargets_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from plynx.server.app import create_app

    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    pack = tmp_path / "custom_packs/phase4_ops/src/phase4_ops/ops.py"
    with pack.open("a", encoding="utf-8") as f:
        f.write("""
from typing import Literal

class Repeat(Op):
    TITLE = "Repeat"

    class Outputs(TypedDict):
        repeated: str

    def run(self, text: str, copies: Literal[1, 2]) -> Outputs:
        return {"repeated": text * copies}
""")

    raw = """version: 1
name: two_repairs
stages:
  parse:
    outputs:
      - {ref: $source.text, label: Original}
      - {ref: $broken.text, label: Result}
    validator:
      op: phase4_ops/ops:DemoSupervisor
      mode: always
      allow_graph_edits: confirm
  finish: {}
nodes:
  source:
    stage: parse
    op: phase4_ops/ops:IngestDoc
    inputs: {raw_text: BAD}
  broken:
    stage: parse
    op: phase4_ops/ops:IngestDoc
    inputs: {raw_text: $source.text, fail_unless_clean: true}
  downstream:
    stage: finish
    op: phase4_ops/ops:SummarizeText
    inputs: {text: $broken.text}
"""
    path = tmp_path / "workflows/repairs.yaml"
    path.write_text(raw, encoding="utf-8")
    validator = stage_validator_node_id("parse")
    turns: list[dict[str, Any]] = [
        {
            "status": "needs_input",
            "questions": [
                {
                    "id": "copies",
                    "question": "How many copies?",
                    "repair_input": "phase4_ops/ops:Repeat.copies",
                }
            ],
        },
        {
            "status": "propose_patch",
            "graph_patch": {
                "reason": "Repeat the original text using the selected count.",
                "add_nodes": {
                    "fallback": {
                        "op": "phase4_ops/ops:Repeat",
                        "inputs": {"text": "$source.text", "copies": 2},
                    }
                },
                "rewire_inputs": {"downstream": {"text": "$fallback.repeated"}},
                "retarget_stage_outputs": [
                    {"stage": "parse", "from": "$broken.text", "to": "$fallback.repeated"}
                ],
            },
        },
        {
            "status": "propose_patch",
            "graph_patch": {
                "reason": "Collect a separate note at the next stage.",
                "add_nodes": {"note": {"op": "phase4_ops/ops:SummarizeText", "stage": "finish"}},
            },
        },
    ]
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", json.dumps({validator: turns}))
    runner = CliRunner()
    opened = runner.invoke(cli_main, ["run", str(path), "--non-interactive"])
    assert opened.exit_code == 2, opened.output
    store = RunStore(tmp_path)
    rid = store.list_runs(limit=1)[0].id

    def resume(*args: str, code: int = 2) -> None:
        result = runner.invoke(cli_main, ["resume", rid, "--non-interactive", *args])
        assert result.exit_code == code, (result.output, result.exception)

    def state() -> RunState:
        current = store.get_run_state(rid)
        assert current is not None
        return current

    async def read_run() -> dict[str, Any]:
        app = create_app(tmp_path)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            response = await client.get(f"/api/v1/runs/{rid}")
            response.raise_for_status()
            return dict(response.json())

    assert state().decisions[-1].stage_id == "parse"
    resume("--answer", f"{validator}.cp_0.copies=three")
    assert "Expected int" in state().checkpoints[-1].question
    resume("--answer", f"{validator}.cp_1.copies=3")
    assert "Choose one of [1, 2]" in state().checkpoints[-1].question
    resume("--answer", f"{validator}.cp_2.copies=2")
    assert state().nodes["downstream"].attempt == 0
    assert "finish" not in state().stage_gates
    live = asyncio.run(read_run())
    assert (
        live["checkpoints"][-1]["graph_patch"]["retarget_stage_outputs"]
        == turns[1]["graph_patch"]["retarget_stage_outputs"]
    )
    prompt = (store.node_dir(rid, validator) / "workdir/turn_prompt.md").read_text(encoding="utf-8")
    assert '"copies": "2"' in prompt and "$source.text" in prompt
    resume("--answer", f"{validator}.cp_3=Approve Patch")
    current = state()
    assert current.nodes["fallback"].status == NodeStatus.SUCCESS
    assert current.nodes["downstream"].attempt == 0
    assert "finish" not in current.stage_gates
    assert current.checkpoints[-1].checkpoint_id == "cp_4"
    assert current.checkpoints[-1].graph_patch is not None
    assert (
        current.checkpoints[-1].graph_patch.reason == "Collect a separate note at the next stage."
    )
    resume("--answer", f"{validator}.cp_4=Approve Patch")
    current = state()
    history = [d for d in current.decisions if d.kind == "dag_changed"]
    assert [h.occurrence_id for h in history] == [f"{validator}.cp_3", f"{validator}.cp_4"]
    gate = current.stage_gates["finish"]
    assert gate.status == "WAITING"
    assert [f.ref for f in gate.fields] == ["$note.text"]
    assert current.nodes[validator].status == NodeStatus.SUCCESS
    assert current.workflow_snapshot is not None
    assert current.workflow_snapshot.nodes["broken"].meta is not None
    assert current.workflow_snapshot.nodes["broken"].meta.superseded_by == "fallback"
    assert current.workflow_snapshot.stages["parse"].outputs[1].ref == "$fallback.repeated"
    assert path.read_text(encoding="utf-8") == raw

    run = asyncio.run(read_run())
    assert run["workflow_snapshot"]["stages"]["parse"]["outputs"] == [
        {"ref": "$source.text", "label": "Original"},
        {"ref": "$fallback.repeated", "label": "Result"},
    ]
    outputs = {
        (p["node_id"], p["port"]): p["value"]["value"]
        for p in run["recorded_ports"]
        if p["status"] == "produced"
    }
    assert outputs["source", "text"] == "BAD"
    assert outputs["fallback", "repeated"] == "BADBAD"
    replay = json.loads((store.node_dir(rid, validator) / "agent_turns.json").read_bytes())
    assert replay["turns"][0]["user_answers"] == {"copies": "2"}
    assert [turn["turn_index"] for turn in replay["turns"]] == [0, 1, 2]


@pytest.mark.parametrize(
    "failure_point", ["before_journal", "before_snapshot", "process_exit", "after_receipt"]
)
def test_reconcile_approved_application_on_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure_point: str
) -> None:
    _init_workspace(tmp_path)
    monkeypatch.chdir(tmp_path)
    validator = stage_validator_node_id("main")
    patch = {
        "reason": "Use cleaned text",
        "add_nodes": {
            "cleaned": {"op": "phase4_ops/ops:SanitizeText", "inputs": {"text": "$source.text"}}
        },
        "retarget_stage_outputs": [
            {"stage": "main", "from": "$source.text", "to": "$cleaned.text"}
        ],
    }
    monkeypatch.setenv(
        "PLYNX_MOCK_AGENT_RESPONSES", json.dumps({"status": "propose_patch", "graph_patch": patch})
    )
    path = tmp_path / "workflows/recover.yaml"
    path.write_text(
        """version: 1
stages:
  main:
    outputs: [{ref: $source.text}]
    validator: {op: 'phase4_ops/ops:DemoSupervisor', mode: on_anomaly}
nodes:
  source:
    op: phase4_ops/ops:IngestDoc
    inputs: {raw_text: 'BAD: abc', emit_warning: Clean prefix}
""",
        encoding="utf-8",
    )
    runner = CliRunner()
    assert runner.invoke(cli_main, ["run", str(path), "--non-interactive"]).exit_code == 2
    store = RunStore(tmp_path)
    rid = store.list_runs(limit=1)[0].id

    args = ["resume", rid, "--non-interactive", "--answer", f"{validator}.cp_0=Approve Patch"]
    if failure_point == "process_exit":
        # Terminate the owner between the two atomic snapshot replacements.
        interrupted_process = """
import os
from plynx.cli import main
from plynx.store import run_store
write = run_store.atomic_write_bytes
def interrupt(path, data):
    write(path, data)
    if path.name == 'workflow.snapshot.yaml':
        os._exit(81)
run_store.atomic_write_bytes = interrupt
main()
"""
        stopped = subprocess.run(
            [sys.executable, "-c", interrupted_process, *args],
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert stopped.returncode == 81, stopped.stderr
    else:
        with monkeypatch.context() as fault:
            if failure_point == "before_journal":
                from plynx.engine import scheduler

                def fail_journal(path: Path, text: str) -> None:
                    if path.name == ".patch-application.json":
                        raise OSError("simulated application failure")
                    atomic_write_text(path, text)

                fault.setattr(scheduler, "atomic_write_text", fail_journal)
            elif failure_point == "after_receipt":
                unlink = Path.unlink

                def fail_cleanup(self: Path, missing_ok: bool = False) -> None:
                    if self.name == ".patch-application.json":
                        raise OSError("simulated interruption after commit")
                    unlink(self, missing_ok=missing_ok)

                fault.setattr(Path, "unlink", fail_cleanup)
            else:

                def interrupted(
                    self: RunStore,
                    run_id: str,
                    workflow_bytes: bytes,
                    *,
                    superseded_nodes: Sequence[str] = (),
                ) -> str:
                    raise OSError("simulated application failure")

                fault.setattr(RunStore, "update_workflow_snapshot", interrupted)
            failed = runner.invoke(cli_main, args)
            assert failed.exit_code == 1, failed.output
    partial = store.get_run_state(rid)
    assert partial is not None
    assert partial.decisions[0].answer == "Approve Patch"
    assert len([d for d in partial.decisions if d.kind == "dag_changed"]) == int(
        failure_point == "after_receipt"
    )

    resumed = runner.invoke(cli_main, ["resume", rid, "--non-interactive"])
    assert resumed.exit_code == 0, (resumed.output, resumed.exception)
    final = store.get_run_state(rid)
    assert final is not None
    assert [(d.kind, d.outcome) for d in final.decisions] == [
        ("checkpoint", "answered"),
        ("dag_changed", "applied"),
    ]
    assert final.nodes["source"].attempt == final.nodes["cleaned"].attempt == 1
    assert not (store.run_dir(rid) / ".patch-application.json").exists()


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        (
            {
                "retarget_stage_outputs": [
                    {"stage": "first", "from": "$other.text", "to": "$source.text"}
                ]
            },
            "No matching",
        ),
        (
            {
                "retarget_stage_outputs": [
                    {"stage": "first", "from": "$source.text", "to": "$absent.text"}
                ]
            },
            "missing node",
        ),
        (
            {
                "retarget_stage_outputs": [
                    {"stage": "first", "from": "$source.text", "to": "$later.summary"}
                ]
            },
            "belongs to stage",
        ),
        (
            {
                "retarget_stage_outputs": [
                    {"stage": "first", "from": "$source.text", "to": "$artifact.file"}
                ]
            },
            "port type mismatch",
        ),
        (
            {
                "retarget_stage_outputs": [
                    {"stage": "first", "from": "$source.text", "to": "$retired.text"}
                ]
            },
            "superseded producer",
        ),
        (
            {
                "retarget_stage_outputs": [
                    {"stage": "first", "from": "$source.text", "to": "$failed.text"}
                ]
            },
            "inactive producer",
        ),
        (
            {"add_nodes": {"list_dir": {"op": "standard_io/files:ListDirectory"}}},
            "Fresh file/directory uploads",
        ),
        (
            {"add_nodes": {"reader": {"op": "standard_io/demo:ReadText"}}},
            "Fresh file/directory uploads",
        ),
        (
            {
                "add_nodes": {
                    "reader": {"op": "standard_io/demo:ReadText", "inputs": {"path": "new.txt"}}
                }
            },
            "Fresh uploads",
        ),
        (
            {"add_nodes": {"copy": {"op": "phase4_ops/ops:TranslateFr"}}},
            "Missing repair input $copy.text",
        ),
        (
            {
                "add_nodes": {
                    "reader": {
                        "op": "standard_io/demo:ReadText",
                        "inputs": {"path": "$artifact.file"},
                    }
                }
            },
            None,
        ),
        ({"add_nodes": {"copy": {"op": "phase4_ops/ops:TranslateFr", "stage": "later"}}}, None),
    ],
)
def test_repair_destinations_and_active_stage_bindings(
    tmp_path: Path, changes: dict[str, Any], error: str | None
) -> None:
    registry = _init_workspace(tmp_path)
    raw = b"""version: 1
stages:
  first:
    outputs: [{ref: $source.text}]
  later: {}
nodes:
  source: {op: 'phase4_ops/ops:TranslateFr', stage: first, inputs: {text: Hello}}
  retired: {op: 'phase4_ops/ops:TranslateFr', stage: first, inputs: {text: Old}, meta: {superseded_by: source}}
  failed: {op: 'phase4_ops/ops:TranslateFr', stage: first, inputs: {text: Failed}}
  artifact: {op: 'standard_io/demo:WriteText', stage: first, inputs: {text: Hello}}
  later: {op: 'phase4_ops/ops:SummarizeText', stage: later}
"""
    result, candidate, _ = prepare_and_validate_patch(
        raw_yaml_bytes=raw,
        old_snapshot=parse_workflow_yaml(raw),
        registry=registry,
        default_stage="first",
        injected_by=stage_validator_node_id("first"),
        node_statuses={
            "source": NodeStatus.SUCCESS,
            "failed": NodeStatus.FAILED,
            "artifact": NodeStatus.SUCCESS,
        },
        patch=GraphPatchPayload.from_dict({"reason": "Repair inputs and outputs", **changes}),
    )
    if error and "Missing repair input $copy.text" in error:
        invalid, _, _ = prepare_and_validate_patch(
            raw_yaml_bytes=raw,
            old_snapshot=parse_workflow_yaml(raw),
            registry=registry,
            default_stage="first",
            injected_by=stage_validator_node_id("first"),
            run_inputs={"copy.text": None},
            patch=GraphPatchPayload.from_dict({"reason": "Bind input", **changes}),
        )
        assert any(
            "copy.text: This input cannot be null" in issue.message for issue in invalid.issues
        )
    if error:
        assert not result.valid and candidate is None
        assert any(error in issue.message for issue in result.issues), result.issues
    else:
        assert result.valid, result.issues


def test_featured_leaf_retarget_to_completed_output_preserves_lineage_and_label(
    tmp_path: Path,
) -> None:
    registry = _init_workspace(tmp_path)
    raw = b"""version: 1
stages:
  main:
    outputs: [{ref: $broken.summary}]
nodes:
  source: {op: 'phase4_ops/ops:TranslateFr', inputs: {text: Hello}}
  broken: {op: 'phase4_ops/ops:SummarizeText', inputs: {text: $source.text}}
  other: {op: 'phase4_ops/ops:TranslateFr', inputs: {text: Other}}
"""

    def retarget(
        node_id: str, recorded: list[str]
    ) -> tuple[SnapshotMutationResult, bytes | None, Workflow | None]:
        return prepare_and_validate_patch(
            raw_yaml_bytes=raw,
            old_snapshot=parse_workflow_yaml(raw),
            registry=registry,
            default_stage="main",
            injected_by=stage_validator_node_id("main"),
            node_statuses={
                "broken": NodeStatus.FAILED,
                "source": NodeStatus.SUCCESS,
                "other": NodeStatus.SUCCESS,
            },
            completed_outputs={node_id: recorded},
            patch=GraphPatchPayload(
                reason="Use the original text",
                retarget_stage_outputs=[
                    {"stage": "main", "from": "$broken.summary", "to": f"${node_id}.text"}
                ],
            ),
        )

    invalid, _, _ = retarget("other", ["text"])
    assert any("Lineage violation" in issue.message for issue in invalid.issues)
    absent, _, _ = retarget("source", [])
    assert any("no recorded output text" in issue.message for issue in absent.issues)
    valid, _, snapshot = retarget("source", ["text"])
    assert valid.valid and snapshot is not None
    assert snapshot.nodes["broken"].meta is not None
    assert snapshot.nodes["broken"].meta.superseded_by == "source"
    featured = snapshot.stages["main"].outputs[0]
    assert (featured.ref, featured.label) == ("$source.text", "summary")


LOGGED_SUPERVISOR = """

import os
from pathlib import Path


class LoadText(Op):
    TITLE = "Load text or fail with the configured message"

    class Outputs(TypedDict):
        text: str

    def run(self, text: str) -> Outputs:
        if message := os.environ.get("TEST_STAGE_ERROR"):
            raise RuntimeError(message)
        return {"text": text}


class LoggedSupervisor(StageValidatorOp):
    TITLE = "Supervisor that logs each provider call"

    def run(self, provider: str = "default", model: str = "", **extra: Any):
        def answer(*, turn_index, user_answers, **_):
            with Path(os.environ["TEST_CALLS"]).open("a", encoding="utf-8") as log:
                log.write(("answered" if user_answers else "asked") + "\\n")
            if os.environ["TEST_VALIDATOR"] == "repair":
                if turn_index == 0:
                    return {
                        "status": "propose_patch",
                        "graph_patch": {
                            "reason": "Clean the text.",
                            "add_nodes": {
                                "clean": {
                                    "op": "phase4_ops/ops:SanitizeText",
                                    "inputs": {"text": "$load.text"},
                                }
                            },
                            "rewire_inputs": {"finish": {"text": "$clean.text"}},
                        },
                    }
                return {"status": "completed", "outputs": {"summary": "Clean"}}
            if user_answers is None:
                question = {"id": "go", "question": "Continue?"}
                return {"status": "needs_input", "questions": [question]}
            raise RuntimeError("provider crashed")

        return self.run_agent(
            prompt="Check", provider=provider, model=model, mock_responses=answer, **extra
        )
"""

LOGGED_FLOW = b"""
stages:
  main:
    validator: {op: 'phase4_ops/ops:LoggedSupervisor', mode: always, allow_graph_edits: auto}
  end: {}
nodes:
  load: {op: 'phase4_ops/ops:LoadText', stage: main, inputs: {text: 'BAD: abc'}}
  other: {op: 'phase4_ops/ops:SummarizeText', stage: main, inputs: {text: x}}
  finish: {op: 'phase4_ops/ops:SummarizeText', stage: end, inputs: {text: $load.text}}
"""


def _logged_scheduler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, behavior: str
) -> tuple[Scheduler, Callable[[Coroutine[Any, Any, RunState]], tuple[RunState, list[str]]]]:
    _init_workspace(tmp_path)
    with (tmp_path / "custom_packs/phase4_ops/src/phase4_ops/ops.py").open(
        "a", encoding="utf-8"
    ) as ops:
        ops.write(LOGGED_SUPERVISOR)
    calls = tmp_path / "calls.txt"
    monkeypatch.setenv("TEST_CALLS", str(calls))
    monkeypatch.setenv("TEST_VALIDATOR", behavior)

    def execute(run: Coroutine[Any, Any, RunState]) -> tuple[RunState, list[str]]:
        calls.write_text("", encoding="utf-8")
        state = asyncio.run(run)
        return state, calls.read_text(encoding="utf-8").split()

    store = RunStore(tmp_path)
    return Scheduler(store, LocalExecutor(tmp_path), PackRegistry(tmp_path)), execute


def test_validator_asks_again_only_when_the_stage_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduler, execute = _logged_scheduler(tmp_path, monkeypatch, "question")
    store = scheduler.store
    monkeypatch.setenv("TEST_STAGE_ERROR", "Source is offline")
    options = SchedulerOptions(non_interactive=True)
    validator = stage_validator_node_id("main")

    paused, calls = execute(
        scheduler.run(parse_workflow_yaml(LOGGED_FLOW), workflow_bytes=LOGGED_FLOW, options=options)
    )
    assert paused.status == RunStatus.WAITING_FOR_USER and calls == ["asked"]
    answer = SchedulerOptions(non_interactive=True, answers={f"{validator}.cp_0": {"go": "yes"}})
    failed, calls = execute(scheduler.resume(paused.id, options=answer))
    assert failed.nodes[validator].status == NodeStatus.FAILED and calls == ["answered"]

    # The stage runs again with the same outcome, here and in a duplicated run.
    child = store.duplicate_run(failed.id)
    for run_id in (failed.id, child):
        retried, calls = execute(scheduler.resume(run_id, options=options))
        assert retried.nodes["load"].attempt == 2
        assert calls == ["answered"]

    monkeypatch.setenv("TEST_STAGE_ERROR", "Access denied")
    _, calls = execute(scheduler.resume(failed.id, options=options))
    assert calls == ["asked", "answered"]
    # The stage recovers, so its status and result change.
    monkeypatch.delenv("TEST_STAGE_ERROR")
    recovered, calls = execute(scheduler.resume(failed.id, options=options))
    assert recovered.nodes["load"].status == NodeStatus.SUCCESS
    assert calls == ["asked", "answered"]
    _, calls = execute(scheduler.resume(failed.id, options=options))
    assert calls == ["answered"]


def test_validator_makes_a_new_call_after_its_patch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduler, execute = _logged_scheduler(tmp_path, monkeypatch, "repair")
    done, calls = execute(
        scheduler.run(
            parse_workflow_yaml(LOGGED_FLOW),
            workflow_bytes=LOGGED_FLOW,
            options=SchedulerOptions(non_interactive=True),
        )
    )
    assert done.status == RunStatus.SUCCESS, done
    assert done.nodes["clean"].status == NodeStatus.SUCCESS
    assert calls == ["asked", "asked"]
    node_dir = scheduler.store.node_dir(done.id, stage_validator_node_id("main"))
    turns = json.loads((node_dir / "agent_turns.json").read_bytes())["turns"]
    assert [turn["status"] for turn in turns] == ["propose_patch", "completed"]
    assert json.loads((node_dir / "repair_replay.json").read_bytes())["next_turn"] == 1
