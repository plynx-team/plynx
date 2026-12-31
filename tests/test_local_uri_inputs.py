"""File and directory URI selection, uploads, and workflow execution."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest
from click.testing import CliRunner
from plynx.api_models import NodeStatus
from plynx.cas.cache_key import SourceHashCache
from plynx.cli import main
from plynx.engine import runner
from plynx.engine.executor import ExecutionRequest
from plynx.engine.typed_reviews import freeze_review
from plynx.registry import PackRegistry, is_direct_builtin_pack
from plynx.server import app as server_app
from plynx.server.routes import ops as upload_routes
from plynx.store import RunStore
from plynx_sdk import path_from_file_uri
from plynx_sdk.protocol import InputsManifest, ResultManifest, ScalarValue
from starlette.requests import Request

OP_SOURCE = '''
from typing import Annotated, TypedDict

import plynx_sdk as sdk
from plynx_sdk import FileUri, Media, op

class Outputs(TypedDict):
    file: str
    folder: str

@op(title="Echo local URIs")
def echo(video: Annotated[FileUri, Media("video/*")], dataset: sdk.DirectoryUri) -> Outputs:
    """Return the local URIs passed to the operation."""
    assert isinstance(video, str)
    assert isinstance(dataset, str)
    return {"file": video, "folder": dataset}
'''
WORKFLOW = """\
version: 1
name: local_uris
stages:
  pick:
    title: Choose sources
    inputs:
      - ref: $sources.video
      - ref: $sources.dataset
    outputs:
      - ref: $sources.folder
nodes:
  sources:
    op: uri_test/sources:echo
    stage: pick
  downstream:
    op: standard_io/demo:Echo
    stage: pick
    inputs:
      text: $sources.file
"""


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "workspace"
    pack = root / "custom_packs" / "uri_test"
    src = pack / "src" / "uri_test"
    src.mkdir(parents=True)
    (src / "sources.py").write_text(OP_SOURCE, encoding="utf-8")
    (pack / "pyproject.toml").write_text(
        '[project]\nname = "uri_test"\nversion = "0.1.0"\n'
        'description = "Echo local file and directory URIs."\n',
        encoding="utf-8",
    )
    (root / "plynx.yaml").write_text("workflows: workflows\n", encoding="utf-8")
    (root / "workflows").mkdir()
    (root / "workflows" / "uris.yaml").write_text(WORKFLOW, encoding="utf-8")
    # Run the real harness in the current test environment for the stdlib-only test pack.
    monkeypatch.setattr(
        runner, "is_direct_builtin_pack", lambda path: path == pack or is_direct_builtin_pack(path)
    )
    return root.resolve()


async def _upload_folder(
    client: httpx.AsyncClient, paths: list[str], contents: list[bytes]
) -> httpx.Response:
    return await client.post(
        "/api/v1/uploads/directory",
        data={"paths": json.dumps(paths)},
        files=[("files", ("entry", data)) for data in contents],
    )


def _assert_result(root: Path, run_id: str, video_uri: str, dataset_uri: str) -> None:
    nodes = root / ".plynx" / "runs" / run_id / "nodes"
    result = ResultManifest.from_json(
        (nodes / "sources" / "result.json").read_text(encoding="utf-8")
    )
    assert result.outputs == {
        "file": ScalarValue(value=video_uri),
        "folder": ScalarValue(value=dataset_uri),
    }
    assert not list((nodes / "sources" / "inputs").glob("*"))
    assert not any(path.is_file() for path in (root / ".plynx" / "cache" / "blobs").rglob("*"))


@pytest.mark.parametrize("method", ["paste", "browse", "upload"])
def test_run_with_selected_uri_inputs(
    workspace: Path, method: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = workspace.parent / "café #1 %23.mp4"
    dataset = workspace / "data #1 %23"
    (dataset / "nested").mkdir(parents=True)
    (dataset / "nested" / "row.csv").write_bytes(b"row")
    (workspace.parent / "notes.txt").write_bytes(b"skip in video picker")
    with video.open("wb") as handle:
        handle.truncate(128 * 1024 * 1024)
    video = video.resolve()
    dataset = dataset.resolve()

    original_open, original_scandir = Path.open, os.scandir

    def guarded_open(path: Path, *args: Any, **kwargs: Any) -> Any:
        assert path != video and not path.is_relative_to(dataset), (
            f"Unexpected content read: {path}"
        )
        return original_open(path, *args, **kwargs)

    def guarded_scandir(path: Any = ".") -> Any:
        if not isinstance(path, int):
            assert not Path(path).is_relative_to(dataset), f"Unexpected directory scan: {path}"
        return original_scandir(path)

    monkeypatch.setattr(Path, "open", guarded_open)
    monkeypatch.setattr(os, "scandir", guarded_scandir)
    app = server_app.create_app(workspace)
    uploads = workspace / ".plynx" / "uploads"

    async def run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            expected_video, expected_dataset = video, dataset
            if method == "paste":
                file_value, folder_value = video.as_uri(), dataset.name
            elif method == "browse":
                files = await client.get(
                    "/api/v1/filesystem", params={"kind": "file", "path": "..", "media": "video/*"}
                )
                assert files.status_code == 200, files.text
                listing = files.json()
                assert {"name": video.name, "directory": False} in listing["entries"]
                assert {"name": "notes.txt", "directory": False} not in listing["entries"]
                file_value = (Path(listing["value"]) / video.name).as_posix()
                # The picker returns the selectable directory as one value.
                monkeypatch.setattr(os, "scandir", original_scandir)
                folders = await client.get(
                    "/api/v1/filesystem", params={"kind": "directory", "path": dataset.name}
                )
                monkeypatch.setattr(os, "scandir", guarded_scandir)
                assert folders.status_code == 200, folders.text
                assert folders.json()["entries"] == [{"name": "nested", "directory": True}]
                folder_value = folders.json()["value"]
            else:
                file = await client.post("/api/v1/uploads", files={"file": (video.name, b"video")})
                assert file.status_code == 201, file.text
                file_value = file.json()["path"]
                expected_video = (workspace / file_value).resolve()
                names = ["café # %/left/data.csv", "café # %/right/data.csv"]
                folder = await _upload_folder(client, names, [b"left", b"right"])
                assert folder.status_code == 201, folder.text
                folder_value = folder.json()["uri"]
                expected_dataset = path_from_file_uri(folder_value)
                assert (expected_dataset / "left" / "data.csv").read_bytes() == b"left"
                assert (expected_dataset / "right" / "data.csv").read_bytes() == b"right"
                second = await _upload_folder(client, names[:1], [b"new"])
                assert second.status_code == 201
                assert second.json()["uri"] != folder_value
                assert (expected_dataset / "left" / "data.csv").read_bytes() == b"left"

            uploaded_before_run = sorted(uploads.rglob("*")) if uploads.exists() else []
            response = await client.post(
                "/api/v1/runs",
                json={
                    "workflow_path": "workflows/uris.yaml",
                    "input_review_mode": "review",
                    "reviewed_stage": "pick",
                    "occurrence_id": method,
                    "inputs": {"sources.video": file_value, "sources.dataset": folder_value},
                },
            )
            assert response.status_code == 201, response.text
            run_id = response.json()["run_id"]
            async with asyncio.timeout(15):
                while True:
                    response = await client.get(f"/api/v1/runs/{run_id}")
                    status = response.json()["status"]
                    if status in ("SUCCESS", "FAILED", "CANCELED"):
                        assert status == "SUCCESS", response.text
                        break
                    await asyncio.sleep(0.02)
            _assert_result(workspace, run_id, expected_video.as_uri(), expected_dataset.as_uri())
            if method == "upload":
                assert sorted(uploads.rglob("*")) == uploaded_before_run
            else:
                assert not uploads.exists()

    asyncio.run(run())


def test_yaml_and_cli_resolve_from_workspace(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    video = workspace / "café #1 %23.mp4"
    video.write_bytes(b"clip")
    dataset = workspace / "dataset"
    dataset.mkdir()
    workflow_path = workspace / "workflows" / "uris.yaml"
    workflow_path.write_text(
        WORKFLOW.replace(
            "    stage: pick\n  downstream:",
            f"    stage: pick\n    inputs:\n      video: {json.dumps(video.name, ensure_ascii=False)}\n"
            "      dataset: dataset\n  downstream:",
        ),
        encoding="utf-8",
    )
    monkeypatch.chdir(workflow_path.parent)
    store = RunStore(workspace)
    cli = CliRunner()
    result = cli.invoke(main, ["run", "uris.yaml", "--non-interactive"])
    assert result.exit_code == 0, result.output
    _assert_result(workspace, store.list_runs()[0].id, video.resolve().as_uri(), dataset.as_uri())
    video.write_bytes(b"changed at the same URI")
    result = cli.invoke(
        main,
        [
            "run",
            "uris.yaml",
            "--non-interactive",
            "--input",
            f"sources.video={video.resolve().as_uri()}",
            "--set",
            f"sources.dataset={dataset}",
        ],
    )
    assert result.exit_code == 0, result.output
    last = store.list_runs()[0]
    _assert_result(workspace, last.id, video.resolve().as_uri(), dataset.as_uri())
    state = store.get_run_state(last.id)
    assert state is not None and state.nodes["sources"].cache_hit


def test_stage_uri_errors_and_execution_recheck(workspace: Path) -> None:
    video = workspace / "clip.mp4"
    video.write_bytes(b"clip")
    dataset = workspace / "dataset"
    dataset.mkdir()

    async def check() -> None:
        app = server_app.create_app(workspace)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            cases = (
                ("missing.mp4", "dataset", "sources.video", "does not exist"),
                ("dataset", "dataset", "sources.video", "Expected a file, found a directory"),
                ("clip.mp4", "clip.mp4", "sources.dataset", "Expected a directory, found a file"),
                (
                    "https://example.test/video",
                    "dataset",
                    "sources.video",
                    "Use a local path or file:// URI",
                ),
            )
            for file, folder, field, message in cases:
                response = await client.post(
                    "/api/v1/runs",
                    json={
                        "workflow_path": "workflows/uris.yaml",
                        "input_review_mode": "review",
                        "reviewed_stage": "pick",
                        "occurrence_id": "validation",
                        "inputs": {"sources.video": file, "sources.dataset": folder},
                    },
                )
                assert response.status_code == 422
                assert message in response.json()["error"]["fields"][field]

    asyncio.run(check())

    # Move the external file after stage validation, before materialization and cache lookup.
    from plynx.cas import BlobStore, materialize_inputs
    from plynx.workflow.models import NodeSpec
    from plynx.workflow.stage_inputs import field_error

    registry = PackRegistry(workspace)
    op = registry.get("uri_test/sources:echo")
    assert op is not None
    assert field_error(op.inputs[0], video.as_uri(), workspace) is None
    video.rename(video.with_suffix(".moved"))
    with pytest.raises(ValueError, match=r"Input 'sources\.video': Path does not exist"):
        materialize_inputs(
            node_id="sources",
            spec=NodeSpec(op=op.id),
            dst_node_dir=workspace / "node",
            completed_outputs={},
            blob_store=BlobStore(workspace / "blobs"),
            workspace_root=workspace,
            registry=registry,
            run_inputs={"sources.video": video.as_uri(), "sources.dataset": dataset.as_uri()},
        )


def test_failed_folder_upload_leaves_no_partial_data(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server_app, "MAX_UPLOAD_SIZE_BYTES", 5)
    monkeypatch.setattr(server_app, "MAX_DIRECTORY_UPLOAD_SIZE_BYTES", 8)
    app = server_app.create_app(workspace)
    uploads = workspace / ".plynx" / "uploads"
    names = ["data/left/a", "data/right/a"]

    async def check() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            for paths, contents, status in (
                (names, [b"ok", b"123456"], 413),
                (names, [b"12345", b"12345"], 413),
                (["data/ok", "data/../../outside"], [b"a", b"b"], 400),
                (["data/a", "data/a"], [b"a", b"b"], 400),
                (["data/a", "data/a/b"], [b"a", b"b"], 400),
                (["data/a", "data/sub\\outside"], [b"a", b"b"], 400),
            ):
                response = await _upload_folder(client, paths, contents)
                assert response.status_code == status, response.text
                assert "uri" not in response.json()
                assert not list(uploads.glob("*"))
                assert not list(uploads.parent.glob(".upload-*"))

            empty = await client.post("/api/v1/uploads/directory", files={"paths": (None, "[]")})
            assert empty.status_code == 400
            assert empty.json()["error"]["code"] == "empty_upload"

            async def write_then_cancel(file: Any, handle: Any, limit: int) -> None:
                await write_upload(file, handle, limit)
                monkeypatch.setattr(Request, "is_disconnected", disconnected)

            async def disconnected(_request: Request) -> bool:
                return True

            write_upload = upload_routes._write_upload
            monkeypatch.setattr(upload_routes, "_write_upload", write_then_cancel)
            canceled = await _upload_folder(client, names, [b"a", b"b"])
            assert canceled.status_code == 499, canceled.text
            assert "uri" not in canceled.json()
            assert not list(uploads.glob("*"))
            assert not list(uploads.parent.glob(".upload-*"))
            assert not (workspace / "outside").exists()

    asyncio.run(check())


def test_executor_reports_inaccessible_uri(workspace: Path) -> None:
    video = workspace / "clip.mp4"
    video.touch()
    dataset = workspace / "unmounted-dataset"
    node_dir = workspace / ".plynx" / "runs" / "run" / "nodes" / "sources"
    result = asyncio.run(
        runner.LocalExecutor(workspace).run(
            ExecutionRequest(
                run_id="run",
                node_id="sources",
                op="uri_test/sources:echo",
                attempt=1,
                node_dir=node_dir,
                inputs=InputsManifest(
                    inputs={
                        "video": ScalarValue(value=video.as_uri()),
                        "dataset": ScalarValue(value=dataset.as_uri()),
                    }
                ),
            )
        )
    )
    assert result.status == NodeStatus.FAILED
    stderr = node_dir.parents[1] / "logs" / "sources.stderr.log"
    assert "Input port 'dataset' is inaccessible to the executor" in stderr.read_text(
        encoding="utf-8"
    )


@pytest.mark.parametrize(
    ("op", "port"),
    [("standard_io/demo:Echo", "text"), ("uri_test/sources:echo", "dataset")],
)
def test_scalar_strings_and_directory_uris_are_ineligible_as_review_sources(
    workspace: Path, op: str, port: str
) -> None:
    with pytest.raises(ValueError, match="expected a bound artifact or FileUri input"):
        freeze_review(
            workspace,
            op,
            {"sources": [port]},
            InputsManifest(inputs={port: ScalarValue(value=workspace.as_uri())}),
            SourceHashCache(),
        )


def test_server_recovers_unchanged_uri_op_from_old_registry_cache(workspace: Path) -> None:
    registry = PackRegistry(workspace)
    cache = json.loads(registry.cache_path.read_text(encoding="utf-8"))
    cache["schema"] = 9
    op = next(
        item
        for entry in cache["files"].values()
        for item in entry["ops"]
        if item["id"] == "uri_test/sources:echo"
    )
    op.update(
        valid=False,
        error="Unknown or unsupported port annotation: 'FileUri'",
        inputs=[],
        outputs=[],
    )
    registry.cache_path.write_text(json.dumps(cache), encoding="utf-8")
    unchanged_source = workspace / op["source"]
    before = unchanged_source.stat().st_mtime_ns

    # Normal startup rebuilds the old cache even if the package version and source mtime match.
    app = server_app.create_app(workspace)
    recovered = app.state.registry.get(op["id"])
    assert recovered.valid
    assert [port.uri_kind for port in recovered.inputs] == ["file", "directory"]
    assert unchanged_source.stat().st_mtime_ns == before

    async def check() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            fields = await client.get("/api/v1/workflows/workflows/uris.yaml/stage-fields")
            assert fields.status_code == 200, fields.text
            assert [field["uri_kind"] for field in fields.json()[0]["inputs"]] == [
                "file",
                "directory",
            ]

    asyncio.run(check())


@pytest.mark.parametrize("surface", ["cli", "api"])
def test_value_supplied_at_launch_replaces_an_empty_preset(
    workspace: Path, surface: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(workspace)
    video = workspace / "clip.mp4"
    video.write_bytes(b"clip")
    dataset = workspace / "dataset"
    dataset.mkdir()
    (workspace / "workflows" / "preset.yaml").write_text(
        """
version: 1
nodes:
  sources:
    op: uri_test/sources:echo
    inputs: {video: clip.mp4, dataset: ""}
""",
        encoding="utf-8",
    )
    if surface == "cli":
        args = ["run", "--non-interactive", "workflows/preset.yaml"]
        rejected = CliRunner().invoke(main, args)
        assert rejected.exit_code != 0 and "empty input 'dataset'" in rejected.output
        accepted = CliRunner().invoke(main, [*args, "--input", f"sources.dataset={dataset}"])
        assert accepted.exit_code == 0, accepted.output
        return

    async def launch() -> None:
        app = server_app.create_app(workspace)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost"
            ) as client,
        ):
            body = {"workflow_path": "workflows/preset.yaml"}
            rejected = await client.post("/api/v1/runs", json=body)
            assert rejected.status_code == 422
            assert "empty input 'dataset'" in rejected.json()["error"]["message"]
            inputs = {"sources.dataset": str(dataset)}
            accepted = await client.post("/api/v1/runs", json={**body, "inputs": inputs})
            assert accepted.status_code == 201, accepted.text
            await asyncio.wait_for(asyncio.gather(*app.state.background_tasks), timeout=60)

    asyncio.run(launch())
