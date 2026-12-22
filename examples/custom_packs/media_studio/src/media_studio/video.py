"""Video preprocessing, interactive clip review, and timestamped frame extraction."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path
from typing import Annotated, Any, TypedDict

from plynx_sdk import (
    Directory,
    FileUri,
    ImageFile,
    JsonFile,
    Media,
    Op,
    Range,
    SideEffect,
    op,
    path_from_file_uri,
)

from media_studio.types import ClipProposal, ClipRange, VideoClipProposals, clip_selector

VideoWebm = Annotated[Path, Media("video/webm")]

_SHOWINFO_RE = re.compile(r"\[Parsed_showinfo_(\d+) @ [^\]]+\]\s+(.*)")
_TIME_BASE_RE = re.compile(r"config in time_base:\s*(\d+/\d+)")
_FRAME_RE = re.compile(
    r"n:\s*(\d+)\s+pts:\s*(-?\d+)\s+pts_time:\S+(?:\s+duration:\s*(\d+))?.*?\bs:(\d+)x(\d+)"
)


def _require_executable(name: str) -> str:
    found = shutil.which(name)
    if found is None:
        raise RuntimeError(
            f"Required executable {name!r} was not found on PATH. Install FFmpeg to process video."
        )
    return found


def _run_media_command(executable: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    command = [executable, *arguments]
    try:
        completed = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise RuntimeError(f"Could not execute {executable!r}: {exc}") from exc
    if completed.returncode != 0:
        diagnostics = (completed.stderr or completed.stdout).strip().splitlines()[-16:]
        detail = "\n".join(diagnostics)
        raise RuntimeError(
            f"{Path(executable).name} exited with status {completed.returncode}.\n{detail}"
        )
    return completed


def _file_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _probe_video_metadata(ffprobe: str, video: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    if not video.is_file():
        raise FileNotFoundError(f"Video file does not exist: {video}")
    probe = _run_media_command(
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "V:0",
        "-show_entries",
        "stream=index,time_base,start_time,duration:format=format_name,start_time,duration",
        "-of",
        "json",
        str(video),
    )
    payload = json.loads(probe.stdout)
    streams = payload.get("streams", [])
    if not isinstance(streams, list) or not streams:
        raise ValueError(f"No decodable video stream found in {video.name!r}.")
    return streams[0], payload.get("format", {})


def _probe_video_stream(ffprobe: str, video: Path) -> tuple[int, Fraction]:
    stream, _ = _probe_video_metadata(ffprobe, video)
    return int(stream["index"]), Fraction(str(stream["time_base"]))


def _parse_showinfo_logs(
    stderr: str,
    source_time_base: Fraction,
) -> dict[int, list[dict[str, int]]]:
    by_filter: dict[int, list[dict[str, int]]] = {}
    for line in stderr.splitlines():
        match = _SHOWINFO_RE.match(line)
        if match is None:
            continue
        filter_idx = int(match.group(1))
        body = match.group(2)
        tb_match = _TIME_BASE_RE.match(body)
        if tb_match is not None and filter_idx == 0:
            observed_tb = Fraction(tb_match.group(1))
            if observed_tb != source_time_base:
                raise RuntimeError(
                    f"FFmpeg changed source time base from {source_time_base} to {observed_tb}."
                )
        frame_match = _FRAME_RE.search(body)
        if frame_match is None:
            continue
        index_str, pts_str, dur_str, width_str, height_str = frame_match.groups()
        index = int(index_str)
        pts = int(pts_str)
        duration_ticks = int(dur_str) if dur_str is not None else 0
        width = int(width_str)
        height = int(height_str)
        rows = by_filter.setdefault(filter_idx, [])
        if index != len(rows) or (rows and pts <= rows[-1]["pts"]):
            raise RuntimeError(
                "FFmpeg emitted non-monotonic or out-of-order presentation timestamps."
            )
        rows.append(
            {
                "index": index,
                "pts": pts,
                "duration": duration_ticks,
                "width": width,
                "height": height,
            }
        )
    return by_filter


def _compute_timing(
    frames: list[dict[str, int]],
    source_time_base: Fraction,
) -> tuple[int, int, int]:
    """Return ``(first_pts, duration_ms, source_offset_ms)`` from decoded source frames."""
    if not frames:
        raise ValueError("Decoded 0 video frames from source.")
    first_pts = frames[0]["pts"]
    last_pts = frames[-1]["pts"]
    tail_ticks = frames[-1]["duration"]
    if tail_ticks <= 0:
        if len(frames) >= 2:
            tail_ticks = frames[-1]["pts"] - frames[-2]["pts"]
        else:
            tail_ticks = max(1, round(float(Fraction(1, 30) / source_time_base)))
    span_seconds = Fraction((last_pts - first_pts) + tail_ticks) * source_time_base
    duration_ms = max(1, round(float(span_seconds * 1000)))
    source_offset_ms = round(float(Fraction(first_pts) * source_time_base * 1000))
    return first_pts, duration_ms, source_offset_ms


def _build_proposals(
    duration_ms: int,
    trim_margin_pct: float,
) -> tuple[ClipRange, list[ClipProposal]]:
    full_clip: ClipRange = {"start_ms": 0, "end_ms": duration_ms}
    if duration_ms <= 2 or trim_margin_pct <= 0.0:
        default_clip = full_clip
    else:
        margin = round(duration_ms * trim_margin_pct)
        start_ms = max(0, min(margin, duration_ms - 2))
        end_ms = max(start_ms + 1, min(duration_ms, duration_ms - margin))
        default_clip = {"start_ms": start_ms, "end_ms": end_ms}

    proposals: list[ClipProposal] = []
    if default_clip != full_clip:
        proposals.append({"label": "Trimmed range", "clip": default_clip})
    if duration_ms >= 4:
        midpoint = duration_ms // 2
        proposals.append({"label": "First half", "clip": {"start_ms": 0, "end_ms": midpoint}})
        proposals.append(
            {"label": "Second half", "clip": {"start_ms": midpoint, "end_ms": duration_ms}}
        )
    proposals.append({"label": "Full video", "clip": full_clip})
    return default_clip, proposals


def _select_webm_encoder(ffmpeg: str) -> list[str]:
    encoders = _run_media_command(ffmpeg, "-hide_banner", "-encoders").stdout
    if "libvpx-vp9" in encoders:
        return [
            "-c:v",
            "libvpx-vp9",
            "-crf",
            "34",
            "-b:v",
            "0",
            "-deadline",
            "realtime",
            "-cpu-used",
            "6",
            "-row-mt",
            "1",
        ]
    if "libvpx" in encoders:
        return ["-c:v", "libvpx", "-crf", "28", "-b:v", "600k", "-deadline", "realtime"]
    raise RuntimeError("FFmpeg lacks a WebM VP8/VP9 encoder (libvpx-vp9 or libvpx).")


class PrepareVideoReview(Op):
    """Stage a source video, encode a zero-aligned WebM preview proxy, and propose intervals."""

    TITLE = "Prepare Video Review"
    CATEGORY = "Video"
    CACHEABLE = True
    SIDE_EFFECTS = SideEffect.NONE

    class Outputs(TypedDict):
        video: Path
        preview: VideoWebm
        poster: ImageFile
        proposals: VideoClipProposals

    def run(
        self,
        video: Path,
        proxy_max_edge: Annotated[int, Range(160, 1920, step=2)] = 640,
        keyframe_interval: Annotated[int, Range(1, 120, step=1)] = 15,
        trim_margin_pct: Annotated[float, Range(0.0, 0.45, step=0.05)] = 0.1,
    ) -> Outputs:
        """Encode a seek-optimized browser proxy and bind clip proposals to the source digest."""
        ffprobe = _require_executable("ffprobe")
        ffmpeg = _require_executable("ffmpeg")
        stream_index, source_tb = _probe_video_stream(ffprobe, video)
        source_sha256 = _file_sha256(video)
        self.set_run_title(video.stem)

        staged_video = Path("source") / video.name
        staged_video.parent.mkdir(parents=True, exist_ok=True)
        try:
            staged_video.hardlink_to(video)
        except OSError:
            shutil.copy2(video, staged_video)

        scratch_dir = Path(".scratch")
        scratch_dir.mkdir(parents=True, exist_ok=True)
        scratch_proxy = scratch_dir / "preview.part.webm"
        scratch_poster = scratch_dir / "poster.part.png"

        encoder_args = _select_webm_encoder(ffmpeg)
        scale_expr = (
            f"scale=w=min(iw\\,{proxy_max_edge}):h=min(ih\\,{proxy_max_edge})"
            ":force_original_aspect_ratio=decrease:force_divisible_by=2"
        )
        transcode = _run_media_command(
            ffmpeg,
            "-y",
            "-hide_banner",
            "-nostats",
            "-xerror",
            "-loglevel",
            "info",
            "-copyts",
            "-i",
            str(video),
            "-map",
            f"0:{stream_index}",
            "-an",
            "-vf",
            f"showinfo,setpts=PTS-STARTPTS,{scale_expr}",
            "-fps_mode",
            "passthrough",
            *encoder_args,
            "-pix_fmt",
            "yuv420p",
            "-g",
            str(keyframe_interval),
            "-f",
            "webm",
            str(scratch_proxy),
        )

        parsed = _parse_showinfo_logs(transcode.stderr, source_tb)
        source_frames = parsed.get(0, [])
        _, duration_ms, source_offset_ms = _compute_timing(source_frames, source_tb)
        default_clip, proposal_items = _build_proposals(duration_ms, trim_margin_pct)

        midpoint_sec = ((default_clip["start_ms"] + default_clip["end_ms"]) / 2.0) / 1000.0
        _run_media_command(
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-ss",
            f"{max(0.0, midpoint_sec):.3f}",
            "-i",
            str(scratch_proxy),
            "-frames:v",
            "1",
            "-c:v",
            "png",
            "-f",
            "image2",
            str(scratch_poster),
        )
        if not scratch_poster.is_file():
            _run_media_command(
                ffmpeg,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(scratch_proxy),
                "-frames:v",
                "1",
                "-c:v",
                "png",
                "-f",
                "image2",
                str(scratch_poster),
            )

        final_proxy = Path("preview.webm")
        final_poster = Path("poster.png")
        os.replace(scratch_proxy, final_proxy)
        os.replace(scratch_poster, final_poster)
        with os.scandir(scratch_dir) as entries:
            if not any(entries):
                scratch_dir.rmdir()

        return {
            "video": staged_video,
            "preview": final_proxy,
            "poster": final_poster,
            "proposals": {
                "source_sha256": source_sha256,
                "duration_ms": duration_ms,
                "source_offset_ms": source_offset_ms,
                "default_clip": default_clip,
                "proposals": proposal_items,
            },
        }


class ReviewVideoClip(Op):
    """Pause at a typed clip selector checkpoint bound to declared preview artifacts."""

    TITLE = "Review Video Clip"
    CATEGORY = "Video"
    CACHEABLE = True
    SIDE_EFFECTS = SideEffect.NONE

    class Outputs(TypedDict):
        clip: Annotated[ClipRange, clip_selector]

    def run(
        self,
        video: Path,
        preview: VideoWebm,
        proposals: VideoClipProposals,
        poster: ImageFile | None = None,
        prompt: str = "Select the clip interval to extract.",
    ) -> Outputs:
        """Verify source identity, open a typed clip checkpoint, and return the accepted range."""
        del preview
        actual_sha256 = _file_sha256(video)
        if actual_sha256 != proposals["source_sha256"]:
            raise ValueError(
                "Clip proposals and duration do not match the recorded source video digest."
            )
        declared_sources = ["preview", "poster"] if poster is not None else ["preview"]
        selected: ClipRange = self.checkpoint_typed(
            prompt,
            Annotated[ClipRange, clip_selector],
            context={
                "duration_ms": proposals["duration_ms"],
                "source_sha256": proposals["source_sha256"],
                "source_filename": video.name,
                "source_offset_ms": proposals["source_offset_ms"],
                "proposals": proposals["proposals"],
            },
            sources=declared_sources,
            suggestion=proposals["default_clip"],
        )
        return {"clip": selected}


class ReviewSourceVideo(Op):
    """Choose a clip on the original video using container timing metadata."""

    TITLE = "Review Source Video"
    CATEGORY = "Video"
    CACHEABLE = False
    SIDE_EFFECTS = SideEffect.READ

    class Outputs(TypedDict):
        video: str
        clip: Annotated[ClipRange, clip_selector]

    def run(
        self,
        video: Annotated[FileUri, Media("video/*")],
        prompt: str = "Select the clip interval to extract.",
    ) -> Outputs:
        path = path_from_file_uri(video)
        stream, container = _probe_video_metadata(_require_executable("ffprobe"), path)
        try:
            container_start = Fraction(container.get("start_time", "0"))
            video_start = Fraction(stream.get("start_time", str(container_start)))
            lead_in = max(Fraction(0), video_start - container_start)
            container_duration = (
                Fraction(container["duration"])
                if container.get("duration") not in (None, "N/A")
                else None
            )
            if container_duration is not None and "matroska" in container.get(
                "format_name", ""
            ).split(","):
                # Matroska reports the end on its timestamp scale.
                container_duration -= container_start
            if stream.get("duration") not in (None, "N/A"):
                duration = Fraction(stream["duration"])
            elif container_duration is not None:
                duration = container_duration - lead_in
            else:
                raise ValueError("Duration is missing")
            duration_ms = round(duration * 1000)
            if duration_ms <= 0:
                raise ValueError("Duration must be positive")
        except (KeyError, ValueError, ZeroDivisionError) as exc:
            raise ValueError(f"Video timing metadata is unavailable for {path.name!r}.") from exc
        default_clip, proposals = _build_proposals(duration_ms, 0.1)
        self.set_run_title(path.stem)
        selected: ClipRange = self.checkpoint_typed(
            prompt,
            Annotated[ClipRange, clip_selector],
            context={
                "duration_ms": duration_ms,
                "source_filename": path.name,
                "source_offset_ms": round(video_start * 1000),
                "preview_offset_ms": round(lead_in * 1000),
                "preview_duration_ms": round((container_duration or duration + lead_in) * 1000),
                "preview_origin_ms": round(container_start * 1000),
                "proposals": proposals,
            },
            sources=("video",),
            suggestion=default_clip,
        )
        return {"video": video, "clip": selected}


class ExtractVideoFrames(Op):
    """Extract JPEG frames and source timestamps within an end-exclusive millisecond clip."""

    TITLE = "Extract Timestamped Video Frames"
    CATEGORY = "Video"
    CACHEABLE = True
    SIDE_EFFECTS = SideEffect.NONE

    class Outputs(TypedDict):
        images: Directory
        manifest: JsonFile

    def run(
        self,
        video: Path,
        clip: ClipRange,
        sample_hz: Annotated[float, Range(0.0, 120.0)] = 0.0,
        long_edge: Annotated[int, Range(64, 4096, step=1)] = 1280,
    ) -> Outputs:
        """Extract frames in ``[start_ms, end_ms)`` relative to the first displayed source frame."""
        ffprobe = _require_executable("ffprobe")
        ffmpeg = _require_executable("ffmpeg")
        stream_index, source_tb = _probe_video_stream(ffprobe, video)

        start_ms = clip["start_ms"]
        end_ms = clip["end_ms"]
        if not (0 <= start_ms < end_ms):
            raise ValueError(f"Invalid clip range [{start_ms}, {end_ms}).")

        scale_num = 1000 * source_tb.numerator
        lo_scaled = start_ms * source_tb.denominator
        hi_scaled = end_ms * source_tb.denominator
        in_window = (
            f"gte((pts-start_pts)*{scale_num}\\,{lo_scaled})"
            f"*lt((pts-start_pts)*{scale_num}\\,{hi_scaled})"
        )
        if sample_hz > 0.0:
            start_sec = start_ms / 1000.0
            bucket = f"floor(((t-start_t)-{start_sec:.9f})*{sample_hz:.12g}+1e-8)"
            prev_bucket = bucket.replace("(t-", "(prev_selected_t-")
            select_expr = (
                f"select={in_window}*(isnan(prev_selected_pts)"
                f"+gt(pts\\,prev_selected_pts)*gt({bucket}\\,{prev_bucket}))"
            )
        else:
            select_expr = f"select={in_window}"

        scale_expr = (
            f"scale=w=min(iw\\,{long_edge}):h=min(ih\\,{long_edge})"
            ":force_original_aspect_ratio=decrease"
        )

        scratch_dir = Path(".scratch")
        scratch_images = scratch_dir / "images"
        scratch_images.mkdir(parents=True, exist_ok=True)

        transcode = _run_media_command(
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-xerror",
            "-loglevel",
            "info",
            "-copyts",
            "-i",
            str(video),
            "-map",
            f"0:{stream_index}",
            "-an",
            "-vf",
            f"showinfo,{select_expr},{scale_expr},showinfo",
            "-fps_mode",
            "passthrough",
            "-q:v",
            "2",
            "-start_number",
            "1",
            str(scratch_images / "frame_%06d.jpg"),
        )

        parsed = _parse_showinfo_logs(transcode.stderr, source_tb)
        all_frames = parsed.get(0, [])
        first_pts, actual_duration_ms, source_offset_ms = _compute_timing(all_frames, source_tb)
        if end_ms > actual_duration_ms:
            raise ValueError(
                f"Clip end_ms ({end_ms}) exceeds source duration ({actual_duration_ms} ms)."
            )

        selected_filter_idx = max((idx for idx in parsed if idx > 0), default=-1)
        selected_raw = parsed.get(selected_filter_idx, []) if selected_filter_idx > 0 else []
        if not selected_raw:
            raise ValueError(
                f"No video frames fall inside [{start_ms}, {end_ms}) ms; choose a wider interval."
            )

        rows: list[dict[str, Any]] = []
        lo_frac = Fraction(start_ms, 1)
        hi_frac = Fraction(end_ms, 1)
        for out_idx, item in enumerate(selected_raw):
            pts = item["pts"]
            rel_sec = Fraction(pts - first_pts) * source_tb
            rel_ms = rel_sec * 1000
            if not (lo_frac <= rel_ms < hi_frac):
                raise RuntimeError(
                    f"Extracted frame PTS {pts} ({float(rel_ms):.3f} ms) lies outside [{start_ms}, {end_ms})."
                )
            rows.append(
                {
                    "image": f"frame_{out_idx + 1:06d}.jpg",
                    "source_pts": pts,
                    "source_seconds": float(Fraction(pts) * source_tb),
                    "offset_ms": float(rel_ms),
                    "seconds": float(rel_sec),
                    "time_base": [source_tb.numerator, source_tb.denominator],
                    "width": item["width"],
                    "height": item["height"],
                }
            )

        written_files = sorted(path.name for path in scratch_images.iterdir() if path.is_file())
        expected_files = [str(row["image"]) for row in rows]
        if written_files != expected_files:
            raise RuntimeError("Extracted JPEG filenames do not match recorded frame timestamps.")

        images_dir = Path("images")
        if images_dir.exists():
            shutil.rmtree(images_dir)
        os.replace(scratch_images, images_dir)

        scratch_manifest = scratch_dir / "manifest.part.json"
        manifest_payload = {
            "schema_version": 1,
            "time_reference": "Seconds from the first displayed video frame",
            "source_filename": video.name,
            "source_first_pts": first_pts,
            "source_offset_ms": source_offset_ms,
            "duration_ms": actual_duration_ms,
            "time_base": [source_tb.numerator, source_tb.denominator],
            "clip": {"start_ms": start_ms, "end_ms": end_ms},
            "sample_hz": sample_hz,
            "frames": rows,
        }
        scratch_manifest.write_text(
            json.dumps(manifest_payload, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
        final_manifest = Path("manifest.json")
        os.replace(scratch_manifest, final_manifest)
        with os.scandir(scratch_dir) as entries:
            if not any(entries):
                scratch_dir.rmdir()

        return {"images": images_dir, "manifest": final_manifest}


class SourceFrames(TypedDict):
    images: Directory
    manifest: JsonFile


@op(title="Extract Source Video Frames", category="Video", cacheable=False, side_effects="read")
def extract_source_frames(
    video: Annotated[FileUri, Media("video/*")],
    clip: ClipRange,
    sample_hz: Annotated[float, Range(0.0, 120.0)] = 0.0,
    long_edge: Annotated[int, Range(64, 4096, step=1)] = 1280,
) -> SourceFrames:
    """Extract timestamped frames in the accepted clip from the original video."""
    return ExtractVideoFrames().run(path_from_file_uri(video), clip, sample_hz, long_edge)
