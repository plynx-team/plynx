"""Integration tests for Phase 3 (FEAT-AGT-1b) in ``plynx``:
- 4-level ``provider`` and ``model`` resolution & ``plynx-cache-1`` cache-key invalidation
- ``agent_concurrency`` semaphore separate from CPU ``concurrency``
- End-to-end ``Scheduler`` + ``LocalExecutor`` execution with 0-token checkpoint replay
- ``PackRegistry`` ``agent.models`` suggestions, CLI ``--agent-provider``/``--agent-model``,
  and FastAPI ``GET /runs/{run_id}/nodes/{node_id}/agent-turns``
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from collections.abc import Coroutine
from pathlib import Path
from typing import Any

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient
from plynx.api_models import (
    CheckpointResolvedEvent,
    NodeCheckpointEvent,
    RunState,
    RunStatus,
    StageApprovalEvent,
    StageGateStatus,
    StageResolvedEvent,
)
from plynx.cas import resolve_own_agent_config
from plynx.cli import main as cli_main
from plynx.config import load_workspace_config, resolve_effective_agent_config
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.reset import apply_reset, plan_reset
from plynx.registry import PackRegistry
from plynx.server import create_app
from plynx.store import RunStore
from plynx.workflow.models import NodeSpec, Stage, parse_workflow_yaml
from plynx_sdk.protocol import AgentProvider, AgentTurnsManifest, InputsManifest, ScalarValue


def _create_agent_custom_pack(workspace: Path) -> Path:
    """Create a stdlib-only custom pack defining Choice A and Choice B AgentOps."""
    pack_dir = workspace / "custom_packs" / "agent_demo"
    src_dir = pack_dir / "src" / "agent_demo"
    src_dir.mkdir(parents=True, exist_ok=True)
    sdk_root = Path(__file__).resolve().parent.parent / "packages" / "plynx-sdk"
    (pack_dir / "pyproject.toml").write_text(
        '[project]\nname = "agent-demo"\nversion = "0.1.0"\n'
        'requires-python = ">=3.11"\n'
        'dependencies = ["plynx-sdk"]\n\n'
        "[tool.uv.sources]\n"
        f'plynx-sdk = {{ path = "{sdk_root.as_posix()}", editable = true }}\n\n'
        "[build-system]\n"
        'requires = ["uv_build>=0.9.0,<0.10"]\n'
        'build-backend = "uv_build"\n\n'
        "[tool.uv.build-backend]\n"
        'module-name = "agent_demo"\n',
        encoding="utf-8",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(
        "from pathlib import Path\n"
        "import time\n"
        "from typing import Any, TypedDict\n"
        "from plynx_sdk import AgentOp, AgentProviderLiteral, MarkdownFile\n\n"
        "class ChoiceASummarizer(AgentOp):\n"
        '    """Summarize input notes with an agent."""\n'
        '    TITLE = "Choice A Summarizer"\n'
        '    CATEGORY = "Agents"\n\n'
        "    class Outputs(TypedDict):\n"
        "        report: MarkdownFile\n"
        "        used_model: str\n\n"
        "class SlowMockAgent(AgentOp):\n"
        '    """Sleep briefly inside run() while tracking active concurrency on disk."""\n'
        '    TITLE = "Slow Mock Agent"\n'
        "    CACHEABLE = False\n\n"
        "    class Outputs(TypedDict):\n"
        "        peak_seen: int\n\n"
        "    def run(\n"
        "        self,\n"
        "        tracker_dir: str,\n"
        "        prompt_file: MarkdownFile | None = None,\n"
        "        prompt: str = '',\n"
        "        provider: AgentProviderLiteral = 'default',\n"
        "        model: str = '',\n"
        "        **extra: Any,\n"
        "    ) -> Outputs:\n"
        "        tdir = Path(tracker_dir)\n"
        "        my_token = tdir / f'active_{id(self)}_{time.time_ns()}'\n"
        "        my_token.write_text('1', encoding='utf-8')\n"
        "        try:\n"
        "            peaks: list[int] = []\n"
        "            for _ in range(8):\n"
        "                peaks.append(len(list(tdir.glob('active_*'))))\n"
        "                time.sleep(0.03)\n"
        "            res = self.run_agent(\n"
        "                prompt=prompt or 'check',\n"
        "                provider=provider,\n"
        "                model=model,\n"
        "                mock_responses={'status': 'completed', 'outputs': {'peak_seen': max(peaks)}},\n"
        "            )\n"
        "            return {'peak_seen': int(res['peak_seen'])}\n"
        "        finally:\n"
        "            my_token.unlink(missing_ok=True)\n",
        encoding="utf-8",
    )
    return pack_dir


def test_four_level_provider_and_model_precedence(tmp_path: Path) -> None:
    """Verify 4-level precedence: plynx.yaml < workflow.yaml < CLI flag < node input < --set."""
    (tmp_path / "plynx.yaml").write_text(
        "agent:\n"
        "  provider: claude\n"
        "  model: claude-sonnet-4-5\n"
        "  agent_concurrency: 3\n"
        "  models:\n"
        "    - claude-sonnet-4-5\n"
        "    - gpt-5\n",
        encoding="utf-8",
    )
    cfg = load_workspace_config(tmp_path)
    assert cfg.agent_provider == AgentProvider.CLAUDE
    assert cfg.agent_model == "claude-sonnet-4-5"
    assert cfg.agent_concurrency == 3
    assert cfg.agent_models == ["claude-sonnet-4-5", "gpt-5"]

    # Level 1: plynx.yaml wins when everything else is default/empty
    assert resolve_effective_agent_config(
        workspace_config=cfg,
        node_provider="default",
        node_model="",
        env={},
    ) == ("claude", "claude-sonnet-4-5")

    # Level 2: workflow.yaml overrides plynx.yaml
    assert resolve_effective_agent_config(
        workspace_config=cfg,
        workflow_provider="cursor",
        workflow_model="cursor-fast",
        node_provider="default",
        node_model="",
        env={},
    ) == ("cursor", "cursor-fast")

    # Level 3: CLI --agent-provider / --agent-model overrides workflow.yaml when node uses default
    assert resolve_effective_agent_config(
        workspace_config=cfg,
        workflow_provider="cursor",
        workflow_model="cursor-fast",
        cli_provider="codex",
        cli_model="gpt-5",
        node_provider="default",
        node_model="",
        env={},
    ) == ("codex", "gpt-5")

    # Level 4: Explicit non-default node input in YAML wins over CLI --agent-provider
    assert resolve_effective_agent_config(
        workspace_config=cfg,
        workflow_provider="cursor",
        workflow_model="cursor-fast",
        cli_provider="mock",
        cli_model="gpt-5",
        node_provider="gemini",
        node_model="gemini-2.5-pro",
        env={},
    ) == ("gemini", "gemini-2.5-pro")

    # --set node.provider / --set node.model overrides node input in YAML
    assert resolve_effective_agent_config(
        workspace_config=cfg,
        workflow_provider="cursor",
        workflow_model="cursor-fast",
        cli_provider="codex",
        cli_model="gpt-5",
        node_provider="gemini",
        node_model="gemini-2.5-pro",
        set_provider="mock",
        set_model="mock-override",
        env={},
    ) == ("mock", "mock-override")


def test_pack_registry_attaches_model_suggestions_from_plynx_yaml(tmp_path: Path) -> None:
    """PackRegistry attaches agent.models from plynx.yaml as suggestions on AgentOp model ports."""
    _create_agent_custom_pack(tmp_path)
    (tmp_path / "plynx.yaml").write_text(
        "packs:\n  - custom_packs\nagent:\n  models:\n    - sonnet-4.5\n    - gpt-5\n",
        encoding="utf-8",
    )
    reg = PackRegistry(tmp_path)
    op_entry = reg.get("agent_demo/ops:ChoiceASummarizer")
    assert op_entry is not None
    assert op_entry.valid is True
    assert op_entry.agent_role == "agent"
    model_port = next(p for p in op_entry.inputs if p.name == "model")
    assert model_port.suggestions == ["sonnet-4.5", "gpt-5"]


def test_e2e_agent_op_checkpoint_replay_cache_invalidation_and_rest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """End-to-end CLI/Engine/REST test: 0-token replay, cache invalidation on model change, and /agent-turns."""
    _create_agent_custom_pack(tmp_path)
    (tmp_path / ".plynx").mkdir(parents=True, exist_ok=True)
    (tmp_path / "workflows").mkdir(parents=True, exist_ok=True)
    (tmp_path / "plynx.yaml").write_text(
        "workflows: workflows\npacks:\n  - custom_packs\nagent:\n  provider: mock\n  model: m-v1\n",
        encoding="utf-8",
    )

    mock_script = tmp_path / "mock_turns.json"
    mock_script.write_text(
        json.dumps(
            {
                "summarize": [
                    {
                        "status": "needs_input",
                        "session_id": "e2e_sid_1",
                        "questions": [
                            {
                                "id": "tone",
                                "question": "Select summary tone",
                                "options": ["concise", "detailed"],
                                "allow_freeform": False,
                            }
                        ],
                    },
                    {
                        "status": "completed",
                        "session_id": "e2e_sid_1",
                        "outputs": {
                            "report": "# Concise Report\n\nVerified.",
                            "used_model": "ok",
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(mock_script))
    monkeypatch.chdir(tmp_path)

    wf_file = tmp_path / "workflows" / "summarize.yaml"
    wf_file.write_text(
        "version: 1\n"
        "name: summarize\n"
        "nodes:\n"
        "  summarize:\n"
        "    op: agent_demo/ops:ChoiceASummarizer\n"
        "    inputs:\n"
        "      prompt: 'Summarize these notes'\n"
        "      notes: 'Latency dropped 40%'\n",
        encoding="utf-8",
    )

    runner = CliRunner()
    # 1. Non-interactive run hits Turn 0 needs_input -> exits 2 (WAITING_FOR_USER)
    res1 = runner.invoke(cli_main, ["run", "--non-interactive", str(wf_file)])
    assert res1.exit_code == 2

    store = RunStore(tmp_path)
    runs = store.list_runs(limit=5)
    assert len(runs) == 1
    run_id = runs[0].id

    # Verify effective provider & model were materialized into inputs.json before cache key
    inputs_disk = InputsManifest.from_json(
        (store.node_dir(run_id, "summarize") / "inputs.json").read_bytes()
    )
    assert inputs_disk.inputs["provider"].to_dict() == {"kind": "scalar", "value": "mock"}
    assert inputs_disk.inputs["model"].to_dict() == {"kind": "scalar", "value": "m-v1"}

    # Mutate mock_turns.json Turn 0 to INVALID status to prove Attempt 2 replays Turn 0 from
    # agent_turns.json rather than re-reading Turn 0 from the mock provider!
    mock_script.write_text(
        json.dumps(
            {
                "summarize": [
                    {"status": "INVALID_IF_RE_EXECUTED"},
                    {
                        "status": "completed",
                        "session_id": "e2e_sid_1",
                        "outputs": {
                            "report": "# Concise Report\n\nVerified.",
                            "used_model": "ok",
                        },
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    # 2. Resume with batch answer -> replays Turn 0 in 0 tokens, runs Turn 1, exits 0!
    res2 = runner.invoke(
        cli_main,
        [
            "resume",
            run_id,
            "--non-interactive",
            "--answer",
            "summarize.cp_0.tone=concise",
        ],
    )
    assert res2.exit_code == 0, res2.output

    turns_disk = AgentTurnsManifest.from_json(
        (store.node_dir(run_id, "summarize") / "agent_turns.json").read_bytes()
    )
    assert len(turns_disk.turns) == 2
    assert turns_disk.turns[0].user_answers == {"tone": "concise"}
    assert turns_disk.turns[1].status.value == "completed"

    # 3. Verify GET /api/v1/runs/{run_id}/nodes/{node_id}/agent-turns REST endpoint
    app = create_app(tmp_path)
    with TestClient(app) as client:
        resp = client.get(f"/api/v1/runs/{run_id}/nodes/summarize/agent-turns")
        assert resp.status_code == 200
        body = resp.json()
        assert body["schema"] == 1
        assert len(body["turns"]) == 2
        assert body["turns"][0]["session_id"] == "e2e_sid_1"
        assert body["turns"][0]["user_answers"] == {"tone": "concise"}
        assert body["turns"][1]["status"] == "completed"

    # 4. Verify cache hit vs cache invalidation when --agent-model changes
    single_turn_script = tmp_path / "single_turn.json"
    single_turn_script.write_text(
        json.dumps(
            {
                "status": "completed",
                "outputs": {"report": "# Cached Report\n", "used_model": "m1"},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_MOCK_AGENT_RESPONSES", str(single_turn_script))

    r_fresh = runner.invoke(
        cli_main,
        ["run", "--non-interactive", "--agent-model", "model-alpha", str(wf_file)],
    )
    assert r_fresh.exit_code == 0
    fresh_id = store.list_runs(limit=1)[0].id
    fresh_state = store.get_run_state(fresh_id)
    assert fresh_state is not None
    assert fresh_state.nodes["summarize"].cache_hit is False

    # Same model -> cache hit!
    r_hit = runner.invoke(
        cli_main,
        ["run", "--non-interactive", "--agent-model", "model-alpha", str(wf_file)],
    )
    assert r_hit.exit_code == 0
    hit_id = store.list_runs(limit=1)[0].id
    hit_state = store.get_run_state(hit_id)
    assert hit_state is not None
    assert hit_state.nodes["summarize"].cache_hit is True

    # Different --agent-model -> cache invalidated (cache_hit is False)!
    r_miss = runner.invoke(
        cli_main,
        ["run", "--non-interactive", "--agent-model", "model-beta", str(wf_file)],
    )
    assert r_miss.exit_code == 0
    miss_id = store.list_runs(limit=1)[0].id
    miss_state = store.get_run_state(miss_id)
    assert miss_state is not None
    assert miss_state.nodes["summarize"].cache_hit is False


def test_agent_concurrency_semaphore_limits_parallel_agent_ops(tmp_path: Path) -> None:
    """agent_concurrency=1 serializes AgentOp executions even when CPU concurrency=4."""
    _create_agent_custom_pack(tmp_path)
    tracker_dir = tmp_path / "tracker"
    tracker_dir.mkdir(parents=True)
    (tmp_path / "plynx.yaml").write_text(
        "packs:\n  - custom_packs\nconcurrency: 4\nagent:\n  provider: mock\n  agent_concurrency: 1\n",
        encoding="utf-8",
    )

    wf_yaml = (
        "version: 1\n"
        "name: parallel_agents\n"
        "concurrency: 4\n"
        "nodes:\n"
        "  a1:\n"
        "    op: agent_demo/ops:SlowMockAgent\n"
        f"    inputs:\n      tracker_dir: {tracker_dir.as_posix()!r}\n"
        "  a2:\n"
        "    op: agent_demo/ops:SlowMockAgent\n"
        f"    inputs:\n      tracker_dir: {tracker_dir.as_posix()!r}\n"
        "  a3:\n"
        "    op: agent_demo/ops:SlowMockAgent\n"
        f"    inputs:\n      tracker_dir: {tracker_dir.as_posix()!r}\n"
    )
    wf = parse_workflow_yaml(wf_yaml)
    store = RunStore(tmp_path)
    reg = PackRegistry(tmp_path)
    executor = LocalExecutor(tmp_path)
    scheduler = Scheduler(store, executor, reg)

    t0 = time.monotonic()
    final_state = asyncio.run(
        scheduler.run(
            wf,
            workflow_bytes=wf_yaml.encode("utf-8"),
            options=SchedulerOptions(concurrency=4, non_interactive=True),
        )
    )
    _ = time.monotonic() - t0
    assert final_state.status.value == "SUCCESS"

    for nid in ("a1", "a2", "a3"):
        res_json = json.loads(
            (store.node_dir(final_state.id, nid) / "result.json").read_text(encoding="utf-8")
        )
        assert res_json["outputs"]["peak_seen"]["value"] == 1


def test_reset_agent_resumes_fresh_with_warm_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = Path(__file__).parent / "fakes" / "reset_provider.py"
    monkeypatch.setenv(
        "PLYNX_AGENT_CUSTOM_COMMAND",
        f'"{sys.executable}" "{provider}" --session={{session_id}} "{{prompt_file}}"',
    )
    wf = parse_workflow_yaml("""
stages:
  prepare: {require_approval: true}
  finish: {}
nodes:
  ask: {op: 'standard_io/agent:AgentText', stage: prepare, inputs: {provider: custom, prompt: Choose}}
  sibling: {op: 'standard_io/text:Concat', stage: prepare, inputs: {a: Independent}}
  echo: {op: 'standard_io/text:Concat', stage: finish, inputs: {a: $ask.text}}
""")
    store, registry = RunStore(tmp_path), PackRegistry(tmp_path)
    scheduler = Scheduler(store, LocalExecutor(tmp_path), registry)
    options = SchedulerOptions(non_interactive=True)
    initial = asyncio.run(scheduler.run(wf, options=options))
    rid = initial.id
    node_dir = store.node_dir(rid, "ask")

    def resume() -> RunState:
        return asyncio.run(scheduler.resume(rid, options=options))

    def answer_and_approve(waiting: RunState) -> RunState:
        (cp,) = waiting.checkpoints
        assert cp.answer is None and cp.checkpoint_id == "cp_0"
        assert store.answer_checkpoint(
            rid, "ask", cp.checkpoint_id, '{"confirm":"yes"}', occurrence_id=cp.occurrence_id
        )
        gate = resume().stage_gates["prepare"]
        assert gate.status == StageGateStatus.WAITING
        # Reopening a run while the same approval is pending preserves its notification.
        assert resume().stage_gates["prepare"] == gate
        assert store.approve_stage_gate(
            rid, "prepare", kind=gate.kind, occurrence_id=gate.occurrence_id
        )
        done = resume()
        assert done.id == rid and done.status == RunStatus.SUCCESS
        return done

    def sessions() -> list[str | None]:
        turns = AgentTurnsManifest.from_json((node_dir / "agent_turns.json").read_bytes())
        return [turn.session_id for turn in turns.turns]

    assert initial.status == RunStatus.WAITING_FOR_USER
    (original_session,) = sessions()
    assert original_session
    first = answer_and_approve(initial)
    assert sessions() == [original_session, original_session]
    assert first.nodes["ask"].cache_key and store.get_cache_entry(first.nodes["ask"].cache_key)
    assert not first.nodes["echo"].cache_hit

    # Warm the unanswered key too, using a real one-turn provider with the same inputs.
    single_turn = tmp_path / "single_turn.py"
    single_turn.write_text(
        'print(\'{"status":"completed","outputs":{"text":"unused"}}\')', encoding="utf-8"
    )
    with monkeypatch.context() as warm:
        warm.setenv("PLYNX_AGENT_CUSTOM_COMMAND", f'"{sys.executable}" "{single_turn}"')
        warm_flow = wf.model_copy(
            update={"nodes": {"ask": wf.nodes["ask"]}, "stages": {"prepare": Stage()}}
        )
        cached = asyncio.run(scheduler.run(warm_flow, options=options))
        assert cached.status == RunStatus.SUCCESS and not cached.nodes["ask"].cache_hit
        assert cached.nodes["ask"].cache_key != first.nodes["ask"].cache_key

    plan = plan_reset(store, registry, rid, ["ask"])
    apply_reset(store, registry, rid, plan.roots, plan.plan_id)
    fresh = resume()
    assert fresh.status == RunStatus.WAITING_FOR_USER
    assert fresh.checkpoints[0].occurrence_id != initial.checkpoints[0].occurrence_id
    assert fresh.checkpoints[0].questions != initial.checkpoints[0].questions
    (new_session,) = sessions()
    assert new_session and new_session != original_session
    assert store.reset_execution_state(rid)[0] == {"ask"}

    second = answer_and_approve(fresh)
    assert sessions() == [new_session, new_session]
    assert second.nodes["ask"].attempt == 2 and not second.nodes["ask"].cache_hit
    assert second.nodes["ask"].cache_key == first.nodes["ask"].cache_key
    assert second.nodes["echo"].cache_hit and second.nodes["echo"].attempt == 0
    assert second.nodes["sibling"] == first.nodes["sibling"]
    assert store.reset_execution_state(rid)[0] == set()

    events = store.event_log(rid).read_after(0)
    checkpoints = [s.checkpoints[0].occurrence_id for s in (first, second)]
    gates = [s.stage_gates["prepare"].occurrence_id for s in (first, second)]
    assert gates[0] != gates[1]

    assert [
        e.data.occurrence_id for e in events if isinstance(e, NodeCheckpointEvent)
    ] == checkpoints
    assert [
        e.data.occurrence_id for e in events if isinstance(e, CheckpointResolvedEvent)
    ] == checkpoints
    assert [e.data.occurrence_id for e in events if isinstance(e, StageApprovalEvent)] == gates
    assert [e.data.occurrence_id for e in events if isinstance(e, StageResolvedEvent)] == gates


def test_own_agent_config_ignores_inherited_values() -> None:
    def own(inputs: dict[str, Any], run_inputs: dict[str, Any] | None = None) -> dict[str, str]:
        spec = NodeSpec.model_validate({"op": "p/ops:Ask", "inputs": inputs})
        outputs = {"pick": {"name": ScalarValue(value="m-wired")}}
        return resolve_own_agent_config("ask", spec, outputs, run_inputs)

    assert own({}) == {}
    assert own({"provider": "default", "model": " "}) == {}
    assert own({"provider": "mock", "model": "$pick.name"}) == {
        "provider": "mock",
        "model": "m-wired",
    }
    assert own({"model": "m1"}, {"ask.model": "m2", "other.model": "m3"}) == {"model": "m2"}
    assert own({"model": "m1"}, {"ask.model": "", "__agent_model__": "m3"}) == {}


def test_resume_matches_turns_by_request(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Completed items replay across config changes, duplication and removed items."""
    pack = _create_agent_custom_pack(tmp_path)
    (pack / "src/agent_demo/items.py").write_text(
        """import os
from pathlib import Path
from typing import TypedDict

from plynx_sdk import AgentOp


class AskItems(AgentOp):
    TITLE = "Ask once per item"
    ALLOW_EXTRA_INPUTS = False

    class Outputs(TypedDict):
        text: str

    def run(self, items: list, provider: str = "default", model: str = "") -> Outputs:
        answers = []
        for item in items:

            def answer(**_):
                with Path(os.environ["TEST_CALLS"]).open("a", encoding="utf-8") as log:
                    log.write(item + "\\n")
                if item == os.environ["TEST_CRASH_ON"]:
                    raise RuntimeError("provider crashed")
                return {"status": "completed", "outputs": {"text": item.lower()}}

            out = self.run_agent(
                prompt=f"Do {item}", provider=provider, model=model, mock_responses=answer
            )
            answers.append(out["text"])
        return {"text": "".join(answers)}
""",
        encoding="utf-8",
    )
    calls = tmp_path / "calls.txt"
    monkeypatch.setenv("TEST_CALLS", str(calls))
    monkeypatch.setenv("TEST_CRASH_ON", "C")

    other = tmp_path / "other_provider.py"
    other.write_text(
        "import os\n"
        "with open(os.environ['TEST_CALLS'], 'a', encoding='utf-8') as log:\n"
        "    log.write('custom\\n')\n"
        'print(\'{"status": "completed", "outputs": {"text": "x"}}\')\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("PLYNX_AGENT_CUSTOM_COMMAND", f'"{sys.executable}" "{other}"')

    def configure(model: str, provider: str = "mock") -> None:
        (tmp_path / "plynx.yaml").write_text(
            f"packs: [custom_packs]\nagent: {{provider: {provider}, model: {model}}}\n",
            encoding="utf-8",
        )

    configure("m1")
    store = RunStore(tmp_path)
    scheduler = Scheduler(store, LocalExecutor(tmp_path), PackRegistry(tmp_path))
    # The node cache would hide which turns are replayed.
    options = SchedulerOptions(non_interactive=True, no_cache=True)

    def new_calls(run: Coroutine[Any, Any, RunState], status: RunStatus) -> list[str]:
        calls.write_text("", encoding="utf-8")
        state = asyncio.run(run)
        assert state.status == status, state
        return calls.read_text(encoding="utf-8").split()

    flow = b"nodes:\n  ask: {op: 'agent_demo/items:AskItems', inputs: {items: [A, B, C]}}\n"
    first = scheduler.run(parse_workflow_yaml(flow), workflow_bytes=flow, options=options)
    assert new_calls(first, RunStatus.FAILED) == ["A", "B", "C"]
    rid = store.list_runs(limit=1)[0].id
    assert new_calls(scheduler.resume(rid, options=options), RunStatus.FAILED) == ["C"]

    # The workspace model is inherited, so a new default keeps the recorded turns.
    configure("m2")
    assert new_calls(scheduler.resume(rid, options=options), RunStatus.FAILED) == ["C"]
    child = store.duplicate_run(rid)
    assert new_calls(scheduler.resume(child, options=options), RunStatus.FAILED) == ["C"]

    # The same holds for an inherited provider, but not for one set on the operation's input.
    own_provider = store.duplicate_run(rid)
    configure("m2", provider="custom")
    assert new_calls(scheduler.resume(child, options=options), RunStatus.SUCCESS) == ["custom"]
    configure("m2")
    (store.run_dir(own_provider) / "workflow.snapshot.yaml").write_bytes(
        flow.replace(b"[A, B, C]", b"[A, B, C], provider: custom")
    )
    asked_again = new_calls(scheduler.resume(own_provider, options=options), RunStatus.SUCCESS)
    assert asked_again == ["custom"] * 3

    snapshot = store.run_dir(rid) / "workflow.snapshot.yaml"
    snapshot.write_bytes(flow.replace(b"[A, B, C]", b"[B, C]"))
    assert new_calls(scheduler.resume(rid, options=options), RunStatus.FAILED) == ["C"]

    # A model on the operation's own input is part of the request.
    monkeypatch.setenv("TEST_CRASH_ON", "")
    snapshot.write_bytes(flow.replace(b"[A, B, C]", b"[B, C], model: m2"))
    assert new_calls(scheduler.resume(rid, options=options), RunStatus.SUCCESS) == ["B", "C"]
    result = json.loads((store.node_dir(rid, "ask") / "result.json").read_bytes())
    assert result["outputs"]["text"]["value"] == "bc"
