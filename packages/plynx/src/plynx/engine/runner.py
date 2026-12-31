"""``LocalExecutor`` implementation for running node attempts in isolated ``uv`` environments."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, BinaryIO, Final

from plynx_sdk.protocol import (
    AGENT_OWN_CONFIG_ENV,
    ITEMS_CONTEXT_ENV,
    ITEMS_DIR_ENV,
    ITEMS_FILENAME,
    LOG_MUX_ENV,
    LOG_MUX_ESCAPE_ENCODED,
    LOG_MUX_ESCAPE_RAW,
    PROGRESS_ENV,
    PROGRESS_FILENAME,
    PROGRESS_FRAME_HEADER,
    AgentProvider,
    AgentTurnStatus,
    CheckpointManifest,
    CombinedLogSource,
    OutputsManifest,
    ProtocolError,
)

from plynx.api_models import NodeProgress, NodeStatus
from plynx.cas.blob_store import make_writable
from plynx.cas.materialize import safe_rmtree
from plynx.config import load_workspace_config
from plynx.engine.env import build_child_environment
from plynx.engine.executor import ExecutionRequest, NodeResult
from plynx.engine.procgroup import kill_process_group, spawn_async_process_group
from plynx.registry.pack_registry import (
    discover_packs,
    is_direct_builtin_pack,
)
from plynx.store.run_store import atomic_write_text

ENV_READY_SENTINEL: Final[str] = ".plynx_env_ready"
_PIPE_READ_CHUNK_BYTES: Final[int] = 8192
_MAX_PARTIAL_LINE_BYTES: Final[int] = 64 * 1024
_MUX_FRAME_RE: Final[re.Pattern[bytes]] = re.compile(rb"\x1ePLYNX:(stdout|stderr|agent|progress):")
_PROGRESS_HEADER_BYTES: Final[bytes] = PROGRESS_FRAME_HEADER.encode("utf-8")
_MAX_MUX_HEADER_LEN: Final[int] = len(_PROGRESS_HEADER_BYTES)
_MUX_ESCAPE_RAW_BYTES: Final[bytes] = LOG_MUX_ESCAPE_RAW.encode("utf-8")
_MUX_ESCAPE_ENCODED_BYTES: Final[bytes] = LOG_MUX_ESCAPE_ENCODED.encode("utf-8")
_GATE_TRIGGERED_MARKER: Final[str] = "validator triggered"


def _is_env_ready(env_dir: Path) -> bool:
    """Return True only when ``env_dir`` has both ``pyvenv.cfg`` and the ready sentinel."""
    return (env_dir / ENV_READY_SENTINEL).is_file() and (env_dir / "pyvenv.cfg").is_file()


def _acquire_env_file_lock(lock_path: Path) -> BinaryIO:
    """Acquire an exclusive cross-process file lock (POSIX ``flock`` / Windows ``msvcrt``)."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = lock_path.open("a+b")
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            while True:
                handle.seek(0)
                try:
                    msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    except BaseException:
        handle.close()
        raise
    return handle


def _release_env_file_lock(handle: BinaryIO) -> None:
    """Release and close a file lock acquired by ``_acquire_env_file_lock``."""
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            with contextlib.suppress(OSError):
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            with contextlib.suppress(OSError):
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    finally:
        handle.close()


def _unlink_saved_files(workdir: Path) -> None:
    """Remove read-only hardlinks to saved items, so that a new attempt can write these paths."""
    for directory, _, files in os.walk(workdir):
        for name in files:
            path = Path(directory) / name
            info = path.lstat()
            if stat.S_ISREG(info.st_mode) and info.st_nlink > 1 and not info.st_mode & stat.S_IWUSR:
                if os.name == "nt":
                    make_writable(path)
                path.unlink()


def _parse_op_spec(op: str) -> tuple[str, str]:
    """Parse ``<pack>/<module>:<Name>`` into ``(pack, module:Name)``."""
    if ":" not in op:
        raise ValueError(f"Invalid op reference {op!r}: missing ':'")
    raw_mod, _, name = op.partition(":")
    raw_mod = raw_mod.strip()
    name = name.strip()
    if not raw_mod or not name:
        raise ValueError(f"Invalid op reference {op!r}")

    if "/" in raw_mod:
        pack_name, _, rest = raw_mod.partition("/")
        module_import = f"{pack_name}.{rest.replace('/', '.')}" if rest else pack_name
    elif "." in raw_mod:
        pack_name, _, _ = raw_mod.partition(".")
        module_import = raw_mod
    else:
        pack_name = raw_mod
        module_import = raw_mod

    return pack_name, f"{module_import}:{name}"


def _find_lock_bytes(pack_dir: Path) -> bytes:
    """Return bytes of ``pack_dir / 'uv.lock'``."""
    direct_lock = pack_dir / "uv.lock"
    if direct_lock.is_file():
        return direct_lock.read_bytes()
    return b""


def _has_lockfile(pack_dir: Path) -> bool:
    return (pack_dir / "uv.lock").is_file()


def _compute_env_hash(pack_dir: Path) -> str:
    pyproject_bytes = (pack_dir / "pyproject.toml").read_bytes()
    lock_bytes = _find_lock_bytes(pack_dir)
    digest = hashlib.sha256(pyproject_bytes + b"\n" + lock_bytes).hexdigest()
    return digest[:12]


def _resolve_logs_dir(node_dir: Path) -> Path:
    if node_dir.parent.name == "nodes":
        return node_dir.parent.parent / "logs"
    return node_dir / "logs"


def _format_combined_entry(
    *,
    seq: int,
    ts: float,
    source: CombinedLogSource,
    text: str,
    turn_index: int | None = None,
    provider: str | None = None,
    status: AgentTurnStatus | None = None,
    attempt: int | None = None,
) -> bytes:
    record: dict[str, Any] = {
        "seq": seq,
        "ts": ts,
        "source": source.value,
        "text": text,
    }
    if turn_index is not None:
        record["turn_index"] = turn_index
    if provider is not None:
        record["provider"] = provider
    if status is not None:
        record["status"] = status.value
    if attempt is not None:
        record["attempt"] = attempt
    return (json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


def _scan_combined_log_state(combined_path: Path) -> tuple[int, int]:
    """Return ``(last_seq, prior_attempts)`` from an existing ``combined.jsonl`` file."""
    if not combined_path.is_file():
        return 0, 0
    try:
        raw = combined_path.read_bytes()
    except OSError:
        return 0, 0
    last_nl = raw.rfind(b"\n")
    if last_nl == -1:
        return 0, 0

    last_seq = 0
    max_attempt = 0
    has_non_trigger_content = False
    for raw_line in raw[: last_nl + 1].splitlines():
        if not raw_line.strip():
            continue
        try:
            obj = json.loads(raw_line.decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        seq = obj.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool) and seq > last_seq:
            last_seq = seq
        src = obj.get("source")
        if src == CombinedLogSource.ATTEMPT.value:
            att = obj.get("attempt")
            if isinstance(att, int) and not isinstance(att, bool) and att > max_attempt:
                max_attempt = att
        else:
            txt = obj.get("text")
            if not (
                src == CombinedLogSource.STDOUT.value
                and isinstance(txt, str)
                and txt.startswith("[gate] ")
                and _GATE_TRIGGERED_MARKER in txt
            ):
                has_non_trigger_content = True

    prior_attempts = max_attempt if max_attempt > 0 else (1 if has_non_trigger_content else 0)
    return last_seq, prior_attempts


def append_node_log_line(
    logs_dir: Path,
    node_id: str,
    source: CombinedLogSource,
    message: str,
) -> None:
    """Append ``message`` to the per-stream log file (if stdout/stderr) and ``combined.jsonl``."""
    logs_dir.mkdir(parents=True, exist_ok=True)
    if source in (CombinedLogSource.STDOUT, CombinedLogSource.STDERR):
        stream_path = logs_dir / f"{node_id}.{source.value}.log"
        with stream_path.open("ab") as handle:
            handle.write((message.rstrip("\n") + "\n").encode("utf-8"))
    combined_path = logs_dir / f"{node_id}.combined.jsonl"
    last_seq, _ = _scan_combined_log_state(combined_path)
    lines = message.rstrip("\n").splitlines() or [""]
    now = time.time()
    with combined_path.open("ab") as handle:
        for line in lines:
            last_seq += 1
            handle.write(
                _format_combined_entry(
                    seq=last_seq,
                    ts=now,
                    source=source,
                    text=line,
                )
            )


def _prepare_log_files(logs_dir: Path, node_id: str, attempt: int) -> tuple[Path, Path, Path, int]:
    logs_dir.mkdir(parents=True, exist_ok=True)
    stdout_path = logs_dir / f"{node_id}.stdout.log"
    stderr_path = logs_dir / f"{node_id}.stderr.log"
    combined_path = logs_dir / f"{node_id}.combined.jsonl"

    last_seq, prior_attempts = _scan_combined_log_state(combined_path)
    legacy_prior = (not combined_path.is_file() or last_seq == 0) and (
        (stdout_path.is_file() and stdout_path.stat().st_size > 0)
        or (stderr_path.is_file() and stderr_path.stat().st_size > 0)
    )
    effective_prior = max(prior_attempts, 1 if legacy_prior else 0)
    should_record_attempt = attempt > 1 or effective_prior > 0
    effective_attempt = max(attempt, effective_prior + 1) if should_record_attempt else attempt
    separator = f"--- attempt {effective_attempt} ---\n".encode()

    for path in (stdout_path, stderr_path):
        if attempt > 1 or (path.is_file() and path.stat().st_size > 0):
            with path.open("ab") as handle:
                handle.write(separator)
        elif not path.exists():
            path.write_bytes(b"")

    if should_record_attempt:
        last_seq += 1
        with combined_path.open("ab") as handle:
            handle.write(
                _format_combined_entry(
                    seq=last_seq,
                    ts=time.time(),
                    source=CombinedLogSource.ATTEMPT,
                    text=f"--- attempt {effective_attempt} ---",
                    attempt=effective_attempt,
                )
            )
    elif not combined_path.exists():
        combined_path.write_bytes(b"")

    return stdout_path, stderr_path, combined_path, last_seq


def _safe_partial_cut(buf: bytearray, limit: int, *, in_framed: bool) -> int:
    """Choose a flush boundary <= ``limit`` that avoids splitting frames, escapes, or UTF-8."""
    cut = min(len(buf), limit)
    if cut <= 0:
        return 0
    # The buffer holds no newline, so a progress frame in it is incomplete. Its payload must not
    # be written as text: keep the whole frame for the next read.
    progress_start = buf.rfind(_PROGRESS_HEADER_BYTES, 0, cut)
    if progress_start > 0:
        cut = progress_start
    if in_framed:
        if buf[cut - 1] == 0x1E:
            cut -= 1
    else:
        search_start = max(0, cut - _MAX_MUX_HEADER_LEN)
        rs_idx = buf.rfind(b"\x1e", search_start, cut)
        if rs_idx != -1 and rs_idx > 0:
            cut = rs_idx
    # Avoid splitting a multibyte UTF-8 sequence when possible.
    if 0 < cut < len(buf) and (buf[cut] & 0xC0) == 0x80:
        back = cut
        while back > 0 and (cut - back) < 4 and (buf[back] & 0xC0) == 0x80:
            back -= 1
        if back > 0:
            cut = back
    return cut


class _NodeLogWriter:
    """Synchronized demultiplexing writer for ``stdout.log``, ``stderr.log``, and ``combined.jsonl``."""

    def __init__(
        self,
        stdout_path: Path,
        stderr_path: Path,
        combined_path: Path,
        *,
        start_seq: int,
        progress_path: Path,
    ) -> None:
        self._progress_path = progress_path
        self._lock = threading.Lock()
        self._stdout_handle = stdout_path.open("ab")
        try:
            self._stderr_handle = stderr_path.open("ab")
        except BaseException:
            self._stdout_handle.close()
            raise
        try:
            self._combined_handle = combined_path.open("ab")
        except BaseException:
            self._stdout_handle.close()
            self._stderr_handle.close()
            raise
        self._seq = start_seq

    def _write_combined_locked(
        self,
        *,
        source: CombinedLogSource,
        text: str,
        turn_index: int | None = None,
        provider: str | None = None,
        status: AgentTurnStatus | None = None,
    ) -> None:
        self._seq += 1
        self._combined_handle.write(
            _format_combined_entry(
                seq=self._seq,
                ts=time.time(),
                source=source,
                text=text,
                turn_index=turn_index,
                provider=provider,
                status=status,
            )
        )

    def _write_stream_locked(
        self,
        source: CombinedLogSource,
        payload: bytes,
        *,
        has_newline: bool,
    ) -> None:
        target = self._stdout_handle if source == CombinedLogSource.STDOUT else self._stderr_handle
        target.write(payload + (b"\n" if has_newline else b""))
        text_bytes = payload[:-1] if (has_newline and payload.endswith(b"\r")) else payload
        self._write_combined_locked(
            source=source,
            text=text_bytes.decode("utf-8", errors="replace"),
        )

    def _write_agent_frame_locked(self, payload: bytes) -> None:
        decoded = payload.decode("utf-8", errors="replace")
        turn_index: int | None = None
        provider: str | None = None
        status: AgentTurnStatus | None = None
        text = decoded
        try:
            parsed = json.loads(decoded)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            raw_text = parsed.get("text")
            if isinstance(raw_text, str):
                text = raw_text
            raw_idx = parsed.get("turn_index")
            if isinstance(raw_idx, int) and not isinstance(raw_idx, bool):
                turn_index = raw_idx
            raw_provider = parsed.get("provider")
            if isinstance(raw_provider, str):
                provider = raw_provider
            raw_status = parsed.get("status")
            if isinstance(raw_status, str):
                with contextlib.suppress(ValueError):
                    status = AgentTurnStatus(raw_status)
        self._write_combined_locked(
            source=CombinedLogSource.AGENT,
            text=text,
            turn_index=turn_index,
            provider=provider,
            status=status,
        )

    def _write_progress_locked(self, payload: bytes) -> None:
        """Keep the latest valid progress state. It is never written to a log."""
        # Progress is best effort: a bad frame or a failed write must not fail the node.
        with contextlib.suppress(OSError, ValueError):
            progress = NodeProgress.model_validate_json(payload)
            atomic_write_text(self._progress_path, progress.model_dump_json() + "\n")

    def process_fd1_segment(
        self,
        raw_segment: bytes,
        *,
        has_newline: bool,
        continued_source: CombinedLogSource | None,
    ) -> CombinedLogSource | None:
        """Demultiplex one FD 1 line or partial chunk; return updated ``continued_source``."""
        with self._lock:
            pos = 0
            n = len(raw_segment)
            if continued_source is not None:
                m = _MUX_FRAME_RE.search(raw_segment)
                if m is None:
                    unescaped = raw_segment.replace(
                        _MUX_ESCAPE_ENCODED_BYTES, _MUX_ESCAPE_RAW_BYTES
                    )
                    self._write_stream_locked(continued_source, unescaped, has_newline=has_newline)
                    return None if has_newline else continued_source
                if m.start() > 0:
                    head = raw_segment[: m.start()].replace(
                        _MUX_ESCAPE_ENCODED_BYTES, _MUX_ESCAPE_RAW_BYTES
                    )
                    self._write_stream_locked(continued_source, head, has_newline=True)
                pos = m.start()

            while True:
                m = _MUX_FRAME_RE.search(raw_segment, pos)
                if m is None:
                    tail = raw_segment[pos:]
                    if tail or (pos == 0 and has_newline):
                        self._write_stream_locked(
                            CombinedLogSource.STDOUT, tail, has_newline=has_newline
                        )
                    return None

                if m.start() > pos:
                    prefix = raw_segment[pos : m.start()]
                    self._write_stream_locked(CombinedLogSource.STDOUT, prefix, has_newline=True)

                tag = m.group(1)
                next_m = _MUX_FRAME_RE.search(raw_segment, m.end())
                frame_end = next_m.start() if next_m is not None else n
                is_last = next_m is None
                frame_has_nl = has_newline if is_last else True
                raw_payload = raw_segment[m.end() : frame_end]
                if frame_has_nl and raw_payload.endswith(b"\r"):
                    raw_payload = raw_payload[:-1]
                payload = raw_payload.replace(_MUX_ESCAPE_ENCODED_BYTES, _MUX_ESCAPE_RAW_BYTES)

                if tag in (b"agent", b"progress"):
                    if tag == b"agent":
                        self._write_agent_frame_locked(payload)
                    else:
                        self._write_progress_locked(payload)
                    if is_last:
                        return None
                else:
                    src = CombinedLogSource.STDOUT if tag == b"stdout" else CombinedLogSource.STDERR
                    self._write_stream_locked(src, payload, has_newline=frame_has_nl)
                    if is_last:
                        return None if has_newline else src
                pos = frame_end

    def process_fd2_segment(self, raw_segment: bytes, *, has_newline: bool) -> None:
        """Write one unframed FD 2 line or partial chunk to ``stderr.log`` and ``combined.jsonl``."""
        with self._lock:
            self._write_stream_locked(
                CombinedLogSource.STDERR, raw_segment, has_newline=has_newline
            )

    def flush(self) -> None:
        with self._lock:
            self._stdout_handle.flush()
            self._stderr_handle.flush()
            self._combined_handle.flush()

    def close(self) -> None:
        with self._lock:
            for handle in (self._stdout_handle, self._stderr_handle, self._combined_handle):
                with contextlib.suppress(OSError):
                    handle.flush()
                with contextlib.suppress(OSError):
                    handle.close()


async def _pump_fd1(reader: asyncio.StreamReader | None, writer: _NodeLogWriter) -> None:
    if reader is None:
        return
    buf = bytearray()
    continued_source: CombinedLogSource | None = None
    while True:
        chunk = await reader.read(_PIPE_READ_CHUNK_BYTES)
        if not chunk:
            break
        buf.extend(chunk)
        flushed = False
        while True:
            nl_idx = buf.find(b"\n")
            if nl_idx == -1:
                break
            line_bytes = bytes(buf[:nl_idx])
            del buf[: nl_idx + 1]
            continued_source = writer.process_fd1_segment(
                line_bytes,
                has_newline=True,
                continued_source=continued_source,
            )
            flushed = True
        while len(buf) >= _MAX_PARTIAL_LINE_BYTES:
            cut = _safe_partial_cut(
                buf, _MAX_PARTIAL_LINE_BYTES, in_framed=continued_source is not None
            )
            if cut <= 0:
                break
            seg_bytes = bytes(buf[:cut])
            del buf[:cut]
            continued_source = writer.process_fd1_segment(
                seg_bytes,
                has_newline=False,
                continued_source=continued_source,
            )
            flushed = True
        if flushed:
            writer.flush()
    if buf:
        writer.process_fd1_segment(
            bytes(buf),
            has_newline=False,
            continued_source=continued_source,
        )
        buf.clear()
        writer.flush()


async def _pump_fd2(reader: asyncio.StreamReader | None, writer: _NodeLogWriter) -> None:
    if reader is None:
        return
    buf = bytearray()
    while True:
        chunk = await reader.read(_PIPE_READ_CHUNK_BYTES)
        if not chunk:
            break
        buf.extend(chunk)
        flushed = False
        while True:
            nl_idx = buf.find(b"\n")
            if nl_idx == -1:
                break
            line_bytes = bytes(buf[:nl_idx])
            del buf[: nl_idx + 1]
            writer.process_fd2_segment(line_bytes, has_newline=True)
            flushed = True
        while len(buf) >= _MAX_PARTIAL_LINE_BYTES:
            cut = _safe_partial_cut(buf, _MAX_PARTIAL_LINE_BYTES, in_framed=True)
            if cut <= 0:
                break
            seg_bytes = bytes(buf[:cut])
            del buf[:cut]
            writer.process_fd2_segment(seg_bytes, has_newline=False)
            flushed = True
        if flushed:
            writer.flush()
    if buf:
        writer.process_fd2_segment(bytes(buf), has_newline=False)
        buf.clear()
        writer.flush()


def _extract_stderr_error(stderr_path: Path) -> str | None:
    if not stderr_path.is_file():
        return None
    try:
        text = stderr_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines):
        if not line.startswith("--- attempt "):
            return line
    return None


class LocalExecutor:
    """Executes node attempts locally in isolated ``uv`` environments (PROTOCOL.md section 5)."""

    def __init__(
        self,
        workspace_root: Path | None = None,
        *,
        pack_dirs: Sequence[Path] | None = None,
        env_passthrough: Sequence[str] | None = None,
        extra_env: Mapping[str, str] | None = None,
    ) -> None:
        self.workspace_root = (workspace_root or Path.cwd()).resolve()
        config = load_workspace_config(self.workspace_root)
        if pack_dirs is not None:
            self.pack_dirs: list[Path] | None = [p.resolve() for p in pack_dirs]
        elif config.packs:
            self.pack_dirs = list(config.packs)
        else:
            self.pack_dirs = None
        if env_passthrough is not None:
            self.env_passthrough: list[str] | None = list(env_passthrough)
        elif config.env_passthrough is not None:
            self.env_passthrough = list(config.env_passthrough)
        else:
            self.env_passthrough = None
        self.extra_env: dict[str, str] = dict(extra_env) if extra_env else {}
        self._env_locks: dict[Path, asyncio.Lock] = {}

    def resolve_pack_dir(self, pack_name: str) -> Path | None:
        """Locate the directory containing ``pyproject.toml`` for ``pack_name``."""
        discovered = discover_packs(self.workspace_root, custom_pack_dirs=self.pack_dirs)
        return discovered.get(pack_name)

    def _build_child_env(self, env_dir: Path) -> dict[str, str]:
        return build_child_environment(
            self.workspace_root,
            env_dir,
            env_passthrough=self.env_passthrough,
            extra_env=self.extra_env,
        )

    def _build_direct_child_env(self, pack_dir: Path) -> dict[str, str]:
        """Build child env for stdlib-only built-in packs run directly via ``sys.executable``."""
        child_env = build_child_environment(
            self.workspace_root,
            env_dir=None,
            env_passthrough=self.env_passthrough,
            extra_env=self.extra_env,
        )
        src_root = pack_dir / "src" if (pack_dir / "src").is_dir() else pack_dir
        existing_pypath = child_env.get("PYTHONPATH", "")
        child_env["PYTHONPATH"] = (
            f"{src_root}{os.pathsep}{existing_pypath}" if existing_pypath else str(src_root)
        )
        child_env["PYTHONDONTWRITEBYTECODE"] = "1"
        return child_env

    @staticmethod
    def _build_harness_cmd(
        pack_dir: Path,
        harness_op: str,
        node_dir: Path,
        *,
        direct_python: bool,
    ) -> list[str]:
        if direct_python:
            return [
                sys.executable,
                "-B",
                "-m",
                "plynx_sdk.harness",
                "--op",
                harness_op,
                "--dir",
                str(node_dir),
            ]
        cmd: list[str] = ["uv", "run"]
        if _has_lockfile(pack_dir):
            cmd.append("--frozen")
        cmd.extend(
            [
                "--no-dev",
                "--project",
                str(pack_dir),
                "python",
                "-m",
                "plynx_sdk.harness",
                "--op",
                harness_op,
                "--dir",
                str(node_dir),
            ]
        )
        return cmd

    def _add_pack_tools(
        self, pack_name: str, workdir: Path, cmd: list[str], child_env: dict[str, str]
    ) -> None:
        tools_dir = self.workspace_root / ".plynx" / "tools" / pack_name / "bin"
        if not tools_dir.is_dir():
            return

        # On POSIX the launcher is resolved using the child's PATH and working directory.
        # Keep pack commands from shadowing uv itself. On Windows the launcher uses the parent PATH.
        if cmd[0] == "uv" and os.name != "nt":
            launcher_path = os.pathsep.join(
                str(workdir / path) for path in os.get_exec_path(child_env)
            )
            uv = shutil.which("uv", path=launcher_path)
            if uv is None:
                raise FileNotFoundError("uv executable not found on PATH")
            cmd[0] = uv

        inherited_path = child_env.get("PATH", os.defpath)
        child_env["PATH"] = (
            f"{tools_dir}{os.pathsep}{inherited_path}" if inherited_path else str(tools_dir)
        )

    def _get_env_lock(self, env_dir: Path) -> asyncio.Lock:
        lock = self._env_locks.get(env_dir)
        if lock is None:
            lock = asyncio.Lock()
            self._env_locks[env_dir] = lock
        return lock

    async def _resolve_child_env(
        self, pack_name: str, pack_dir: Path
    ) -> tuple[bool, Path | None, dict[str, str]]:
        """Resolve child environment settings and return (direct_python, env_dir, child_env)."""
        direct_python = is_direct_builtin_pack(pack_dir)
        env_dir: Path | None = None
        if direct_python:
            child_env = self._build_direct_child_env(pack_dir)
        else:
            env_hash = await asyncio.to_thread(_compute_env_hash, pack_dir)
            env_dir = (
                self.workspace_root / ".plynx" / "envs" / f"{pack_name}-{env_hash}"
            ).resolve()
            child_env = self._build_child_env(env_dir)
        ws_cfg = await asyncio.to_thread(load_workspace_config, self.workspace_root)
        if ws_cfg.agent_custom_command and "PLYNX_AGENT_CUSTOM_COMMAND" not in child_env:
            child_env["PLYNX_AGENT_CUSTOM_COMMAND"] = ws_cfg.agent_custom_command
        if (
            ws_cfg.agent_provider != AgentProvider.DEFAULT
            and "PLYNX_AGENT_PROVIDER" not in child_env
        ):
            child_env["PLYNX_AGENT_PROVIDER"] = ws_cfg.agent_provider.value
        if ws_cfg.agent_model and "PLYNX_AGENT_MODEL" not in child_env:
            child_env["PLYNX_AGENT_MODEL"] = ws_cfg.agent_model
        # A PLynx process started by a node inherits that node's values.
        for name in (AGENT_OWN_CONFIG_ENV, ITEMS_DIR_ENV, ITEMS_CONTEXT_ENV):
            child_env.pop(name, None)
        return direct_python, env_dir, child_env

    async def _ensure_environment(
        self,
        request: ExecutionRequest,
        pack_dir: Path,
        env_dir: Path,
        child_env: Mapping[str, str],
    ) -> tuple[bool, str | None]:
        """Build ``env_dir`` on first use with cross-process locking and atomic readiness."""
        if _is_env_ready(env_dir):
            return True, None

        lock = self._get_env_lock(env_dir)
        async with lock:
            if _is_env_ready(env_dir):
                return True, None
            if request.cancel_event is not None and request.cancel_event.is_set():
                return False, "canceled"

            lock_path = env_dir.parent / f".{env_dir.name}.lock"
            file_lock = await asyncio.to_thread(_acquire_env_file_lock, lock_path)
            try:
                if _is_env_ready(env_dir):
                    return True, None
                if request.cancel_event is not None and request.cancel_event.is_set():
                    return False, "canceled"

                # Remove any partial/interrupted environment left without the ready sentinel.
                if env_dir.exists():
                    await asyncio.to_thread(safe_rmtree, env_dir)

                await request.notify_status(NodeStatus.BUILDING_ENVIRONMENT)
                await asyncio.to_thread(env_dir.parent.mkdir, parents=True, exist_ok=True)

                cmd = ["uv", "sync", "--no-dev", "--project", str(pack_dir)]
                if _has_lockfile(pack_dir):
                    cmd.insert(2, "--frozen")

                proc = await spawn_async_process_group(
                    cmd,
                    cwd=pack_dir,
                    env=child_env,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                comm_task: asyncio.Task[tuple[bytes, bytes]] = asyncio.create_task(
                    proc.communicate()
                )
                try:
                    if request.cancel_event is None:
                        _, stderr_bytes = await comm_task
                    else:
                        cancel_task: asyncio.Task[bool] = asyncio.create_task(
                            request.cancel_event.wait()
                        )
                        done, _ = await asyncio.wait(
                            {comm_task, cancel_task},
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        if cancel_task in done and comm_task not in done:
                            kill_process_group(proc.pid)
                            await comm_task
                            if env_dir.exists():
                                await asyncio.to_thread(safe_rmtree, env_dir)
                            return False, "canceled"
                        if not cancel_task.done():
                            cancel_task.cancel()
                        _, stderr_bytes = await comm_task
                except BaseException:
                    if not comm_task.done():
                        kill_process_group(proc.pid)
                        with contextlib.suppress(BaseException):
                            await comm_task
                    if env_dir.exists():
                        await asyncio.to_thread(safe_rmtree, env_dir)
                    raise

                if proc.returncode != 0:
                    if env_dir.exists():
                        await asyncio.to_thread(safe_rmtree, env_dir)
                    err_msg = stderr_bytes.decode("utf-8", errors="replace").strip()
                    return False, f"Failed to build environment for {pack_dir.name}: {err_msg}"

                await asyncio.to_thread(
                    atomic_write_text,
                    env_dir / ENV_READY_SENTINEL,
                    "ready\n",
                )
                return True, None
            finally:
                await asyncio.to_thread(_release_env_file_lock, file_lock)

    async def run(self, request: ExecutionRequest) -> NodeResult:
        """Execute ``request`` via ``uv run`` and map its exit code per PROTOCOL.md section 5."""
        started_at = time.time()
        node_dir = request.node_dir.resolve()
        workdir = node_dir / "workdir"
        await asyncio.to_thread(workdir.mkdir, parents=True, exist_ok=True)

        # Remove stale manifest files from any earlier attempt on this node directory.
        for stale_name in (
            "outputs.json",
            "checkpoint.json",
            "graph_patch.json",
            PROGRESS_FILENAME,
        ):
            stale_path = node_dir / stale_name
            if stale_path.is_file():
                await asyncio.to_thread(stale_path.unlink)
        if (node_dir / ITEMS_FILENAME).is_file():
            await asyncio.to_thread(_unlink_saved_files, workdir)

        await asyncio.to_thread(
            atomic_write_text,
            node_dir / "inputs.json",
            request.inputs.to_json(),
        )

        logs_dir = _resolve_logs_dir(node_dir)
        stdout_path, stderr_path, combined_path, last_seq = await asyncio.to_thread(
            _prepare_log_files,
            logs_dir,
            request.node_id,
            request.attempt,
        )

        try:
            pack_name, harness_op = _parse_op_spec(request.op)
        except ValueError as exc:
            await request.notify_status(NodeStatus.RUNNING)
            return NodeResult(
                status=NodeStatus.FAILED,
                exit_code=2,
                started_at=started_at,
                finished_at=time.time(),
                error=str(exc),
            )

        pack_dir = self.resolve_pack_dir(pack_name)
        if pack_dir is None:
            await request.notify_status(NodeStatus.RUNNING)
            msg = f"Pack {pack_name!r} not found for op {request.op!r}"
            await asyncio.to_thread(
                self._append_stderr_line,
                stderr_path,
                msg,
                logs_dir=logs_dir,
                node_id=request.node_id,
            )
            return NodeResult(
                status=NodeStatus.FAILED,
                exit_code=2,
                started_at=started_at,
                finished_at=time.time(),
                error=msg,
            )

        direct_python, env_dir, child_env = await self._resolve_child_env(pack_name, pack_dir)
        ok_env, env_err = True, None
        if env_dir is not None:
            ok_env, env_err = await self._ensure_environment(request, pack_dir, env_dir, child_env)
        # Also after a failed build: a fresh start empties the items on the first attempt only.
        items_env = await request.items_env() if request.items_env is not None else None
        if not ok_env:
            if request.cancel_event is not None and request.cancel_event.is_set():
                return NodeResult(
                    status=NodeStatus.CANCELED,
                    exit_code=-9,
                    started_at=started_at,
                    finished_at=time.time(),
                    error="canceled",
                )
            await request.notify_status(NodeStatus.RUNNING)
            if env_err:
                await asyncio.to_thread(
                    self._append_stderr_line,
                    stderr_path,
                    env_err,
                    logs_dir=logs_dir,
                    node_id=request.node_id,
                )
            return NodeResult(
                status=NodeStatus.FAILED,
                exit_code=2,
                started_at=started_at,
                finished_at=time.time(),
                error=env_err or "Environment build failed",
            )

        if request.cancel_event is not None and request.cancel_event.is_set():
            return NodeResult(
                status=NodeStatus.CANCELED,
                exit_code=-9,
                started_at=started_at,
                finished_at=time.time(),
                error="canceled",
            )

        child_env["PYTHONUNBUFFERED"] = "1"
        child_env[LOG_MUX_ENV] = "1"
        child_env[PROGRESS_ENV] = "1"
        if request.agent_own_config is not None:
            child_env[AGENT_OWN_CONFIG_ENV] = json.dumps(dict(request.agent_own_config))
        if items_env is not None:
            child_env.update(items_env)

        started_at = time.time()
        await request.notify_status(NodeStatus.RUNNING)

        cmd = self._build_harness_cmd(
            pack_dir,
            harness_op,
            node_dir,
            direct_python=direct_python,
        )
        self._add_pack_tools(pack_name, workdir, cmd, child_env)

        writer = _NodeLogWriter(
            stdout_path,
            stderr_path,
            combined_path,
            start_seq=last_seq,
            progress_path=node_dir / PROGRESS_FILENAME,
        )
        stdout_task: asyncio.Task[None] | None = None
        stderr_task: asyncio.Task[None] | None = None
        try:
            proc = await spawn_async_process_group(
                cmd,
                cwd=workdir,
                env=child_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout_task = asyncio.create_task(_pump_fd1(proc.stdout, writer))
            stderr_task = asyncio.create_task(_pump_fd2(proc.stderr, writer))
            exit_code, killed_by_engine, kill_reason = await self._wait_for_process(
                proc,
                timeout=request.timeout,
                cancel_event=request.cancel_event,
            )
            if killed_by_engine:
                try:
                    await asyncio.wait_for(
                        asyncio.gather(stdout_task, stderr_task),
                        timeout=5.0,
                    )
                except TimeoutError:
                    for pump_task in (stdout_task, stderr_task):
                        if not pump_task.done():
                            pump_task.cancel()
                    await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)
            else:
                await asyncio.gather(stdout_task, stderr_task)
        except BaseException:
            for pending_task in (stdout_task, stderr_task):
                if pending_task is not None and not pending_task.done():
                    pending_task.cancel()
            active_pumps = [t for t in (stdout_task, stderr_task) if t is not None]
            if active_pumps:
                await asyncio.gather(*active_pumps, return_exceptions=True)
            raise
        finally:
            writer.close()

        finished_at = time.time()
        if finished_at < started_at:
            finished_at = started_at

        if killed_by_engine:
            return NodeResult(
                status=NodeStatus.CANCELED,
                exit_code=exit_code,
                started_at=started_at,
                finished_at=finished_at,
                error=kill_reason,
            )

        return await asyncio.to_thread(
            self._interpret_exit,
            exit_code,
            node_dir=node_dir,
            stderr_path=stderr_path,
            started_at=started_at,
            finished_at=finished_at,
        )

    @staticmethod
    def _append_stderr_line(
        stderr_path: Path,
        message: str,
        *,
        logs_dir: Path | None = None,
        node_id: str | None = None,
    ) -> None:
        if logs_dir is not None and node_id is not None:
            append_node_log_line(logs_dir, node_id, CombinedLogSource.STDERR, message)
            return
        with stderr_path.open("ab") as handle:
            handle.write((message.rstrip("\n") + "\n").encode("utf-8"))

    async def _wait_for_process(
        self,
        proc: asyncio.subprocess.Process,
        *,
        timeout: float | None,
        cancel_event: asyncio.Event | None,
    ) -> tuple[int, bool, str | None]:
        if cancel_event is not None and cancel_event.is_set():
            kill_process_group(proc.pid)
            rc = await proc.wait()
            return rc, True, "canceled"

        wait_task: asyncio.Task[int] = asyncio.create_task(proc.wait())
        cancel_task: asyncio.Task[bool] | None = (
            asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None
        )
        tasks: set[asyncio.Task[object]] = {wait_task}
        if cancel_task is not None:
            tasks.add(cancel_task)

        try:
            done, _ = await asyncio.wait(
                tasks,
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if wait_task in done:
                return wait_task.result(), False, None

            if cancel_task is not None and cancel_task in done:
                kill_process_group(proc.pid)
                rc = await wait_task
                return rc, True, "canceled"

            # Timed out
            kill_process_group(proc.pid)
            rc = await wait_task
            return rc, True, f"timeout after {timeout}s"
        except asyncio.CancelledError:
            kill_process_group(proc.pid)
            await wait_task
            raise
        finally:
            if cancel_task is not None and not cancel_task.done():
                cancel_task.cancel()
            if not wait_task.done():
                wait_task.cancel()

    @staticmethod
    def _interpret_exit(
        exit_code: int,
        *,
        node_dir: Path,
        stderr_path: Path,
        started_at: float,
        finished_at: float,
    ) -> NodeResult:
        if exit_code == 0:
            outputs_path = node_dir / "outputs.json"
            if not outputs_path.is_file():
                return NodeResult(
                    status=NodeStatus.FAILED,
                    exit_code=0,
                    started_at=started_at,
                    finished_at=finished_at,
                    error="protocol error: exit 0 without outputs.json",
                )
            try:
                outputs_manifest = OutputsManifest.from_json(outputs_path.read_bytes())
            except (ProtocolError, OSError) as exc:
                return NodeResult(
                    status=NodeStatus.FAILED,
                    exit_code=0,
                    started_at=started_at,
                    finished_at=finished_at,
                    error=f"protocol error: invalid outputs.json: {exc}",
                )
            return NodeResult(
                status=NodeStatus.SUCCESS,
                exit_code=0,
                started_at=outputs_manifest.started_at,
                finished_at=outputs_manifest.finished_at,
                outputs=outputs_manifest,
            )

        if exit_code == 10:
            checkpoint_path = node_dir / "checkpoint.json"
            if not checkpoint_path.is_file():
                return NodeResult(
                    status=NodeStatus.FAILED,
                    exit_code=10,
                    started_at=started_at,
                    finished_at=finished_at,
                    error="protocol error: exit 10 without checkpoint.json",
                )
            try:
                cp_manifest = CheckpointManifest.from_json(checkpoint_path.read_bytes())
            except (ProtocolError, OSError) as exc:
                return NodeResult(
                    status=NodeStatus.FAILED,
                    exit_code=10,
                    started_at=started_at,
                    finished_at=finished_at,
                    error=f"protocol error: invalid checkpoint.json: {exc}",
                )
            return NodeResult(
                status=NodeStatus.WAITING_FOR_USER,
                exit_code=10,
                started_at=started_at,
                finished_at=finished_at,
                checkpoint=cp_manifest,
            )

        stderr_err = _extract_stderr_error(stderr_path)
        if exit_code == 1:
            err_msg = stderr_err or "op raised an exception (exit 1)"
        elif exit_code == 2:
            err_msg = stderr_err or "protocol error (exit 2)"
        else:
            err_msg = stderr_err or f"process failed with exit code {exit_code}"

        return NodeResult(
            status=NodeStatus.FAILED,
            exit_code=exit_code,
            started_at=started_at,
            finished_at=finished_at,
            error=err_msg,
        )

    async def run_in_scratch(
        self,
        node_dir: Path,
        op: str,
        *,
        cancel_event: asyncio.Event | None = None,
        on_stdout: Callable[[str], None] | None = None,
        on_stderr: Callable[[str], None] | None = None,
    ) -> int:
        """Re-run a node attempt from ``node_dir`` in a scratch copy without touching SQLite.

        Streams child stdout/stderr via ``on_stdout``/``on_stderr`` and returns a CLI exit code
        (0 success, 1 failure/protocol error, 2 checkpoint, 130 canceled).
        """
        src_dir = node_dir.resolve()
        inputs_json_src = src_dir / "inputs.json"
        if not inputs_json_src.is_file():
            if on_stderr is not None:
                on_stderr(f"error: inputs.json not found in {src_dir}\n")
            return 1

        try:
            pack_name, harness_op = _parse_op_spec(op)
        except ValueError as exc:
            if on_stderr is not None:
                on_stderr(f"error: {exc}\n")
            return 1

        pack_dir = self.resolve_pack_dir(pack_name)
        if pack_dir is None:
            if on_stderr is not None:
                on_stderr(f"error: Pack {pack_name!r} not found for op {op!r}\n")
            return 1

        direct_python, env_dir, child_env = await self._resolve_child_env(pack_name, pack_dir)
        child_env.pop(LOG_MUX_ENV, None)
        child_env.pop(PROGRESS_ENV, None)

        scratch_dir = Path(
            await asyncio.to_thread(
                tempfile.mkdtemp,
                prefix=f"plynx-run-node-{src_dir.name}-",
            )
        )
        try:
            scratch_workdir = scratch_dir / "workdir"
            await asyncio.to_thread(scratch_workdir.mkdir, parents=True, exist_ok=True)
            await asyncio.to_thread(shutil.copy2, inputs_json_src, scratch_dir / "inputs.json")
            stage_ctx_src = src_dir / "stage_context.json"
            if stage_ctx_src.is_file():
                await asyncio.to_thread(
                    shutil.copy2, stage_ctx_src, scratch_dir / "stage_context.json"
                )
            src_inputs_dir = src_dir / "inputs"
            if src_inputs_dir.is_dir():
                await asyncio.to_thread(
                    shutil.copytree,
                    src_inputs_dir,
                    scratch_dir / "inputs",
                )

            # Ensure the pack environment exists before running the harness (for uv-managed packs).
            if env_dir is not None and not _is_env_ready(env_dir):
                from plynx_sdk.protocol import InputsManifest

                dummy_req = ExecutionRequest(
                    run_id="scratch",
                    node_id=src_dir.name,
                    op=op,
                    attempt=1,
                    node_dir=scratch_dir,
                    inputs=InputsManifest(),
                    cancel_event=cancel_event,
                )
                ok_env, env_err = await self._ensure_environment(
                    dummy_req,
                    pack_dir,
                    env_dir,
                    child_env,
                )
                if not ok_env:
                    if cancel_event is not None and cancel_event.is_set():
                        return 130
                    if on_stderr is not None and env_err:
                        on_stderr(env_err + "\n")
                    return 1

            cmd = self._build_harness_cmd(
                pack_dir,
                harness_op,
                scratch_dir,
                direct_python=direct_python,
            )
            self._add_pack_tools(pack_name, scratch_workdir, cmd, child_env)

            proc = await spawn_async_process_group(
                cmd,
                cwd=scratch_workdir,
                env=child_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            async def _pump(
                reader: asyncio.StreamReader | None,
                sink: Callable[[str], None] | None,
            ) -> None:
                if reader is None:
                    return
                while True:
                    chunk = await reader.read(4096)
                    if not chunk:
                        break
                    if sink is not None:
                        sink(chunk.decode("utf-8", errors="replace"))

            stdout_task = asyncio.create_task(_pump(proc.stdout, on_stdout))
            stderr_task = asyncio.create_task(_pump(proc.stderr, on_stderr))
            exit_code, killed_by_engine, _ = await self._wait_for_process(
                proc,
                timeout=None,
                cancel_event=cancel_event,
            )
            await asyncio.gather(stdout_task, stderr_task, return_exceptions=True)

            if killed_by_engine:
                return 130
            if exit_code == 0:
                outputs_path = scratch_dir / "outputs.json"
                if not outputs_path.is_file():
                    if on_stderr is not None:
                        on_stderr("error: protocol error: exit 0 without outputs.json\n")
                    return 1
                try:
                    OutputsManifest.from_json(outputs_path.read_bytes())
                except (ProtocolError, OSError) as exc:
                    if on_stderr is not None:
                        on_stderr(f"error: protocol error: invalid outputs.json: {exc}\n")
                    return 1
                return 0
            if exit_code == 10:
                cp_path = scratch_dir / "checkpoint.json"
                if cp_path.is_file():
                    with contextlib.suppress(ProtocolError, OSError):
                        cp = CheckpointManifest.from_json(cp_path.read_bytes())
                        if on_stdout is not None:
                            on_stdout(
                                f"\n[checkpoint {cp.checkpoint_id}] {cp.display_question()}\n"
                            )
                return 2
            return 1
        finally:
            await asyncio.to_thread(safe_rmtree, scratch_dir)


__all__ = ["LocalExecutor"]
