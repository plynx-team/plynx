"""Tests for video clip review operations, scoped renewable grants, and CAS retention."""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import httpx
import pytest
from click.testing import CliRunner
from media_studio.types import (
    VideoClipProposals,
    clip_selector,
    validate_clip_range,
    validate_video_clip_proposals,
)
from media_studio.video import ExtractVideoFrames, PrepareVideoReview, ReviewVideoClip
from PIL import Image
from plynx.cas.blob_store import BlobStore
from plynx.cas.budget import enforce_cache_budget
from plynx.cas.clean import clean
from plynx.cli import main as cli_main
from plynx.engine.reset import apply_reset, plan_reset
from plynx.registry.pack_registry import PackRegistry
from plynx.server import create_app
from plynx.store import RunStore
from plynx_sdk import checkpoint_context
from plynx_sdk.checkpoint import CheckpointInterrupt
from plynx_sdk.protocol import ResultDirectoryValue, ResultFileValue, ResultManifest

ROOT = Path(__file__).resolve().parent.parent
SAMPLE_WEBM = ROOT / "examples" / "samples" / "color_segments_offset.webm"
WORKFLOW_YAML = ROOT / "examples" / "workflows" / "video_clip_review.yaml"
HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _write_portable_review_workspace(ws: Path) -> Path:
    """Create a self-contained portable workspace exercising review grants and CAS retention."""
    sdk_src = ROOT / "packages" / "plynx-sdk"
    shutil.copytree(
        sdk_src,
        ws.parents[2] / "packages" / "plynx-sdk",
        ignore=shutil.ignore_patterns("__pycache__", "dist", ".venv"),
    )
    pack_dir = ws / "custom_packs" / "clips"
    src_dir = pack_dir / "src" / "clips"
    assets_dir = src_dir / "assets"
    assets_dir.mkdir(parents=True)

    (pack_dir / "pyproject.toml").write_text(
        """[project]
name = "clips"
version = "0.1.0"
description = "Portable fixture pack for renewable review artifact grants and retention tests."
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[build-system]
requires = ["uv_build>=0.9.0,<0.10"]
build-backend = "uv_build"

[tool.uv.sources]
plynx-sdk = { path = "../../../../../packages/plynx-sdk", editable = true }

[tool.uv.build-backend]
module-name = "clips"
""",
        encoding="utf-8",
    )
    shutil.copyfile(
        ROOT / "tests" / "fixtures" / "typed_ports" / "custom_packs" / "clips" / "uv.lock",
        pack_dir / "uv.lock",
    )
    (src_dir / "__init__.py").write_text("", encoding="utf-8")
    for asset_name in (
        "clip_mini.html",
        "clip_full.html",
        "clip_selector.css",
        "clip_selector.js",
    ):
        shutil.copyfile(
            ROOT
            / "examples"
            / "custom_packs"
            / "media_studio"
            / "src"
            / "media_studio"
            / "assets"
            / asset_name,
            assets_dir / asset_name,
        )

    (src_dir / "types.py").write_text(
        (
            ROOT
            / "examples"
            / "custom_packs"
            / "media_studio"
            / "src"
            / "media_studio"
            / "types.py"
        ).read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    (src_dir / "ops.py").write_text(
        """from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Annotated, TypedDict

from plynx_sdk import Directory, ImageFile, Media, Op

from clips.types import ClipRange, VideoClipProposals, clip_selector

VideoWebm = Annotated[Path, Media("video/webm")]


class PublishPortableMedia(Op):
    \"\"\"Publish a source video, preview proxy, poster PNG, and frame directory.\"\"\"

    TITLE = "Publish Portable Media"
    CATEGORY = "Video"
    CACHEABLE = True

    class Outputs(TypedDict):
        video: Path
        preview: VideoWebm
        poster: ImageFile
        thumbs: Directory
        proposals: VideoClipProposals

    def run(self, video: Path, duration_ms: int = 3000) -> Outputs:
        with video.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        staged = Path("source") / video.name
        staged.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(video, staged)
        preview = Path("preview.webm")
        shutil.copy2(video, preview)
        poster = Path("poster.png")
        poster.write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d4948445200000001000000010802000000907753de"
                "0000000c4944415408d763f8cfc000000301010018dd8db00000000049454e44ae426082"
            )
        )
        thumbs = Path("thumbs")
        (thumbs / "nested").mkdir(parents=True, exist_ok=True)
        (thumbs / "thumb_0001.png").write_bytes(poster.read_bytes())
        (thumbs / "nested" / "note.txt").write_bytes(b"frame-note-eof-marker")
        default_clip: ClipRange = {"start_ms": 300, "end_ms": duration_ms - 300}
        return {
            "video": staged,
            "preview": preview,
            "poster": poster,
            "thumbs": thumbs,
            "proposals": {
                "source_sha256": digest,
                "duration_ms": duration_ms,
                "source_offset_ms": 7500,
                "default_clip": default_clip,
                "proposals": [
                    {"label": "Trimmed range", "clip": default_clip},
                    {"label": "Full video", "clip": {"start_ms": 0, "end_ms": duration_ms}},
                ],
            },
        }


class ReviewPortableClip(Op):
    \"\"\"Review a clip range against declared preview, poster, and thumbs artifacts.\"\"\"

    TITLE = "Review Portable Clip"
    CATEGORY = "Video"
    CACHEABLE = True

    class Outputs(TypedDict):
        clip: Annotated[ClipRange, clip_selector]

    def run(
        self,
        video: Path,
        preview: VideoWebm,
        poster: ImageFile,
        thumbs: Directory,
        proposals: VideoClipProposals,
    ) -> Outputs:
        del preview, poster, thumbs
        with video.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        if digest != proposals["source_sha256"]:
            raise ValueError("Proposals do not match source video digest")
        selected: ClipRange = self.checkpoint_typed(
            "Choose clip range",
            Annotated[ClipRange, clip_selector],
            context={
                "duration_ms": proposals["duration_ms"],
                "source_sha256": proposals["source_sha256"],
                "source_filename": video.name,
                "source_offset_ms": proposals["source_offset_ms"],
                "proposals": proposals["proposals"],
            },
            sources=["preview", "poster", "thumbs"],
            suggestion=proposals["default_clip"],
        )
        return {"clip": selected}
""",
        encoding="utf-8",
    )

    shutil.copyfile(SAMPLE_WEBM, ws / "clip_a.webm")
    (ws / "clip_b.webm").write_bytes(SAMPLE_WEBM.read_bytes() + b"\x00" * 64)
    (ws / "plynx.yaml").write_text("packs:\n  - custom_packs\n", encoding="utf-8")
    (ws / "workflow.yaml").write_text(
        """version: 1
name: portable_video_review
stages:
  main:
    inputs:
      - ref: $prepare.video
        label: Source Video
    outputs:
      - ref: $review.clip
        label: Selected Clip
nodes:
  prepare:
    op: clips/ops:PublishPortableMedia
    stage: main
    inputs:
      video: clip_a.webm
      duration_ms: 3000
  review:
    op: clips/ops:ReviewPortableClip
    stage: main
    inputs:
      video: $prepare.video
      preview: $prepare.preview
      poster: $prepare.poster
      thumbs: $prepare.thumbs
      proposals: $prepare.proposals
""",
        encoding="utf-8",
    )
    return ws


def test_clip_validators_and_review_source_binding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Validate integer millisecond bounds and bind ReviewVideoClip to the source digest."""
    validate_clip_range({"start_ms": 0, "end_ms": 3000}, {"duration_ms": 3000})
    validate_clip_range({"start_ms": 1200, "end_ms": 2400}, {"duration_ms": 3000})

    with pytest.raises(ValueError, match=r"value\.start_ms"):
        validate_clip_range({"start_ms": -1, "end_ms": 100}, {"duration_ms": 3000})
    with pytest.raises(ValueError, match=r"value\.end_ms: must follow start_ms"):
        validate_clip_range({"start_ms": 1500, "end_ms": 1500}, {"duration_ms": 3000})
    with pytest.raises(ValueError, match=r"value\.end_ms: exceeds duration"):
        validate_clip_range({"start_ms": 0, "end_ms": 3001}, {"duration_ms": 3000})

    monkeypatch.chdir(tmp_path)
    video_a = tmp_path / "a.webm"
    video_b = tmp_path / "b.webm"
    shutil.copyfile(SAMPLE_WEBM, video_a)
    video_b.write_bytes(SAMPLE_WEBM.read_bytes() + b"different")
    sha_a = _sha256(video_a)

    proposals: VideoClipProposals = {
        "source_sha256": sha_a,
        "duration_ms": 3000,
        "source_offset_ms": 7500,
        "default_clip": {"start_ms": 300, "end_ms": 2700},
        "proposals": [
            {"label": "Trimmed range", "clip": {"start_ms": 300, "end_ms": 2700}},
            {"label": "Full video", "clip": {"start_ms": 0, "end_ms": 3000}},
        ],
    }
    validate_video_clip_proposals(dict(proposals), {})

    review_op = ReviewVideoClip()
    # Mismatched source video must fail before opening any checkpoint
    with pytest.raises(ValueError, match="recorded source video digest"):
        review_op.run(video=video_b, preview=video_a, proposals=proposals)

    # Matching source video opens typed checkpoint with suggestion and declared sources
    with pytest.raises(CheckpointInterrupt) as exc_info, checkpoint_context({}):
        review_op.run(video=video_a, preview=video_a, poster=video_a, proposals=proposals)
    typed_req = exc_info.value.manifest.typed
    assert typed_req is not None
    assert typed_req["widget_id"] == "media_studio:clip_selector"
    assert typed_req["sources"] == ["preview", "poster"]
    assert typed_req["suggestion"] == {"start_ms": 300, "end_ms": 2700}
    assert typed_req["context"]["duration_ms"] == 3000
    assert typed_req["context"]["source_offset_ms"] == 7500

    # Replaying with accepted answer returns the typed ClipRange
    with checkpoint_context({"cp_0": {"$typed": {"start_ms": 1000, "end_ms": 2000}}}):
        out = review_op.run(video=video_a, preview=video_a, proposals=proposals)
    assert out == {"clip": {"start_ms": 1000, "end_ms": 2000}}
    assert clip_selector.views["mini"]["editable"] is False
    assert clip_selector.views["full"]["editable"] is True


def test_video_ops_fail_cleanly_when_ffmpeg_missing_and_keep_partial_encode_in_scratch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing tools raise RuntimeError; interrupted encodes stay in workdir/.scratch/."""
    workdir = tmp_path / "workdir"
    workdir.mkdir()
    monkeypatch.chdir(workdir)
    video_file = tmp_path / "sample.webm"
    shutil.copyfile(SAMPLE_WEBM, video_file)

    monkeypatch.setattr("media_studio.video.shutil.which", lambda _name: None)
    with pytest.raises(RuntimeError, match="ffprobe"):
        PrepareVideoReview().run(video=video_file)
    with pytest.raises(RuntimeError, match="ffprobe"):
        ExtractVideoFrames().run(video=video_file, clip={"start_ms": 0, "end_ms": 1000})

    # Simulate an interrupted encode that wrote partial bytes into .scratch/preview.part.webm
    monkeypatch.setattr("media_studio.video.shutil.which", lambda name: f"/usr/bin/{name}")

    def fake_run_media_command(executable: str, *args: str) -> subprocess.CompletedProcess[str]:
        if executable.endswith("ffprobe"):
            return subprocess.CompletedProcess(
                [executable, *args],
                0,
                '{"streams":[{"index":0,"time_base":"1/1000"}]}',
                "",
            )
        if "-encoders" in args:
            return subprocess.CompletedProcess([executable, *args], 0, " libvpx-vp9 ", "")
        out_target = Path(args[-1])
        out_target.write_bytes(b"PARTIAL_WEBM_BYTES")
        raise RuntimeError("Simulated encoder failure mid-stream")

    monkeypatch.setattr("media_studio.video._run_media_command", fake_run_media_command)
    with pytest.raises(RuntimeError, match="Simulated encoder failure"):
        PrepareVideoReview().run(video=video_file)

    assert (workdir / ".scratch" / "preview.part.webm").read_bytes() == b"PARTIAL_WEBM_BYTES"
    assert not (workdir / "preview.webm").exists()
    assert not (workdir / "poster.png").exists()


def test_scoped_renewable_grants_byte_ranges_expiry_and_retention(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify scoped read-only grants, EOF byte ranges, expiry/renewal, clean, and budget eviction."""
    ws = _write_portable_review_workspace(tmp_path / "tests" / "fixtures" / "portable_review")
    monkeypatch.chdir(ws)

    runner = CliRunner()
    run_res = runner.invoke(cli_main, ["run", "--non-interactive", "workflow.yaml"])
    assert run_res.exit_code == 2, run_res.output

    store = RunStore(ws)
    blob_store = BlobStore.from_workspace(ws)
    (run_summary,) = store.list_runs()
    run_id = run_summary.id

    cp_1 = store.get_checkpoint(run_id, "review", "cp_0")
    assert cp_1 is not None and cp_1.typed is not None and cp_1.occurrence_id is not None
    occ_1 = cp_1.occurrence_id

    # Durable SQLite state stores pure CAS refs only — never ephemeral grant URLs or tokens
    with store._connect() as conn:
        cp_row = conn.execute(
            "SELECT typed_json FROM checkpoints WHERE run_id=? AND occurrence_id=?",
            (run_id, occ_1),
        ).fetchone()
        dec_row = conn.execute(
            "SELECT request_json FROM decisions WHERE run_id=? AND occurrence_id=?",
            (run_id, occ_1),
        ).fetchone()
    assert "artifact-grants" not in str(cp_row["typed_json"])
    assert "artifact-grants" not in str(dec_row["request_json"])

    # Put an unreferenced decoy blob into CAS to confirm clean & budget evict decoys
    decoy_file = ws / "decoy.bin"
    decoy_file.write_bytes(b"D" * 4096)
    decoy_sha, _ = blob_store.put_file(decoy_file, allow_hardlink=False)
    assert blob_store.blob_path(decoy_sha).is_file()

    # 1. Cleanup and cache-budget eviction while occurrence 1 is WAITING_FOR_USER
    with store._connect() as conn:
        conn.execute("UPDATE cache_index SET last_accessed_at = 0")
    clean_waiting = clean(ws, days=0)
    assert clean_waiting.runs_deleted == 0
    assert not blob_store.blob_path(decoy_sha).exists()

    decoy_file.write_bytes(b"E" * 4096)
    decoy_sha_2, _ = blob_store.put_file(decoy_file, allow_hardlink=False)
    budget_waiting = enforce_cache_budget(ws, max_size=0)
    assert budget_waiting.blobs_evicted >= 1
    assert not blob_store.blob_path(decoy_sha_2).exists()

    expected_preview_bytes = (ws / "clip_a.webm").read_bytes()
    app = create_app(ws)
    app.state.server.artifact_grant_ttl_seconds = 60.0

    async def verify_grants_and_ranges(target_occ: str, expected_bytes: bytes) -> str:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # Undeclared port ('video' is an input of ReviewPortableClip, NOT in sources=[...]) -> 403
            denied = await client.post(
                f"/api/v1/runs/{run_id}/reviews/{target_occ}/grants",
                json={"ports": ["video"]},
            )
            assert denied.status_code == 403
            assert denied.json()["error"]["code"] == "artifact_not_declared"

            # Mint grants for declared sources
            minted = await client.post(f"/api/v1/runs/{run_id}/reviews/{target_occ}/grants")
            assert minted.status_code == 200
            payload = minted.json()
            assert set(payload["grants"]) == {"preview", "poster", "thumbs"}

            preview_url = payload["grants"]["preview"]["url"]
            assert payload["grants"]["preview"]["media"] == "video/webm"

            # Read-only enforcement: write methods are rejected
            for bad_method in ("POST", "PUT", "DELETE"):
                write_attempt = await client.request(bad_method, preview_url)
                assert write_attempt.status_code == 405

            # HEAD reports exact size, byte-range capability, and CORS for sandboxed opaque frames
            head_res = await client.head(preview_url, headers={"Origin": "null"})
            assert head_res.status_code == 200
            assert head_res.headers["accept-ranges"] == "bytes"
            assert int(head_res.headers["content-length"]) == len(expected_bytes)
            assert head_res.headers["access-control-allow-origin"] == "*"
            assert "no-store" in head_res.headers["cache-control"]

            # Byte-range read at start
            head_slice = await client.get(
                preview_url,
                headers={"Range": "bytes=0-63", "Origin": "null"},
            )
            assert head_slice.status_code == 206
            assert head_slice.content == expected_bytes[:64]
            assert head_slice.headers["content-range"] == f"bytes 0-63/{len(expected_bytes)}"

            # Byte-range seek near EOF (explicit tail range and suffix range)
            eof_start = len(expected_bytes) - 96
            eof_end = len(expected_bytes) - 1
            eof_slice = await client.get(
                preview_url,
                headers={"Range": f"bytes={eof_start}-{eof_end}", "Origin": "null"},
            )
            assert eof_slice.status_code == 206
            assert eof_slice.content == expected_bytes[eof_start:]
            assert (
                eof_slice.headers["content-range"]
                == f"bytes {eof_start}-{eof_end}/{len(expected_bytes)}"
            )

            suffix_slice = await client.get(preview_url, headers={"Range": "bytes=-48"})
            assert suffix_slice.status_code == 206
            assert suffix_slice.content == expected_bytes[-48:]

            # Directory entry grant supports byte-range read and blocks undeclared entries
            thumbs_grant = payload["grants"]["thumbs"]
            note_entry = next(e for e in thumbs_grant["entries"] if e["path"] == "nested/note.txt")
            note_res = await client.get(note_entry["url"], headers={"Range": "bytes=11-20"})
            assert note_res.status_code == 206
            assert note_res.content == b"eof-marker"

            missing_entry = await client.get(f"{thumbs_grant['entry_url_prefix']}/../secret.txt")
            assert missing_entry.status_code in (400, 404)
            undeclared_entry = await client.get(f"{thumbs_grant['entry_url_prefix']}/other.txt")
            assert undeclared_entry.status_code == 404

            return str(preview_url)

    first_url = asyncio.run(verify_grants_and_ranges(occ_1, expected_preview_bytes))

    # 2. Force expiry and verify 403 grant_expired, then renew access and seek near EOF again
    app.state.server.artifact_grant_ttl_seconds = 0.01

    async def verify_expiry_and_renewal() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            short_mint = await client.post(f"/api/v1/runs/{run_id}/reviews/{occ_1}/grants")
            short_url = short_mint.json()["grants"]["preview"]["url"]
            await asyncio.sleep(0.05)
            expired_res = await client.get(short_url, headers={"Range": "bytes=0-31"})
            assert expired_res.status_code == 403
            assert expired_res.json()["error"]["code"] == "grant_expired"

            # Tampered token returns 403 invalid_grant
            tampered_res = await client.get(f"{first_url}x")
            assert tampered_res.status_code == 403
            assert tampered_res.json()["error"]["code"] == "invalid_grant"

    asyncio.run(verify_expiry_and_renewal())
    app.state.server.artifact_grant_ttl_seconds = 60.0
    renewed_url = asyncio.run(verify_grants_and_ranges(occ_1, expected_preview_bytes))
    assert renewed_url != first_url

    # 3. Reset upstream + review to clip_b.webm so occ_1 becomes an archived superseded decision
    #    whose clip_a.webm blobs are ONLY referenced by archived attempts/<reset_id>/.
    registry = PackRegistry(ws)
    plan = plan_reset(store, registry, run_id, ["prepare"])
    apply_reset(store, registry, run_id, ["prepare"], plan.plan_id)

    open_gate_res = runner.invoke(cli_main, ["resume", run_id, "--non-interactive"])
    assert open_gate_res.exit_code == 2, open_gate_res.output
    resume_res = runner.invoke(
        cli_main,
        ["resume", run_id, "--non-interactive", "--input", "prepare.video=clip_b.webm"],
    )
    assert resume_res.exit_code == 2, resume_res.output

    # Answer the second occurrence so the run completes (SUCCESS), then age cache_index and run
    # both clean() and enforce_cache_budget(max_size=0) while the run and its archived decision remain.
    cp_2 = store.get_checkpoint(run_id, "review", "cp_0")
    assert cp_2 is not None and cp_2.occurrence_id is not None and cp_2.occurrence_id != occ_1
    occ_2 = cp_2.occurrence_id
    (ws / "answers.json").write_text(
        json.dumps({"review.cp_0": {"$typed": {"start_ms": 500, "end_ms": 2500}}}),
        encoding="utf-8",
    )
    finish_res = runner.invoke(
        cli_main,
        ["resume", run_id, "--non-interactive", "--answers", "answers.json"],
    )
    assert finish_res.exit_code == 0, finish_res.output

    state_after = store.get_run_state(run_id)
    assert state_after is not None
    superseded = next(d for d in state_after.decisions if d.occurrence_id == occ_1)
    assert superseded.outcome == "superseded"

    with store._connect() as conn:
        conn.execute("UPDATE cache_index SET last_accessed_at = 0")
    clean(ws, days=14)
    enforce_cache_budget(ws, max_size=0)

    # Both the retained archived decision (clip_a.webm) AND the active decision (clip_b.webm)
    # survive cleanup and budget eviction and resolve fresh byte-range grants!
    asyncio.run(verify_grants_and_ranges(occ_1, (ws / "clip_a.webm").read_bytes()))
    asyncio.run(verify_grants_and_ranges(occ_2, (ws / "clip_b.webm").read_bytes()))


@pytest.mark.skipif(not HAS_FFMPEG, reason="FFmpeg and ffprobe are required for transcode tests")
def test_video_ops_two_input_shapes_nonzero_offset_and_replay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise PrepareVideoReview & ExtractVideoFrames on >=2 shapes and full workflow replay."""
    # Shape 1: Zero-offset 20fps 200x120 MP4 (1.5s = 1500 ms)
    shape1_dir = tmp_path / "shape1"
    shape1_dir.mkdir()
    zero_offset_mp4 = shape1_dir / "zero_offset.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=#f59e0b:s=200x120:r=20:d=1.5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(zero_offset_mp4),
        ],
        check=True,
    )
    monkeypatch.chdir(shape1_dir)
    prep_1 = PrepareVideoReview().run(
        video=zero_offset_mp4, proxy_max_edge=160, trim_margin_pct=0.0
    )
    assert prep_1["proposals"]["duration_ms"] == 1500
    assert prep_1["proposals"]["source_offset_ms"] == 0
    assert prep_1["proposals"]["default_clip"] == {"start_ms": 0, "end_ms": 1500}
    assert prep_1["preview"].is_file() and prep_1["poster"].is_file()

    ext_1 = ExtractVideoFrames().run(
        video=prep_1["video"],
        clip={"start_ms": 250, "end_ms": 1000},
        sample_hz=4.0,
        long_edge=160,
    )
    manifest_1 = json.loads(ext_1["manifest"].read_text(encoding="utf-8"))
    assert manifest_1["source_offset_ms"] == 0
    assert len(manifest_1["frames"]) == 3
    for row in manifest_1["frames"]:
        assert 250.0 <= row["offset_ms"] < 1000.0

    # Shape 2: Nonzero-offset (+7500 ms) 10fps 240x136 3-color WebM (3000 ms) through full workflow
    ws = tmp_path / "workflow_ws"
    ws.mkdir()
    packs_path = (ROOT / "examples" / "custom_packs").as_posix()
    (ws / "plynx.yaml").write_text(f'packs: ["{packs_path}"]\n', encoding="utf-8")
    (ws / "examples" / "samples").mkdir(parents=True)
    shutil.copyfile(SAMPLE_WEBM, ws / "examples" / "samples" / "color_segments_offset.webm")
    shutil.copyfile(WORKFLOW_YAML, ws / "video_clip_review.yaml")
    monkeypatch.chdir(ws)

    runner = CliRunner()
    res = runner.invoke(cli_main, ["run", "--non-interactive", "video_clip_review.yaml"])
    assert res.exit_code == 2, res.output

    store = RunStore(ws)
    (run_item,) = store.list_runs()
    run_id = run_item.id
    review_dir = store.node_dir(run_id, "review")
    assert not any((review_dir / "workdir").iterdir())
    assert not any(path.is_file() for path in (ws / ".plynx/cache/blobs").rglob("*"))

    # Select exact Green segment [1000, 2000) ms (inclusive 1000, exclusive 2000)
    (ws / "answers.json").write_text(
        json.dumps({"review.cp_0": {"$typed": {"start_ms": 1000, "end_ms": 2000}}}),
        encoding="utf-8",
    )
    res_1 = runner.invoke(
        cli_main,
        ["resume", run_id, "--non-interactive", "--answers", "answers.json"],
    )
    assert res_1.exit_code == 0, res_1.output

    extract_dir = store.node_dir(run_id, "extract")
    extract_res_1 = ResultManifest.from_json((extract_dir / "result.json").read_bytes())
    manifest_out_1 = extract_res_1.outputs["manifest"]
    assert isinstance(manifest_out_1, ResultFileValue)
    blob_store = BlobStore.from_workspace(ws)
    manifest_data_1 = json.loads(
        blob_store.blob_path(manifest_out_1.sha256).read_text(encoding="utf-8")
    )
    assert manifest_data_1["source_first_pts"] == 7500
    assert manifest_data_1["source_offset_ms"] == 7500
    assert len(manifest_data_1["frames"]) == 10
    assert manifest_data_1["frames"][0]["offset_ms"] == 1000.0
    assert manifest_data_1["frames"][0]["source_pts"] == 8500
    assert manifest_data_1["frames"][-1]["offset_ms"] == 1900.0
    assert manifest_data_1["frames"][-1]["source_pts"] == 9400

    # Verify extracted JPEG pixel color is Green (#16a34a)
    images_out_1 = extract_res_1.outputs["images"]
    assert isinstance(images_out_1, ResultDirectoryValue)
    first_img_sha = images_out_1.entries[0].sha256
    with Image.open(blob_store.blob_path(first_img_sha)) as img:
        px_1 = img.convert("RGB").getpixel((img.width // 2, img.height // 2))
        assert isinstance(px_1, tuple) and len(px_1) == 3
        r, g, b = px_1
        assert g > 130 and g > r + 60 and g > b + 40, (r, g, b)

    # Reset the review and select the Blue segment [2000, 3000) ms on the same source.
    registry = PackRegistry(ws)
    plan = plan_reset(store, registry, run_id, ["review"])
    assert plan.roots == ["review"] and plan.downstream_nodes == ["extract"]
    apply_reset(store, registry, run_id, ["review"], plan.plan_id)

    (ws / "answers_2.json").write_text(
        json.dumps({"review.cp_0": {"$typed": {"start_ms": 2000, "end_ms": 3000}}}),
        encoding="utf-8",
    )
    pending = runner.invoke(cli_main, ["resume", run_id, "--non-interactive"])
    assert pending.exit_code == 2, pending.output
    res_2 = runner.invoke(
        cli_main,
        [
            "resume",
            run_id,
            "--non-interactive",
            "--input",
            "review.video=examples/samples/color_segments_offset.webm",
        ],
    )
    assert res_2.exit_code == 2, res_2.output
    assert store.get_checkpoint(run_id, "review", "cp_0") is not None
    res_2 = runner.invoke(
        cli_main,
        [
            "resume",
            run_id,
            "--non-interactive",
            "--answers",
            "answers_2.json",
            "--set",
            "extract.sample_hz=5.0",
        ],
    )
    assert res_2.exit_code == 0, res_2.output

    final_state = store.get_run_state(run_id)
    assert final_state is not None
    assert final_state.nodes["review"].status == "SUCCESS"

    extract_res_2 = ResultManifest.from_json((extract_dir / "result.json").read_bytes())
    manifest_out_2 = extract_res_2.outputs["manifest"]
    assert isinstance(manifest_out_2, ResultFileValue)
    manifest_data_2 = json.loads(
        blob_store.blob_path(manifest_out_2.sha256).read_text(encoding="utf-8")
    )
    assert manifest_data_2["sample_hz"] == 5.0
    assert [frame["offset_ms"] for frame in manifest_data_2["frames"]] == [
        2000.0,
        2200.0,
        2400.0,
        2600.0,
        2800.0,
    ]
    assert manifest_data_2["frames"][0]["offset_ms"] == 2000.0
    assert manifest_data_2["frames"][0]["source_pts"] == 9500
    assert manifest_data_2["frames"][-1]["source_pts"] == 10300

    images_out_2 = extract_res_2.outputs["images"]
    assert isinstance(images_out_2, ResultDirectoryValue)
    blue_img_sha = images_out_2.entries[-1].sha256
    with Image.open(blob_store.blob_path(blue_img_sha)) as img:
        px_2 = img.convert("RGB").getpixel((img.width // 2, img.height // 2))
        assert isinstance(px_2, tuple) and len(px_2) == 3
        r, g, b = px_2
        assert b > 170 and b > r + 80 and b > g + 50, (r, g, b)


@pytest.mark.skipif(not HAS_FFMPEG, reason="FFmpeg is required")
@pytest.mark.parametrize("selection", ["paste", "browse", "upload"])
def test_source_video_grants_stream_the_original_file(tmp_path: Path, selection: str) -> None:
    ws = tmp_path / "workspace"
    (ws / "workflows").mkdir(parents=True)
    (ws / "plynx.yaml").write_text(
        f'packs: ["{(ROOT / "examples/custom_packs").as_posix()}"]\n', encoding="utf-8"
    )
    shutil.copyfile(WORKFLOW_YAML, ws / "workflows/review.yaml")
    original = ws / "source #1.webm"
    original.write_bytes(SAMPLE_WEBM.read_bytes())
    selected = ws / "selected.webm"
    linked = False
    if selection == "paste":
        try:
            selected.symlink_to(original)
            linked = True
        except OSError:
            selected = original

    app = create_app(ws)
    store = RunStore(ws)
    server = app.state.server

    async def check() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            source = original
            if selection == "upload":
                up = await client.post(
                    "/api/v1/uploads", files={"file": (original.name, original.read_bytes())}
                )
                assert up.status_code == 201, up.text
                value = up.json()["path"]
                source = ws / value
            elif selection == "browse":
                listing = await client.get(
                    "/api/v1/filesystem", params={"kind": "file", "media": "video/*"}
                )
                assert {"name": original.name, "directory": False} in listing.json()["entries"]
                value = (Path(listing.json()["value"]) / original.name).as_posix()
            else:
                value = selected.absolute().as_uri()

            start = await client.post(
                "/api/v1/runs",
                json={
                    "workflow_path": "workflows/review.yaml",
                    "reviewed_stage": "review",
                    "occurrence_id": selection,
                    "input_review_mode": "review",
                    "inputs": {"review.video": value},
                },
            )
            assert start.status_code == 201, start.text
            run_id = start.json()["run_id"]
            async with asyncio.timeout(20):
                while (checkpoint := store.get_checkpoint(run_id, "review", "cp_0")) is None:
                    state = store.get_run_state(run_id)
                    assert state is not None and state.status != "FAILED", state
                    await asyncio.sleep(0.02)
            assert checkpoint.typed is not None
            assert checkpoint.typed["widget"]["views"]["full"]["confirm_edits"] is True
            assert checkpoint.typed["sources"]["video"]["uri"] == source.resolve().as_uri()
            assert checkpoint.typed["context"]["duration_ms"] == 3000
            assert checkpoint.typed["context"]["source_offset_ms"] == 7500
            assert checkpoint.typed["context"]["preview_offset_ms"] == 0
            assert not any(p.is_file() for p in (ws / ".plynx/cache/blobs").rglob("*"))
            review_dir = store.node_dir(run_id, "review")
            assert not any(p.is_file() for p in (review_dir / "inputs").rglob("*"))
            assert not list((review_dir / "workdir").iterdir())
            uploads = list((ws / ".plynx/uploads").glob("*"))
            assert uploads == ([source] if selection == "upload" else [])

            route = f"/api/v1/runs/{run_id}/reviews/{checkpoint.occurrence_id}/grants"
            assert (await client.post(route, json={"ports": ["undeclared"]})).status_code == 403
            assert (await client.post(route, json={"path": str(original)})).status_code == 422
            server.artifact_grant_ttl_seconds = 0.01
            short_grant = (await client.post(route)).json()["grants"]["video"]
            await asyncio.sleep(0.02)
            assert (await client.get(short_grant["url"])).json()["error"]["code"] == "grant_expired"
            server.artifact_grant_ttl_seconds = 60.0
            if linked:
                selected.unlink()
                other = ws / "other.webm"
                other.write_bytes(b"Retargeted symlink")
                selected.symlink_to(other)
            grant = (await client.post(route)).json()["grants"]["video"]
            assert grant["kind"] == "file"
            assert grant["sha256"] is None
            url = grant["url"]
            data = SAMPLE_WEBM.read_bytes()
            head = await client.head(url)
            assert head.status_code == 200
            assert head.headers["content-type"] == "video/webm"
            assert head.headers["content-length"] == str(len(data))
            assert head.headers["accept-ranges"] == "bytes"
            assert head.content == b""
            assert (await client.get(url)).content == data
            seek = await client.get(url, headers={"Range": "bytes=-48"})
            assert seek.status_code == 206
            assert seek.content == data[-48:]
            assert (
                seek.headers["content-range"]
                == f"bytes {len(data) - 48}-{len(data) - 1}/{len(data)}"
            )
            assert (
                await client.get(url, headers={"Range": f"bytes={len(data)}-"})
            ).status_code == 416

            replacement = ws / "replacement.webm"
            replacement.write_bytes(data)
            replacement.replace(source)
            assert (await client.get(url)).json()["error"]["code"] == "artifact_changed"
            assert (await client.post(route)).status_code == 409
            source.unlink()
            assert (await client.get(url)).json()["error"]["code"] == "artifact_not_found"
            assert (await client.post(route)).status_code == 404
            await client.post(f"/api/v1/runs/{run_id}/cancel")

    asyncio.run(check())
