"""Freeze a typed request and validate proposals outside the store transaction."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from plynx_sdk.protocol import InputsManifest, ScalarValue, is_typed_answer
from plynx_sdk.types import path_from_file_uri
from plynx_sdk.values import check_shape

from plynx.cas.cache_key import SourceHashCache
from plynx.engine.runner import LocalExecutor, _compute_env_hash
from plynx.local_uri import ReviewFileUri, file_identity
from plynx.registry.pack_registry import PackRegistry, is_direct_builtin_pack

VALIDATOR_TIMEOUT_SECONDS = 10.0


class ValidatorTimeout(RuntimeError):
    """The validator exceeded the review time limit."""


class ReviewChanged(RuntimeError):
    """The installed operation no longer matches its frozen request."""


def revision(registry: PackRegistry, op: str, cache: SourceHashCache | None = None) -> list[str]:
    entry = registry.get(op)
    if entry is None or not entry.valid:
        raise ReviewChanged(f"Operation {op} is unavailable")
    pack = registry.discovered_packs[entry.pack]
    return list(
        (cache or SourceHashCache()).digests(registry.workspace_root / entry.source, pack, None, op)
    )


def freeze_review(
    root: Path,
    op: str,
    request: dict[str, Any],
    inputs: InputsManifest,
    source_cache: SourceHashCache,
) -> dict[str, Any]:
    registry = PackRegistry(root)
    entry = registry.get(op)
    sources = {}
    for port in request["sources"]:
        artifact = inputs.inputs.get(port)
        if artifact is not None and not isinstance(artifact, ScalarValue):
            sources[port] = artifact.to_dict()
            continue
        spec = None
        if entry is not None:
            extra_port = entry.extra_inputs_type if entry.allow_extra_inputs else None
            spec = next((item for item in entry.inputs if item.name == port), extra_port)
        if (
            spec is None
            or spec.uri_kind != "file"
            or not isinstance(artifact, ScalarValue)
            or not isinstance(artifact.value, str)
        ):
            raise ValueError(f"{port}: expected a bound artifact or FileUri input")
        path = path_from_file_uri(artifact.value)
        try:
            identity = file_identity(path.stat())
        except OSError as exc:
            raise ValueError(f"{port}: the review source file is unavailable") from exc
        sources[port] = ReviewFileUri(
            uri=artifact.value, filename=path.name, media=spec.media, identity=identity
        ).model_dump(mode="json")
    widget_id = request.get("widget_id")
    extra: dict[str, Any] = {}
    if isinstance(widget_id, str):
        resolved_widget = registry.resolve_widget(widget_id, request["id"], request["version"])
        extra["widget"] = resolved_widget.model_dump() if resolved_widget is not None else None
    return dict(
        request,
        **extra,
        sources=sources,
        op=op,
        revision=revision(registry, op, source_cache),
    )


def validate_review(root: Path, request: dict[str, Any], encoded: str) -> PackRegistry:
    proposal = json.loads(encoded)
    if not is_typed_answer(proposal):
        raise ValueError("Expected a typed proposal")
    value = proposal["$typed"]
    ScalarValue(value)
    check_shape(value, request["json_schema"], "value")
    for port, descriptor in request.get("sources", {}).items():
        if descriptor["kind"] == "file_uri":
            source = ReviewFileUri.model_validate(descriptor)
            try:
                source.check(source.path.stat())
            except OSError as exc:
                raise ValueError(f"{port}: the review source file is unavailable") from exc
    registry = PackRegistry(root)
    op = request["op"]
    if revision(registry, op) != request["revision"]:
        raise ReviewChanged("Operation changed since this checkpoint opened")
    name = op.split("/")[0]
    pack = registry.discovered_packs[name]
    executor = LocalExecutor(root)
    if is_direct_builtin_pack(pack):
        python = Path(sys.executable)
        env = executor._build_direct_child_env(pack)
    else:
        env_dir = root / ".plynx" / "envs" / f"{name}-{_compute_env_hash(pack)}"
        python = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        env = executor._build_child_env(env_dir)
    try:
        result = subprocess.run(
            [str(python), "-B", "-m", "plynx_sdk.validate_review"],
            cwd=pack,
            input=json.dumps([request, value]),
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=VALIDATOR_TIMEOUT_SECONDS,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ValidatorTimeout("Validator timed out") from exc
    except OSError as exc:
        raise RuntimeError(f"Validator could not start: {exc}") from exc
    if result.returncode == 3 and result.stdout:
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(f"Validator crashed: {result.stdout.strip()}") from exc
        if isinstance(payload, dict) and isinstance(payload.get("error"), str):
            raise ValueError(payload["error"])
        raise RuntimeError(f"Validator crashed: {result.stdout.strip()}")
    if result.returncode:
        raise RuntimeError(f"Validator crashed: {result.stderr.strip()}")
    return registry
