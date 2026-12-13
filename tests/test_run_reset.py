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
