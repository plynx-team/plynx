"""Ops, health, upload, and garbage-collection routes."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from collections.abc import AsyncGenerator
from pathlib import Path, PureWindowsPath
from typing import Any, BinaryIO
from uuid import uuid4

from fastapi import APIRouter, Request, UploadFile
from starlette.datastructures import UploadFile as ParsedUploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect

from plynx.api_models import (
    CleanRequest,
    CleanResponse,
    DirectoryUploadResponse,
    HealthResponse,
    OpEntry,
    UploadResponse,
    WidgetAssetBundle,
    WidgetViewName,
)
from plynx.cas import clean
from plynx.server.state import ServerStateDep, error_response

router = APIRouter()


class UploadTooLarge(MultiPartException):
    pass


class _UploadCanceled(MultiPartException):
    pass


class _DirectoryFormParser(MultiPartParser):
    complete = False

    def on_end(self) -> None:
        self.complete = True


def _uploads_dir(root: Path) -> Path:
    directory = (root / ".plynx" / "uploads").resolve()
    if directory == root or not directory.is_relative_to(root):
        raise ValueError("Uploads must be stored inside the workspace")
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def _valid_upload_name(name: str) -> bool:
    return (
        bool(name)
        and not name.endswith((".", " "))
        and not any(char in '<>:"/\\|?*' or ord(char) < 32 for char in name)
        and not PureWindowsPath(name).is_reserved()
    )


async def _write_upload(file: ParsedUploadFile, handle: BinaryIO, limit: int) -> None:
    from plynx.server.app import UPLOAD_CHUNK_SIZE

    bytes_written = 0
    while chunk := await file.read(UPLOAD_CHUNK_SIZE):
        bytes_written += len(chunk)
        if bytes_written > limit:
            raise UploadTooLarge(f"File size exceeds the limit of {limit} bytes")
        handle.write(chunk)


async def _bounded_upload_stream(request: Request, limit: int) -> AsyncGenerator[bytes, None]:
    size = 0
    try:
        async for chunk in request.stream():
            size += len(chunk)
            if size > limit:
                raise UploadTooLarge("Folder upload exceeds the aggregate request size limit")
            yield chunk
    except ClientDisconnect as exc:
        raise _UploadCanceled("Folder upload canceled") from exc


def _directory_paths(manifest: str, count: int) -> tuple[str, list[Path]]:
    """Validate browser-relative paths before constructing any destination."""
    paths = json.loads(manifest)
    if (
        not isinstance(paths, list)
        or len(paths) != count
        or any(not isinstance(path, str) for path in paths)
    ):
        raise ValueError("Provide one relative path for each selected file")
    parts = [path.split("/") for path in paths]
    name = parts[0][0]
    if any(
        len(entry) < 2 or entry[0] != name or not all(map(_valid_upload_name, entry))
        for entry in parts
    ):
        raise ValueError("Folder entries must have safe relative paths under one folder")
    return name, [Path(*entry[1:]) for entry in parts]


@router.get("/health", response_model=HealthResponse)
async def get_health() -> HealthResponse:
    """Return server health and version."""
    return HealthResponse()


@router.get("/ops", response_model=list[OpEntry])
async def get_ops(state: ServerStateDep) -> list[OpEntry]:
    """Return all registered operations."""
    if hasattr(state.registry, "refresh"):
        await asyncio.to_thread(state.registry.refresh)
    return await asyncio.to_thread(state.registry.list_ops)


@router.get("/widgets/{pack}/{name}/{view}", response_model=WidgetAssetBundle)
async def get_widget_bundle(
    pack: str,
    name: str,
    view: WidgetViewName,
    value_id: str,
    version: int,
    state: ServerStateDep,
) -> Any:
    """Resolve and load packaged HTML/CSS/JS assets for a registered widget view."""
    if hasattr(state.registry, "refresh"):
        await asyncio.to_thread(state.registry.refresh)
    loader = getattr(state.registry, "load_widget_bundle", None)
    if loader is None:
        return error_response(404, "widget_not_found", "Widget registry is unavailable")
    bundle = await asyncio.to_thread(
        loader,
        f"{pack}:{name}",
        value_id=value_id,
        version=version,
        view=view,
    )
    if bundle is None:
        return error_response(
            404,
            "widget_not_found",
            f"Widget '{pack}:{name}' ({view}) is unavailable for {value_id} v{version}",
        )
    return bundle


@router.post("/uploads", response_model=UploadResponse, status_code=201)
async def upload_file_endpoint(
    file: UploadFile,
    state: ServerStateDep,
    request: Request,
) -> Any:
    """Upload a multipart file into ``.plynx/uploads/``."""
    import plynx.server.app as app_mod

    max_upload_bytes = app_mod.MAX_UPLOAD_SIZE_BYTES
    raw_filename = file.filename or ""
    if (
        not raw_filename
        or "/" in raw_filename
        or "\\" in raw_filename
        or ".." in raw_filename
        or "\x00" in raw_filename
        or Path(raw_filename).name != raw_filename
        or raw_filename == "."
        or (os.name == "nt" and not _valid_upload_name(raw_filename))
    ):
        return error_response(
            400,
            "invalid_filename",
            "Uploaded filename cannot contain path separators or traversal characters",
        )

    try:
        uploads_dir = _uploads_dir(state.workspace_root)
    except (OSError, RuntimeError, ValueError) as exc:
        return error_response(400, "invalid_upload_location", str(exc))

    fd, tmp_path_str = tempfile.mkstemp(
        dir=str(uploads_dir),
        prefix=".upload-",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_path_str)
    try:
        with os.fdopen(fd, "wb") as handle:
            await _write_upload(file, handle, max_upload_bytes)
        if await request.is_disconnected():
            return error_response(499, "upload_canceled", "File upload canceled")
        # Choose the final name after streaming, with no await between checking and publishing.
        dest = uploads_dir / raw_filename
        stem, suffix = dest.stem, dest.suffix
        counter = 1
        while dest.exists() or dest.is_symlink():
            dest = uploads_dir / f"{stem}-{counter}{suffix}"
            counter += 1
        os.replace(tmp_path, dest)
    except UploadTooLarge as exc:
        return error_response(413, "upload_too_large", str(exc))
    finally:
        tmp_path.unlink(missing_ok=True)

    rel_path = dest.relative_to(state.workspace_root.resolve()).as_posix()
    return UploadResponse(path=rel_path)


@router.post("/uploads/directory", response_model=DirectoryUploadResponse, status_code=201)
async def upload_directory_endpoint(request: Request, state: ServerStateDep) -> Any:
    """Publish the uploaded folder after all entries are validated and written."""
    import plynx.server.app as app_mod

    if not request.headers.get("content-type", "").lower().startswith("multipart/form-data;"):
        return error_response(415, "invalid_upload", "Expected a multipart folder upload")

    limit = app_mod.MAX_DIRECTORY_UPLOAD_SIZE_BYTES
    # Allow room for the path manifest and multipart headers in addition to file data.
    request_limit = limit + 4 * 1024 * 1024
    parser = _DirectoryFormParser(
        request.headers,
        _bounded_upload_stream(request, request_limit),
        max_files=app_mod.MAX_DIRECTORY_UPLOAD_FILES,
        max_fields=1,
    )
    try:
        form = await parser.parse()
        try:
            if not parser.complete:
                return error_response(400, "invalid_upload", "Incomplete folder upload")
            parts = form.getlist("files")
            manifest = form.get("paths")
            if not parts:
                return error_response(400, "empty_upload", "Select a folder containing files")
            if not isinstance(manifest, str) or any(key not in ("paths", "files") for key in form):
                raise ValueError("Expected multipart fields 'paths' and 'files'")
            files = [part for part in parts if isinstance(part, ParsedUploadFile)]
            if len(files) != len(parts):
                raise ValueError("Each folder entry must be an uploaded file")
            name, paths = _directory_paths(manifest, len(files))
            file_limit = app_mod.MAX_UPLOAD_SIZE_BYTES
            if any((file.size or 0) > file_limit for file in files):
                raise UploadTooLarge(f"Each file must be at most {file_limit} bytes")
            if sum(file.size or 0 for file in files) > limit:
                raise UploadTooLarge(f"Folder contents must total at most {limit} bytes")

            uploads_dir = _uploads_dir(state.workspace_root)
            destination = uploads_dir / f"folder-{uuid4().hex}"
            with tempfile.TemporaryDirectory(dir=uploads_dir.parent, prefix=".upload-") as temp:
                staged = Path(temp) / name
                for file, path in zip(files, paths, strict=True):
                    if await request.is_disconnected():
                        raise ClientDisconnect
                    target = staged / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as handle:
                        await _write_upload(file, handle, file_limit)
                if await request.is_disconnected():
                    raise ClientDisconnect
                # Move the entire staged directory at once. Each destination is unique.
                staged.parent.rename(destination)
            return DirectoryUploadResponse(uri=(destination / name).as_uri())
        finally:
            await form.close()
    except (ClientDisconnect, _UploadCanceled):
        return error_response(499, "upload_canceled", "Folder upload canceled")
    except UploadTooLarge as exc:
        return error_response(413, "upload_too_large", str(exc))
    except (FileExistsError, NotADirectoryError):
        return error_response(400, "invalid_upload", "Folder entries contain conflicting paths")
    except (ValueError, MultiPartException) as exc:
        return error_response(400, "invalid_upload", str(exc))
    except OSError as exc:
        return error_response(500, "upload_failed", f"Cannot store folder upload: {exc}")


@router.post("/clean", response_model=CleanResponse)
async def clean_endpoint(
    state: ServerStateDep,
    req: CleanRequest | None = None,
) -> Any:
    """Delete old unpinned runs, abandoned saved items and unreferenced blobs."""
    clean_req = req if req is not None else CleanRequest()
    try:
        res = await asyncio.to_thread(
            clean,
            state.workspace_root,
            days=clean_req.days,
            dry_run=clean_req.dry_run,
        )
    except Exception as exc:
        return error_response(500, "clean_failed", str(exc))

    return CleanResponse(
        deleted_runs=res.runs_deleted,
        deleted_blobs=res.blobs_deleted,
        deleted_item_folders=res.item_folders_deleted,
        reclaimed_bytes=res.bytes_reclaimed,
    )
