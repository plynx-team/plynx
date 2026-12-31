"""Cache key computation per PROTOCOL.md section 6."""

from __future__ import annotations

import ast
import json
import os
from collections import deque
from collections.abc import Iterator, Mapping
from importlib.util import resolve_name
from pathlib import Path
from threading import Lock
from typing import Any

from plynx_sdk.protocol import (
    CheckpointAnswer,
    GraphEditPolicy,
    InputDirectoryValue,
    InputFileValue,
    InputsManifest,
    ScalarValue,
)

from plynx.cas.blob_store import hash_bytes, hash_file


def _skip_pack_entry(name: str) -> bool:
    return (
        name.startswith(".")
        or name == "__pycache__"
        or name.endswith((".egg-info", ".pyc", ".pyo"))
    )


def _module_name(relative_path: Path) -> str:
    parts = relative_path.with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


class _PackSources:
    def __init__(self, pack_dir: Path, pack_name: str) -> None:
        src = pack_dir / "src"
        self.import_root = src if src.is_dir() else pack_dir
        self.modules: dict[str, Path] = {}
        data_candidates: list[Path] = []
        package_dirs: set[Path] = set()

        for directory, dirs, files in os.walk(self.import_root):
            folder = Path(directory)
            dirs[:] = [
                name
                for name in dirs
                if not _skip_pack_entry(name)
                and not (folder == pack_dir and name in {"build", "dist", "tests"})
            ]
            for name in files:
                path = folder / name
                if _skip_pack_entry(name) or not path.is_file():
                    continue
                if path.suffix == ".py":
                    relative_path = path.relative_to(self.import_root)
                    module = _module_name(relative_path)
                    if name == "__init__.py" or module not in self.modules:
                        self.modules[module] = path
                    if self.import_root == src and folder != src:
                        package_dirs.add(src / relative_path.parts[0])
                    elif name == "__init__.py" and folder != pack_dir:
                        package_dirs.add(folder)
                elif folder != self.import_root:
                    data_candidates.append(path)

        named_package = pack_dir / pack_name
        if self.import_root == pack_dir and named_package.is_dir():
            package_dirs = {named_package}
        self.data_files = {
            path
            for path in data_candidates
            if any(parent in package_dirs for parent in path.parents)
        }

    def _find_module(self, name: str, flat_package: str) -> Path | None:
        if name in self.modules:
            return self.modules[name]
        prefix, _, suffix = name.partition(".")
        if flat_package and prefix == flat_package:
            return self.modules.get(suffix)
        return None

    def _resolve_import(self, name: str, flat_package: str) -> Iterator[Path]:
        candidate = name
        while candidate:
            path = self._find_module(candidate, flat_package)
            if path is not None and (candidate == name or path.name == "__init__.py"):
                yield path
            candidate = candidate.rpartition(".")[0]

    def import_edges(
        self,
        path: Path,
        imports: tuple[ast.Import | ast.ImportFrom, ...],
        flat_package: str,
    ) -> Iterator[Path]:
        if path.is_relative_to(self.import_root):
            module = _module_name(path.relative_to(self.import_root))
        else:
            module = path.stem
        package = module if path.name == "__init__.py" else module.rpartition(".")[0]
        for ancestor in self._resolve_import(package, ""):
            if ancestor.name == "__init__.py":
                yield ancestor
        if flat_package:
            root_init = self.modules.get("")
            if root_init is not None:
                yield root_init
            package = f"{flat_package}.{package}" if package else flat_package

        for node in imports:
            if isinstance(node, ast.Import):
                for alias in node.names:
                    yield from self._resolve_import(alias.name, flat_package)
                continue

            base = node.module or ""
            if node.level:
                try:
                    base = resolve_name("." * node.level + base, package)
                except ImportError:
                    continue
            yield from self._resolve_import(base, flat_package)
            for alias in node.names:
                if alias.name != "*":
                    name = f"{base}.{alias.name}" if base else alias.name
                    yield from self._resolve_import(name, flat_package)
                    continue
                base_file = self._find_module(base, flat_package)
                if base_file is not None and base_file.name == "__init__.py":
                    base_module = _module_name(base_file.relative_to(self.import_root))
                    for name, child in self.modules.items():
                        if name and name.rpartition(".")[0] == base_module:
                            yield child


class SourceHashCache:
    """Memoize pack scans, import edges, and file digests for one run execution."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._packs: dict[tuple[Path, str], _PackSources] = {}
        self._hashes: dict[Path, str] = {}
        self._imports: dict[Path, tuple[ast.Import | ast.ImportFrom, ...]] = {}
        self._edges: dict[tuple[Path, Path, str], tuple[Path, ...]] = {}

    def _file_hash(self, path: Path) -> str:
        if path not in self._hashes:
            self._hashes[path], _ = hash_file(path)
        return self._hashes[path]

    def _file_imports(self, path: Path) -> tuple[ast.Import | ast.ImportFrom, ...]:
        if path not in self._imports:
            source = path.read_bytes()
            if path not in self._hashes:
                self._hashes[path] = hash_bytes(source)
            try:
                tree = ast.parse(source, filename=str(path))
            except (SyntaxError, UnicodeDecodeError):
                self._imports[path] = ()
            else:
                self._imports[path] = tuple(
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, (ast.Import, ast.ImportFrom))
                )
        return self._imports[path]

    def _source_hash(self, source: Path, pack_dir: Path | None, pack_name: str) -> str:
        if pack_dir is None or not source.is_relative_to(pack_dir):
            return self._file_hash(source)

        pack_key = (pack_dir, pack_name)
        if pack_key not in self._packs:
            self._packs[pack_key] = _PackSources(pack_dir, pack_name)
        pack = self._packs[pack_key]
        flat_package = pack_name if source.parent == pack_dir == pack.import_root else ""
        reached = {source}
        queue = deque([source])
        while queue:
            path = queue.popleft()
            edge_key = (pack_dir, path, flat_package)
            if edge_key not in self._edges:
                self._edges[edge_key] = tuple(
                    pack.import_edges(path, self._file_imports(path), flat_package)
                )
            for dependency in self._edges[edge_key]:
                if dependency not in reached:
                    reached.add(dependency)
                    queue.append(dependency)

        manifest = sorted(
            (path.relative_to(pack_dir).as_posix(), self._file_hash(path))
            for path in reached | pack.data_files
        )
        return hash_bytes(
            "\n".join(f"{path}:{digest}" for path, digest in manifest).encode("utf-8")
        )

    def digests(
        self, source: Path, pack_dir: Path | None, lock_file: Path | None, entrypoint: str
    ) -> tuple[str, str]:
        source = source.resolve()
        if pack_dir is not None:
            pack_dir = pack_dir.resolve()
        if lock_file is None and pack_dir is not None:
            lock_file = pack_dir / "uv.lock"
        project_file = pack_dir / "pyproject.toml" if pack_dir is not None else None
        pack_name, separator, _ = entrypoint.partition("/")
        if pack_dir is not None and not separator:
            pack_name = pack_dir.name

        with self._lock:
            source_digest = self._source_hash(source, pack_dir, pack_name)
            dependencies = [
                f"{label}:{self._file_hash(path.resolve())}"
                for label, path in (("pyproject.toml", project_file), ("uv.lock", lock_file))
                if path is not None and path.is_file()
            ]
            dependency_digest = (
                hash_bytes("\n".join(dependencies).encode("utf-8")) if dependencies else ""
            )
        return source_digest, dependency_digest


def canonical_json(data: Any) -> str:
    """Serialize data to canonical JSON: sorted keys, separators (',', ':'), UTF-8 characters."""
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_inputs_hash(file_and_dir_hashes: Mapping[str, str]) -> str:
    """Compute inputs_hash = sha256 of canonical JSON of {port: sha256 | tree_sha256}."""
    text = canonical_json(dict(file_and_dir_hashes))
    return hash_bytes(text.encode("utf-8"))


def compute_params_hash(
    params: Mapping[str, Any],
    *,
    checkpoint_answers: Mapping[str, CheckpointAnswer] | None = None,
    allow_graph_edits: GraphEditPolicy | None = None,
) -> str:
    """Compute params_hash = sha256 of canonical JSON of {port: value}.

    Includes __checkpoint_answers__ when answers exist and __allow_graph_edits__ when non-forbidden.
    """
    data = dict(params)
    if checkpoint_answers:
        data["__checkpoint_answers__"] = dict(checkpoint_answers)
    if allow_graph_edits is not None and allow_graph_edits != GraphEditPolicy.FORBIDDEN:
        data["__allow_graph_edits__"] = allow_graph_edits.value
    text = canonical_json(data)
    return hash_bytes(text.encode("utf-8"))


def compute_cache_key_raw(
    *,
    op_entrypoint: str,
    file_sha256: str,
    uv_lock_sha256: str = "",
    inputs_hash: str,
    params_hash: str,
) -> str:
    """Compute cache_key per PROTOCOL.md section 6.

    cache_key = sha256("\\n".join([
      "plynx-cache-1",
      op_entrypoint,
      file_sha256,
      uv_lock_sha256,
      inputs_hash,
      params_hash,
    ]))
    """
    lines = [
        "plynx-cache-1",
        op_entrypoint,
        file_sha256,
        uv_lock_sha256,
        inputs_hash,
        params_hash,
    ]
    return hash_bytes("\n".join(lines).encode("utf-8"))


def compute_cache_key(
    *,
    op_entrypoint: str,
    op_source_file: Path,
    inputs: InputsManifest,
    pack_dir: Path | None = None,
    uv_lock_path: Path | None = None,
    source_cache: SourceHashCache | None = None,
) -> str:
    """Compute the cache key for a node attempt from its inputs and pack fingerprints."""
    cache = source_cache if source_cache is not None else SourceHashCache()
    file_sha256, uv_lock_sha256 = cache.digests(
        op_source_file, pack_dir, uv_lock_path, op_entrypoint
    )

    file_and_dir_hashes: dict[str, str] = {}
    scalar_params: dict[str, Any] = {}
    for port_name, inp_val in inputs.inputs.items():
        if isinstance(inp_val, InputFileValue):
            file_and_dir_hashes[port_name] = inp_val.sha256
        elif isinstance(inp_val, InputDirectoryValue):
            file_and_dir_hashes[port_name] = inp_val.tree_sha256
        elif isinstance(inp_val, ScalarValue):
            scalar_params[port_name] = inp_val.value

    inputs_hash = compute_inputs_hash(file_and_dir_hashes)
    params_hash = compute_params_hash(
        scalar_params,
        checkpoint_answers=inputs.checkpoint_answers,
        allow_graph_edits=inputs.allow_graph_edits,
    )

    return compute_cache_key_raw(
        op_entrypoint=op_entrypoint,
        file_sha256=file_sha256,
        uv_lock_sha256=uv_lock_sha256,
        inputs_hash=inputs_hash,
        params_hash=params_hash,
    )


def items_hash_parts(
    *,
    op_entrypoint: str,
    file_sha256: str,
    uv_lock_sha256: str,
    inputs: InputsManifest,
    own_agent_config: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return the named digests that select a folder of saved items.

    They cover the same parts as the cache key, except checkpoint answers. For an operation with an
    agent, ``own_agent_config`` replaces the resolved provider and model.
    """
    parts = {
        "operation": hash_bytes(op_entrypoint.encode("utf-8")),
        "code": file_sha256,
        "dependencies": uv_lock_sha256,
    }
    policy = inputs.allow_graph_edits
    if policy is not None and policy != GraphEditPolicy.FORBIDDEN:
        parts["graph edit policy"] = hash_bytes(policy.value.encode("utf-8"))
    for port, value in inputs.inputs.items():
        if own_agent_config is not None and port in ("provider", "model"):
            continue
        if isinstance(value, InputFileValue):
            digest = value.sha256
        elif isinstance(value, InputDirectoryValue):
            digest = value.tree_sha256
        else:
            digest = hash_bytes(canonical_json(value.value).encode("utf-8"))
        parts[f"input {port}"] = digest
    for port, setting in (own_agent_config or {}).items():
        parts[f"input {port}"] = hash_bytes(canonical_json(setting).encode("utf-8"))
    return parts


def compute_items_hash(parts: Mapping[str, str]) -> str:
    """Compute the hash that names a folder of saved items from ``items_hash_parts``."""
    return hash_bytes(f"plynx-items-1\n{canonical_json(dict(parts))}".encode())
