"""Run titles across the harness, scheduler, store, API, and CLI."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from shutil import copyfile

import httpx
import pytest
from click.testing import CliRunner, Result
from plynx.api_models import NodeStatus, RunStatus
from plynx.cli import main
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions
from plynx.engine.executor import ExecutionRequest, NodeResult
from plynx.engine.reset import apply_reset, plan_reset
from plynx.server import create_app
from plynx.store import RunStore
from plynx.workflow.models import load_workflow
from plynx_sdk import set_run_title
from plynx_sdk.protocol import (
    CheckpointManifest,
    OutputsManifest,
    ProtocolError,
    ResultManifest,
)

from tests.test_validator import EXAMPLE_WORKFLOW


def test_optional_manifest_title_and_sdk_context() -> None:
    set_run_title("outside a harness")
    with pytest.raises(TypeError, match="must be a string"):
        set_run_title(None)  # type: ignore[arg-type]

    for manifest in (
        CheckpointManifest(checkpoint_id="cp_0", question="What title?", allow_freeform=True),
        OutputsManifest(started_at=0, finished_at=1),
        ResultManifest(
            status="SUCCESS", cache_key="key", cache_hit=False, started_at=0, finished_at=1
        ),
    ):
        data = manifest.to_dict()
        assert "run_title" not in data
        model = type(manifest)
        assert model.from_dict({**data, "run_title": None}).to_dict() == data
        assert model.from_dict({**data, "run_title": "A title"}).run_title == "A title"
        with pytest.raises(ProtocolError, match="run_title"):
            model.from_dict({**data, "run_title": 123})


def test_titles_on_checkpoint_success_cache_duplicate_and_reset(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pack = tmp_path / "custom_packs" / "title_demo"
    source = pack / "src" / "title_demo"
    source.mkdir(parents=True)
    (source / "__init__.py").touch()
    (pack / "pyproject.toml").write_text(
        '[project]\nname = "title-demo"\nversion = "0.1.0"\n',
        encoding="utf-8",
        newline="\n",
    )
    (source / "ops.py").write_text(
        """from plynx_sdk import Op, set_run_title
from typing import TypedDict


class NameRun(Op):
    \"\"\"Name this run from a checkpoint answer.\"\"\"

    TITLE = "Name run"

    class Outputs(TypedDict):
        text: str

    def run(self) -> Outputs:
        set_run_title("  Waiting\\r\\n for\\t a   title ")
        answer = self.checkpoint("What title?", allow_freeform=True)
        self.set_run_title(f"Topic: {answer}")
        set_run_title("  \\n\\t ")
        return {"text": answer}
""",
        encoding="utf-8",
        newline="\n",
    )
    workflow_path = tmp_path / "title.yaml"
    workflow_path.write_text(
        "version: 1\nname: Titles\nnodes:\n  name:\n    op: title_demo/ops:NameRun\n",
        encoding="utf-8",
        newline="\n",
    )
    # Use an actual harness subprocess without installing the fixture pack.
    monkeypatch.setattr("plynx.engine.runner.is_direct_builtin_pack", lambda path: path == pack)
    store = RunStore(tmp_path)
    scheduler = Scheduler(store, LocalExecutor(tmp_path))
    workflow = load_workflow(workflow_path)
    answer = " first\r\n\t second " + ("long " * 30)
    normalized = " ".join(f"Topic: {answer}".split())
    expected = normalized[:119].rstrip() + "…"

    paused = asyncio.run(
        scheduler.run(workflow, options=SchedulerOptions(title="Launch", non_interactive=True))
    )
    assert paused.status == RunStatus.WAITING_FOR_USER
    assert paused.title == "Waiting for a title"
    assert (
        CheckpointManifest.from_json(
            (store.node_dir(paused.id, "name") / "checkpoint.json").read_bytes()
        ).run_title
        == paused.title
    )

    completed = asyncio.run(
        scheduler.resume(
            paused.id, options=SchedulerOptions(answers={"name.cp_0": answer}, non_interactive=True)
        )
    )
    assert completed.status == RunStatus.SUCCESS
    assert completed.title == expected
    assert completed.nodes["name"].attempt == 2

    cached = asyncio.run(
        scheduler.run(
            workflow,
            options=SchedulerOptions(
                title="Different launch title",
                answers={"name.cp_0": answer},
                non_interactive=True,
            ),
        )
    )
    assert cached.status == RunStatus.SUCCESS
    assert cached.title == expected
    assert cached.nodes["name"].cache_hit
    assert (
        ResultManifest.from_json(
            (store.node_dir(cached.id, "name") / "result.json").read_bytes()
        ).run_title
        == expected
    )

    child_id = store.duplicate_run(cached.id)
    child = store.get_run_state(child_id)
    assert child is not None and child.title is None
    assert json.loads((store.run_dir(child_id) / "run_manifest.json").read_bytes())["title"] is None

    plan = plan_reset(store, scheduler.registry, cached.id, ["name"])
    apply_reset(store, scheduler.registry, cached.id, ["name"], plan.plan_id)
    reset = store.get_run_state(cached.id)
    assert reset is not None and reset.status == RunStatus.PENDING and reset.title == expected
    assert (
        json.loads((store.run_dir(cached.id) / "run_manifest.json").read_bytes())["title"]
        == expected
    )


def test_migrate_schema_seven_run_title(tmp_path: Path) -> None:
    store = RunStore(tmp_path)
    run_id = store.create_run(
        workflow_path="flow.yaml",
        workflow_bytes=EXAMPLE_WORKFLOW.read_bytes(),
        node_ids=["pick", "echo"],
        status=RunStatus.SUCCESS,
    )
    with sqlite3.connect(store.db_path) as conn:
        conn.execute("ALTER TABLE runs DROP COLUMN title")
        conn.execute("PRAGMA user_version=7")

    store = RunStore(tmp_path)
    with sqlite3.connect(store.db_path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone() == (9,)
    assert store.list_runs()[0].title is None
    store.set_run_title(run_id, "Migrated title")
    assert store.list_runs()[0].title == "Migrated title"


@pytest.mark.parametrize("rename_via_cli", [False, True])
def test_idle_rename_handoff_api_and_cli(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rename_via_cli: bool,
) -> None:
    monkeypatch.chdir(tmp_path)
    copyfile(EXAMPLE_WORKFLOW, tmp_path / "flow.yaml")
    store = RunStore(tmp_path)

    async def check() -> None:
        started = asyncio.Event()
        unblock = asyncio.Event()

        class BlockingExecutor(LocalExecutor):
            async def run(self, request: ExecutionRequest) -> NodeResult:
                await request.notify_status(NodeStatus.RUNNING)
                started.set()
                await unblock.wait()
                return await super().run(request)

        async def wait_for_status(run_id: str, status: RunStatus) -> None:
            async with asyncio.timeout(10):
                while True:
                    state = await asyncio.to_thread(store.get_run_state, run_id)
                    if state is not None and state.status == status:
                        if status == RunStatus.WAITING_FOR_USER:
                            assert state.owner_pid is not None
                        return
                    await asyncio.sleep(0.01)

        def cli(*args: str) -> Result:
            return CliRunner().invoke(main, ["runs", *args])

        app = create_app(tmp_path, executor_factory=BlockingExecutor)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            launch = await client.post(
                "/api/v1/runs", json={"workflow_path": "flow.yaml", "title": " Launch "}
            )
            assert launch.status_code == 201, launch.text
            run_id = launch.json()["run_id"]
            detail = f"/api/v1/runs/{run_id}"
            await asyncio.wait_for(started.wait(), timeout=5)
            try:
                assert (await client.get(detail)).json()["title"] == "Launch"
                assert (await client.patch(detail, json={"title": "Busy"})).status_code == 409
                assert (await asyncio.to_thread(cli, run_id, "--title", "Busy")).exit_code == 1
            finally:
                unblock.set()

            await wait_for_status(run_id, RunStatus.WAITING_FOR_USER)
            if rename_via_cli:
                renamed = await asyncio.to_thread(cli, run_id, "--title", " Waiting ", "--json")
                assert renamed.exit_code == 0, renamed.output
                assert json.loads(renamed.output)["title"] == "Waiting"
            else:
                renamed_response = await client.patch(detail[:-2], json={"title": " Waiting "})
                assert renamed_response.status_code == 200, renamed_response.text
                assert renamed_response.json()["title"] == "Waiting"
                assert renamed_response.json()["owner_pid"] is None

            answer = await client.post(
                f"{detail}/checkpoints/pick/cp_0/answer", json={"answer": "foo"}
            )
            assert answer.status_code == 200, answer.text
            await wait_for_status(run_id, RunStatus.SUCCESS)

            updated = await client.patch(detail, json={"title": "Finished"})
            assert updated.status_code == 200 and updated.json()["title"] == "Finished"
            result = await asyncio.to_thread(cli, run_id, "--title", "Done", "--json")
            assert result.exit_code == 0 and json.loads(result.output)["title"] == "Done"
            result = await asyncio.to_thread(cli, run_id, "--title", "", "--json")
            assert result.exit_code == 0 and json.loads(result.output)["title"] is None
            assert (await client.patch(detail, json={"title": "Done again"})).status_code == 200
            cleared = await client.patch(detail, json={"title": ""})
            assert cleared.status_code == 200 and cleared.json()["title"] is None
            events = await client.get(f"{detail}/stream")
            assert '"title":null' in events.text
            for invalid in ("\nend", "end\t", "a\x00b", "x" * 121):
                assert (await client.patch(detail, json={"title": invalid})).status_code == 422

    asyncio.run(check())


def test_cli_title_at_launch_and_flag_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    store = RunStore(tmp_path)
    runner = CliRunner()
    launched = runner.invoke(
        main,
        ["run", "--title", "  First run  ", "--answer", "pick.cp_0=foo", str(EXAMPLE_WORKFLOW)],
    )
    assert launched.exit_code == 0, launched.output
    (run,) = store.list_runs()
    assert run.title == "First run"
    table = runner.invoke(main, ["runs"])
    assert run.id in table.output and "First run" in table.output
    for args in (
        ["runs", "--title", ""],
        ["runs", run.id, "--stats", "--title", "value"],
        ["runs", run.id, "--title", "line\nbreak"],
        ["run", "--title", "x" * 121, str(EXAMPLE_WORKFLOW)],
    ):
        assert runner.invoke(main, args).exit_code == 2
