"""Renewable, read-only capability grants scoped to declared review artifacts."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import os
import re
import time
from collections.abc import AsyncIterator
from pathlib import PurePosixPath
from typing import Any, BinaryIO, Final
from urllib.parse import quote

from plynx_sdk.protocol import InputDirectoryValue, InputFileValue, ProtocolError
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, Response, StreamingResponse
from starlette.types import Receive, Scope, Send

from plynx.api_models import (
    ArtifactGrantHandle,
    ArtifactGrantsResponse,
    GrantedDirectoryEntry,
)
from plynx.local_uri import ReviewFileUri
from plynx.server.artifacts import artifact_media_type

DEFAULT_ARTIFACT_GRANT_TTL_SECONDS: Final[float] = 300.0
ARTIFACT_GRANT_TTL_ENV: Final[str] = "PLYNX_ARTIFACT_GRANT_TTL_SECONDS"

GRANT_CORS_HEADERS: Final[dict[str, str]] = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, HEAD",
    "Access-Control-Allow-Headers": "Range",
    "Access-Control-Expose-Headers": (
        "Accept-Ranges, Content-Length, Content-Range, X-Artifact-Media-Type"
    ),
    "Cross-Origin-Resource-Policy": "cross-origin",
    "Cache-Control": "private, no-store",
}


class ArtifactGrantError(ValueError):
    """Base error for invalid or expired artifact media grants."""


class InvalidArtifactGrantError(ArtifactGrantError):
    """Raised when a grant token is malformed, tampered with, or mismatched."""


class ExpiredArtifactGrantError(ArtifactGrantError):
    """Raised when a valid grant token has passed its expiration timestamp."""


class UndeclaredArtifactPortError(ArtifactGrantError):
    """Raised when a caller requests a port outside the review's declared sources."""


class _OpenedFileResponse(StreamingResponse):
    """Stream from the same descriptor whose identity was checked."""

    def __init__(self, file: BinaryIO, start: int, length: int, headers: dict[str, str]) -> None:
        self.file = file
        super().__init__(
            self._chunks(start, length), 206 if "content-range" in headers else 200, headers
        )

    async def _chunks(self, start: int, length: int) -> AsyncIterator[bytes]:
        await run_in_threadpool(self.file.seek, start)
        while length:
            chunk = await run_in_threadpool(self.file.read, min(length, 64 * 1024))
            if not chunk:
                raise OSError("The review source was truncated during playback")
            length -= len(chunk)
            yield chunk

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.file.close()


def serve_review_file_uri(
    source: ReviewFileUri,
    response: FileResponse,
    method: str,
    byte_range: str | None,
    if_range: str | None,
) -> Response:
    """Apply range headers and serve a verified local file without reopening its path."""
    # Nonblocking open avoids waiting if the file has been replaced with a pipe.
    fd = os.open(
        source.path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    )
    file: BinaryIO | None = None
    try:
        info = os.fstat(fd)
        source.check(info)
        file = os.fdopen(fd, "rb")
        response.set_stat_headers(info)
        headers = dict(response.headers)
        start, end = 0, info.st_size
        if byte_range and (
            if_range is None or if_range in (headers["etag"], headers["last-modified"])
        ):
            matched = re.fullmatch(r"bytes=(\d{0,20})-(\d{0,20})", byte_range.strip())
            if matched is not None and any(matched.groups()):
                first, last = matched.groups()
                if first:
                    start = int(first)
                    if last:
                        end = min(end, int(last) + 1)
                else:
                    start = max(0, end - int(last))
            if matched is None or not any(matched.groups()) or start >= end:
                return Response(
                    status_code=416, headers={"Content-Range": f"bytes */{info.st_size}"}
                )
            headers["content-range"] = f"bytes {start}-{end - 1}/{info.st_size}"
        headers["content-length"] = str(end - start)
        if method == "HEAD":
            return Response(status_code=206 if "content-range" in headers else 200, headers=headers)
        streamed = _OpenedFileResponse(file, start, end - start, headers)
        file = None
        fd = -1
        return streamed
    finally:
        if file is not None:
            file.close()
        elif fd != -1:
            os.close(fd)


def default_artifact_grant_ttl_seconds() -> float:
    """Resolve initial grant TTL in seconds from environment or default."""
    raw = os.environ.get(ARTIFACT_GRANT_TTL_ENV)
    if raw is None or not raw.strip():
        return DEFAULT_ARTIFACT_GRANT_TTL_SECONDS
    try:
        parsed = float(raw.strip())
    except ValueError:
        return DEFAULT_ARTIFACT_GRANT_TTL_SECONDS
    if not math.isfinite(parsed) or parsed <= 0.0:
        return DEFAULT_ARTIFACT_GRANT_TTL_SECONDS
    return parsed


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes:
    if not encoded or not encoded.isascii():
        raise InvalidArtifactGrantError("Invalid artifact grant encoding")
    pad_len = (-len(encoded)) % 4
    try:
        return base64.urlsafe_b64decode(encoded + ("=" * pad_len))
    except (binascii.Error, ValueError) as exc:
        raise InvalidArtifactGrantError("Invalid artifact grant encoding") from exc


def sign_artifact_grant(payload: dict[str, Any], secret: bytes) -> str:
    """Sign a grant payload with HMAC-SHA256 and return ``<payload>.<sig>``."""
    raw_payload = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_part = _b64url_encode(raw_payload)
    digest = hmac.new(secret, payload_part.encode("ascii"), hashlib.sha256).digest()
    return f"{payload_part}.{_b64url_encode(digest)}"


def verify_artifact_grant(
    token: str,
    secret: bytes,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Verify HMAC signature and expiration timestamp of an artifact grant token."""
    parts = token.split(".")
    if len(parts) != 2:
        raise InvalidArtifactGrantError("Malformed artifact grant token")
    payload_part, sig_part = parts
    provided_sig = _b64url_decode(sig_part)
    expected_sig = hmac.new(secret, payload_part.encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(expected_sig, provided_sig):
        raise InvalidArtifactGrantError("Invalid artifact grant signature")

    try:
        payload = json.loads(_b64url_decode(payload_part).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidArtifactGrantError("Invalid artifact grant payload") from exc

    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise InvalidArtifactGrantError("Unsupported artifact grant version")

    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or not math.isfinite(exp):
        raise InvalidArtifactGrantError("Invalid artifact grant expiration")

    check_now = time.time() if now is None else now
    if check_now >= float(exp):
        raise ExpiredArtifactGrantError("Artifact media grant has expired")
    return payload


def _encode_entry_path(entry_path: str) -> str:
    return "/".join(quote(seg, safe="") for seg in entry_path.split("/"))


def mint_review_artifact_grants(
    *,
    run_id: str,
    occurrence_id: str,
    raw_sources: Any,
    secret: bytes,
    ttl_seconds: float,
    requested_ports: list[str] | None = None,
    now: float | None = None,
) -> ArtifactGrantsResponse:
    """Mint renewable read-only grants strictly for a review's declared artifact handles."""
    sources = raw_sources if isinstance(raw_sources, dict) else {}
    if requested_ports is not None:
        undeclared = [port for port in requested_ports if port not in sources]
        if undeclared:
            joined = ", ".join(undeclared)
            raise UndeclaredArtifactPortError(
                f"Artifact handle(s) not declared on this review: {joined}"
            )
        selected_ports = list(dict.fromkeys(requested_ports))
    else:
        selected_ports = list(sources.keys())

    issued_at = time.time() if now is None else now
    expires_at = issued_at + max(float(ttl_seconds), 0.001)
    grants: dict[str, ArtifactGrantHandle] = {}

    for port in selected_ports:
        raw_desc = sources.get(port)
        if not isinstance(raw_desc, dict):
            continue
        kind = raw_desc.get("kind")
        if kind == "file_uri":
            file_uri = ReviewFileUri.model_validate(raw_desc)
            file_uri.check(file_uri.path.stat())
            media = artifact_media_type(file_uri.filename, file_uri.media)
            token = sign_artifact_grant(
                {
                    "v": 1,
                    "k": kind,
                    "run": run_id,
                    "occ": occurrence_id,
                    "port": port,
                    "exp": expires_at,
                },
                secret,
            )
            grants[port] = ArtifactGrantHandle(
                port=port,
                kind="file",
                filename=file_uri.filename,
                size_bytes=file_uri.identity[2],
                media=media,
                url=f"/api/v1/artifact-grants/{token}",
                expires_at=expires_at,
            )
        elif kind == "file":
            try:
                file_ref = InputFileValue.from_dict(raw_desc)
            except ProtocolError:
                continue
            filename = PurePosixPath(file_ref.path).name
            media = artifact_media_type(filename, None)
            token = sign_artifact_grant(
                {
                    "v": 1,
                    "k": "file",
                    "run": run_id,
                    "occ": occurrence_id,
                    "port": port,
                    "sha": file_ref.sha256,
                    "fn": filename,
                    "mt": media,
                    "exp": expires_at,
                },
                secret,
            )
            grants[port] = ArtifactGrantHandle(
                port=port,
                kind="file",
                filename=filename,
                sha256=file_ref.sha256,
                size_bytes=file_ref.size_bytes,
                media=media,
                url=f"/api/v1/artifact-grants/{token}",
                expires_at=expires_at,
            )
        elif kind == "directory":
            try:
                dir_ref = InputDirectoryValue.from_dict(raw_desc)
            except ProtocolError:
                continue
            token = sign_artifact_grant(
                {
                    "v": 1,
                    "k": "dir",
                    "run": run_id,
                    "occ": occurrence_id,
                    "port": port,
                    "tree": dir_ref.tree_sha256,
                    "exp": expires_at,
                },
                secret,
            )
            prefix = f"/api/v1/artifact-grants/{token}/entries"
            granted_entries: list[GrantedDirectoryEntry] = []
            for entry in dir_ref.entries or []:
                entry_name = PurePosixPath(entry.path).name
                entry_media = artifact_media_type(entry_name, None)
                granted_entries.append(
                    GrantedDirectoryEntry(
                        path=entry.path,
                        sha256=entry.sha256,
                        size_bytes=entry.size_bytes,
                        media=entry_media,
                        url=f"{prefix}/{_encode_entry_path(entry.path)}",
                    )
                )
            grants[port] = ArtifactGrantHandle(
                port=port,
                kind="directory",
                tree_sha256=dir_ref.tree_sha256,
                entry_url_prefix=prefix,
                expires_at=expires_at,
                entries=granted_entries,
            )

    return ArtifactGrantsResponse(
        run_id=run_id,
        occurrence_id=occurrence_id,
        expires_at=expires_at,
        grants=grants,
    )
