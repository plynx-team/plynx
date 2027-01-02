"""Thread-safe ``PLYNX_LOG_MUX=1`` stdio framing for child harness processes.

Standard library only. Kept in its own module (never executed as ``__main__``)
so ``python -m plynx_sdk.harness`` and ``plynx_sdk.agent`` share one active mux instance.
"""

from __future__ import annotations

import json
import os
import sys
import threading
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager, suppress
from typing import Any

from plynx_sdk.protocol import (
    LOG_MUX_ENV,
    LOG_MUX_ESCAPE_ENCODED,
    LOG_MUX_ESCAPE_RAW,
    LOG_MUX_PREFIX,
    PROGRESS_FRAME_HEADER,
    CombinedLogSource,
)

_MUX_MAX_PENDING_CHARS = 256 * 1024
# The one lock for output, shared with ``progress.py``. The garbage collector can close an abandoned
# progress loop at any allocation, also while its thread writes output. A second lock could then be
# taken in the opposite order and block both threads. Reentrant for the same reason.
OUTPUT_LOCK = threading.RLock()
_ACTIVE_LOG_MUX: _LogMuxController | None = None


def _escape_mux_payload(text: str) -> str:
    return text.replace(LOG_MUX_ESCAPE_RAW, LOG_MUX_ESCAPE_ENCODED)


class _MuxBinaryBuffer:
    """Binary ``.buffer`` facade delegating writes to a ``_MuxTextStream``."""

    def __init__(self, text_stream: _MuxTextStream) -> None:
        self._text_stream = text_stream

    def write(self, data: bytes | bytearray | memoryview) -> int:
        raw = bytes(data)
        self._text_stream.write(raw.decode("utf-8", errors="replace"))
        return len(raw)

    def writelines(self, lines: Iterable[bytes | bytearray | memoryview]) -> None:
        for chunk in lines:
            self.write(chunk)

    def flush(self) -> None:
        self._text_stream.flush()

    def fileno(self) -> int:
        return self._text_stream.fileno()

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    @property
    def closed(self) -> bool:
        return self._text_stream.closed


class _MuxTextStream:
    """Thread-safe line-buffering stream framing writes onto raw FD 1."""

    encoding: str = "utf-8"
    errors: str = "replace"

    def __init__(
        self,
        controller: _LogMuxController,
        source: CombinedLogSource,
        orig_stream: Any,
    ) -> None:
        self._controller = controller
        self._source = source
        self._orig_stream = orig_stream
        self._pending = ""
        self.name: str = str(getattr(orig_stream, "name", f"<{source.value}>"))
        self.closed: bool = False
        self.buffer = _MuxBinaryBuffer(self)

    def write(self, text: str) -> int:
        if not isinstance(text, str):
            raise TypeError(f"write() argument must be str, not {type(text).__name__}")
        if not text:
            return 0
        with self._controller.lock:
            self._pending += text
            while "\n" in self._pending:
                line, self._pending = self._pending.split("\n", 1)
                if line.endswith("\r"):
                    line = line[:-1]
                self._controller.emit_line_locked(self._source, line)
            while len(self._pending) >= _MUX_MAX_PENDING_CHARS:
                chunk = self._pending[:_MUX_MAX_PENDING_CHARS]
                self._pending = self._pending[_MUX_MAX_PENDING_CHARS:]
                self._controller.emit_line_locked(self._source, chunk)
        return len(text)

    def writelines(self, lines: Iterable[str]) -> None:
        for line in lines:
            self.write(line)

    def flush_pending_locked(self) -> None:
        if not self._pending:
            return
        pending = self._pending
        self._pending = ""
        if pending.endswith("\r"):
            pending = pending[:-1]
        self._controller.emit_line_locked(self._source, pending)

    def flush(self) -> None:
        with self._controller.lock:
            self.flush_pending_locked()
            self._controller.flush_sink_locked()

    def fileno(self) -> int:
        with self._controller.lock:
            self._controller.flush_all_locked()
        return int(self._orig_stream.fileno())

    def isatty(self) -> bool:
        return False

    def writable(self) -> bool:
        return True

    def readable(self) -> bool:
        return False

    def seekable(self) -> bool:
        return False

    def close(self) -> None:
        self.flush()


class _LogMuxController:
    """Synchronizes framed stdout/stderr/agent writes onto the original FD 1 sink."""

    def __init__(self, orig_stdout: Any, orig_stderr: Any) -> None:
        self.lock = OUTPUT_LOCK
        for stream in (orig_stdout, orig_stderr):
            flush_fn = getattr(stream, "flush", None)
            if callable(flush_fn):
                with suppress(OSError):
                    flush_fn()
        raw_buffer = getattr(orig_stdout, "buffer", None)
        if raw_buffer is not None and callable(getattr(raw_buffer, "write", None)):
            self._binary_sink: Any | None = raw_buffer
            self._text_sink: Any | None = None
        else:
            self._binary_sink = None
            self._text_sink = orig_stdout
        self.stdout_stream = _MuxTextStream(self, CombinedLogSource.STDOUT, orig_stdout)
        self.stderr_stream = _MuxTextStream(self, CombinedLogSource.STDERR, orig_stderr)

    def emit_line_locked(self, source: CombinedLogSource, payload: str) -> None:
        self._write_frame_locked(f"{LOG_MUX_PREFIX}{source.value}:", payload)

    def _write_frame_locked(self, header: str, payload: str) -> None:
        framed = f"{header}{_escape_mux_payload(payload)}\n"
        if self._binary_sink is not None:
            self._binary_sink.write(framed.encode("utf-8", errors="replace"))
            self._binary_sink.flush()
        elif self._text_sink is not None:
            self._text_sink.write(framed)
            self._text_sink.flush()

    def flush_sink_locked(self) -> None:
        sink = self._binary_sink if self._binary_sink is not None else self._text_sink
        flush_fn = getattr(sink, "flush", None)
        if callable(flush_fn):
            flush_fn()

    def flush_all_locked(self) -> None:
        self.stdout_stream.flush_pending_locked()
        self.stderr_stream.flush_pending_locked()
        self.flush_sink_locked()

    def emit_agent_turn(self, payload: Mapping[str, Any]) -> None:
        raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self.lock:
            self.flush_all_locked()
            self.emit_line_locked(CombinedLogSource.AGENT, raw_json)

    def emit_progress(self, payload: Mapping[str, Any]) -> None:
        """Frame a progress state. Unfinished stdout and stderr lines stay buffered."""
        raw_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        with self.lock:
            self._write_frame_locked(PROGRESS_FRAME_HEADER, raw_json)


def emit_mux_agent_turn(payload: Mapping[str, Any]) -> bool:
    """Emit a framed ``agent`` turn summary when ``PLYNX_LOG_MUX=1`` is active."""
    with OUTPUT_LOCK:
        controller = _ACTIVE_LOG_MUX
    if controller is None:
        return False
    controller.emit_agent_turn(payload)
    return True


def emit_mux_progress(payload: Mapping[str, Any]) -> bool:
    """Emit a framed ``progress`` state when ``PLYNX_LOG_MUX=1`` is active."""
    with OUTPUT_LOCK:
        controller = _ACTIVE_LOG_MUX
    if controller is None:
        return False
    controller.emit_progress(payload)
    return True


def emit_mux_stdout_line(line: str) -> bool:
    """Write one whole framed ``stdout`` line when ``PLYNX_LOG_MUX=1`` is active."""
    with OUTPUT_LOCK:
        controller = _ACTIVE_LOG_MUX
    if controller is None:
        return False
    with controller.lock:
        controller.emit_line_locked(CombinedLogSource.STDOUT, line)
    return True


@contextmanager
def log_mux_context() -> Iterator[None]:
    """Install thread-safe framed stdout/stderr wrappers when ``PLYNX_LOG_MUX=1``."""
    global _ACTIVE_LOG_MUX
    if os.environ.get(LOG_MUX_ENV) != "1":
        yield
        return

    orig_stdout = sys.stdout
    orig_stderr = sys.stderr
    controller = _LogMuxController(orig_stdout, orig_stderr)
    with OUTPUT_LOCK:
        prev_mux = _ACTIVE_LOG_MUX
        _ACTIVE_LOG_MUX = controller
    sys.stdout = controller.stdout_stream
    sys.stderr = controller.stderr_stream
    try:
        yield
    finally:
        with controller.lock:
            controller.flush_all_locked()
        sys.stdout = orig_stdout
        sys.stderr = orig_stderr
        with OUTPUT_LOCK:
            _ACTIVE_LOG_MUX = prev_mux
