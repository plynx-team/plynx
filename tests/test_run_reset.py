"""Claims made while a scheduler is publishing its terminal status."""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import pytest
from plynx.api_models import RunStatus
from plynx.store import RunStore


@pytest.mark.parametrize("operation", ["reset", "duplicate"])
@pytest.mark.parametrize(
    ("owner_kind", "status"),
    [
        ("scheduler", RunStatus.SUCCESS),
        ("resume", RunStatus.FAILED),
        ("auto_resume", RunStatus.CANCELED),
    ],
)
def test_claim_run_waits_for_terminal_owner(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    owner_kind: Literal["scheduler", "resume", "auto_resume"],
    status: RunStatus,
    operation: Literal["reset", "duplicate"],
) -> None:
    store = RunStore(tmp_path)
    owner_token = "scheduler-token"
    run_id = store.create_run(
        workflow_path="workflow.yaml",
        workflow_bytes=b"version: 1\nnodes: {}\n",
        node_ids=[],
        status=RunStatus.WAITING_FOR_USER,
        owner_token=owner_token if owner_kind == "scheduler" else None,
    )
    if owner_kind != "scheduler":
        owner_token = store.claim_run(run_id, owner_kind)
        store.begin_resume(run_id, owner_token)
    store.update_run_status(run_id, status, finished_at=time.time())

    waiting = threading.Event()
    try_claim = store._try_claim

    def observe_claim(run_id: str, operation: str, token: str) -> bool:
        claimed = try_claim(run_id, operation, token)
        if not claimed:
            assert not store.handoff_requested(run_id)
            waiting.set()
        return claimed

    def finish_owner() -> None:
        assert waiting.wait(timeout=5)
        time.sleep(0.02)
        store.release_ownership(run_id, owner_token)

    monkeypatch.setattr(store, "_try_claim", observe_claim)
    with ThreadPoolExecutor(max_workers=1) as pool:
        release = pool.submit(finish_owner)
        token = store.claim_run(run_id, operation)
        release.result()

    state = store.get_run_state(run_id, owner_token=token)
    assert state and state.status == status
    store.release_ownership(run_id, token)


def test_reset_and_resume_appends_attempt_divider_with_monotonic_seq(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """plynx reset + resume records --- attempt 2 --- (attempt=2) with monotonic seq in combined.jsonl."""
    import asyncio
    import json

    from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
    from plynx.engine.reset import apply_reset, plan_reset
    from plynx.registry import PackRegistry
    from plynx.workflow.models import parse_workflow_yaml

    pack_dir = tmp_path / "custom_packs" / "log_reset_pack"
    src_dir = pack_dir / "src" / "log_reset_pack"
    src_dir.mkdir(parents=True)
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    (src_dir / "ops.py").write_text(
        """from __future__ import annotations

import sys
from typing import TypedDict

from plynx_sdk import Op


class TalkOp(Op):
    TITLE = "Talk"
    CACHEABLE = False

    class Outputs(TypedDict):
        text: str

    def run(self, text: str) -> Outputs:
        print(f"talk-out:{text}", flush=True)
        print(f"talk-err:{text}", file=sys.stderr, flush=True)
        return {"text": text}
""",
        encoding="utf-8",
    )
    (pack_dir / "pyproject.toml").write_text(
        '[project]\nname = "log-reset-pack"\nversion = "0.1.0"\nrequires-python = ">=3.11"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr("plynx.engine.runner.is_direct_builtin_pack", lambda _: True)

    store = RunStore(tmp_path)
    registry = PackRegistry(tmp_path)
    workflow = parse_workflow_yaml(
        b"""
version: 1
nodes:
  talk:
    op: log_reset_pack/ops:TalkOp
    inputs:
      text: hello
"""
    )

    scheduler = Scheduler(store, LocalExecutor(tmp_path), registry)
    first = asyncio.run(
        scheduler.run(
            workflow,
            workflow_path="flow.yaml",
            options=SchedulerOptions(non_interactive=True),
        )
    )
    assert first.status == RunStatus.SUCCESS

    plan = plan_reset(store, registry, first.id, ["talk"])
    apply_reset(store, registry, first.id, ["talk"], plan.plan_id)

    resumed = asyncio.run(
        scheduler.resume(first.id, options=SchedulerOptions(non_interactive=True))
    )
    assert resumed.status == RunStatus.SUCCESS

    combined_path = store.run_dir(first.id) / "logs" / "talk.combined.jsonl"
    records = [
        json.loads(line)
        for line in combined_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))

    attempt_entries = [r for r in records if r["source"] == "attempt"]
    assert len(attempt_entries) == 1
    assert attempt_entries[0]["attempt"] == 2
    assert attempt_entries[0]["text"] == "--- attempt 2 ---"

    divider_idx = records.index(attempt_entries[0])
    before = [(r["source"], r["text"]) for r in records[:divider_idx]]
    after = [(r["source"], r["text"]) for r in records[divider_idx + 1 :]]
    assert ("stdout", "talk-out:hello") in before
    assert ("stderr", "talk-err:hello") in before
    assert ("stdout", "talk-out:hello") in after
    assert ("stderr", "talk-err:hello") in after
