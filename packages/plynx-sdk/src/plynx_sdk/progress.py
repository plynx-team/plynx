"""``progress()``: report how far a long loop is, in the UI and the logs. Standard library only.

The API copies the shape of tqdm. All threads share one state. The oldest open bar is the reported
one, so nested loops show the outer bar. Updates are sent at most twice a second, and a timer sends a
waiting one while the next item runs.
"""

from __future__ import annotations

import math
import os
import sys
import threading
import time
import weakref
from collections.abc import Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Generic, TypeVar, overload

from plynx_sdk.log_mux import emit_mux_progress, emit_mux_stdout_line
from plynx_sdk.protocol import PROGRESS_ENV

_T = TypeVar("_T")

_SEND_INTERVAL = 0.5
_LOG_INTERVAL = 30.0
_MAX_TEXT_CHARS = 200

_clock = time.monotonic


@dataclass(eq=False)
class _State:
    """What one bar shows. It outlives the bar object until its last update is sent."""

    desc: str
    n: float
    total: float | None
    unit: str
    postfix: str
    started_at: float
    started: float
    logged: float | None = None
    closed: bool = False

    @property
    def full(self) -> bool:
        return self.total is not None and self.n >= self.total


# Reentrant: the garbage collector can close an abandoned loop while this thread holds the lock.
_lock = threading.RLock()
_open: list[tuple[weakref.ref[ProgressBar[Any]], _State]] = []
_waiting: _State | None = None
_timer: threading.Timer | None = None
_sent = -math.inf


def _text(value: object) -> str:
    return str(value).replace("\r", " ").replace("\n", " ")[:_MAX_TEXT_CHARS]


def _number(value: float) -> int | float:
    """A JSON number, also for the scalar types of numeric libraries."""
    number = float(value)
    return int(number) if number.is_integer() else number


def _duration(seconds: float) -> str:
    whole = int(seconds)
    if whole < 60:
        return f"{whole}s"
    if whole < 3600:
        return f"{whole // 60}m"
    return f"{whole // 3600}h {whole % 3600 // 60}m"


def _log_locked(state: _State) -> None:
    now = _clock()
    state.logged = now
    count = str(_number(state.n))
    if state.total is None:
        count = f"{count} {state.unit}"
    else:
        count = f"{count}/{_number(state.total)}"
        if state.total > 0 and math.isfinite(state.n):
            count = f"{count} ({int(state.n * 100 / state.total)}%)"
    line = f"{state.desc or 'Progress'}: {count}, {_duration(now - state.started)} elapsed"
    if state.postfix:
        line = f"{line}, {state.postfix}"
    # A closed stream must not replace the error that ended the loop.
    with suppress(OSError, ValueError):
        if not emit_mux_stdout_line(line):
            sys.stdout.write(line + "\n")
            sys.stdout.flush()


def _emit_frame_locked(state: _State) -> None:
    if os.environ.get(PROGRESS_ENV) != "1":
        return
    with suppress(OSError, ValueError):
        emit_mux_progress(
            {
                "desc": state.desc,
                "n": _number(state.n),
                "total": None if state.total is None else _number(state.total),
                "unit": state.unit,
                "postfix": state.postfix,
                "started_at": state.started_at,
                "updated_at": time.time(),
            }
        )


def _end_locked(state: _State) -> None:
    if state.closed:
        return
    state.closed = True
    if state.logged is not None:
        _log_locked(state)


def _reported_locked() -> _State | None:
    """The oldest open bar that is not full, so that a bar never closed does not hide later ones."""
    dropped = [state for ref, state in _open if ref() is None]
    if dropped:
        # Rebuilt, not edited: the garbage collector can close another bar at any point here.
        _open[:] = [entry for entry in _open if entry[1] not in dropped]
        for state in dropped:
            _end_locked(state)
    for _, state in _open:
        if not state.full:
            return state
    return _open[-1][1] if _open else None


def _send_locked(*, now_only: bool = False) -> None:
    """Send the waiting update, or start the timer that will."""
    global _waiting, _timer, _sent
    state = _waiting
    if state is None:
        return
    now = _clock()
    delay = _sent + _SEND_INTERVAL - now
    if delay > 0 and not now_only:
        if _timer is None:
            _timer = threading.Timer(delay, _on_timer)
            _timer.daemon = True
            _timer.start()
        return
    _waiting = None
    _sent = now
    _emit_frame_locked(state)
    if not state.closed and state.logged is not None and now - state.logged >= _LOG_INTERVAL:
        _log_locked(state)


def _on_timer() -> None:
    global _timer
    with _lock:
        if _timer is threading.current_thread():
            _timer = None
            _send_locked()


def _changed_locked(state: _State) -> None:
    global _waiting
    if state is not _reported_locked():
        return
    if state.logged is None:
        _log_locked(state)
    _waiting = state
    _send_locked()


def finish_progress() -> None:
    """End bars left open and send the last update. The harness calls this after the operation."""
    global _timer, _sent
    with _lock:
        if _timer is not None:
            _timer.cancel()
            _timer = None
        for _, state in list(_open):
            _end_locked(state)
        _open.clear()
        _send_locked(now_only=True)
        _sent = -math.inf


class ProgressBar(Generic[_T]):
    """One progress bar, created by ``progress()``. Its methods work from any thread."""

    def __init__(
        self,
        iterable: Iterable[_T] | None,
        desc: str,
        total: float | None,
        unit: str,
        initial: float,
    ) -> None:
        if total is None and iterable is not None:
            with suppress(TypeError):
                total = len(iterable)  # type: ignore[arg-type]
        if total is not None and not math.isfinite(total):
            total = None
        self._iterable = iterable
        self._state = _State(
            desc=_text(desc),
            n=initial,
            total=total,
            unit=_text(unit),
            postfix="",
            started_at=time.time(),
            started=_clock(),
        )
        with _lock:
            _open.append((weakref.ref(self), self._state))
            _changed_locked(self._state)

    def __iter__(self) -> Iterator[_T]:
        if self._iterable is None:
            raise TypeError("This progress bar has no iterable to loop over")
        try:
            for item in self._iterable:
                yield item
                self.update()
        finally:
            self.close()

    def __enter__(self) -> ProgressBar[_T]:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def update(self, n: float = 1) -> None:
        """Add ``n`` finished items."""
        state = self._state
        with _lock:
            if state.closed:
                return
            state.n += n
            # The timer will send the latest count, so a fast loop does no more work here.
            if state is _waiting and _timer is not None:
                return
            _changed_locked(state)

    def set_description(self, desc: str = "") -> None:
        """Replace the label."""
        with _lock:
            if not self._state.closed:
                self._state.desc = _text(desc)
                _changed_locked(self._state)

    def set_postfix(self, ordered_dict: Mapping[str, Any] | None = None, **kwargs: Any) -> None:
        """Show ``name=value`` details after the count."""
        values = dict(ordered_dict or {}) | kwargs
        postfix = ", ".join(
            f"{name}={value:.3g}" if isinstance(value, float) else f"{name}={value}"
            for name, value in values.items()
        )
        with _lock:
            if not self._state.closed:
                self._state.postfix = _text(postfix)
                _changed_locked(self._state)

    def close(self) -> None:
        """Stop at the current count. A closed bar ignores later updates."""
        with _lock:
            _open[:] = [entry for entry in _open if entry[1] is not self._state]
            _end_locked(self._state)


@overload
def progress(
    iterable: Iterable[_T],
    desc: str = "",
    total: float | None = None,
    unit: str = "it",
    initial: float = 0,
) -> ProgressBar[_T]: ...


@overload
def progress(
    iterable: None = None,
    desc: str = "",
    total: float | None = None,
    unit: str = "it",
    initial: float = 0,
) -> ProgressBar[Any]: ...


def progress(
    iterable: Iterable[Any] | None = None,
    desc: str = "",
    total: float | None = None,
    unit: str = "it",
    initial: float = 0,
) -> ProgressBar[Any]:
    """Report progress over ``iterable``, or through ``update()`` calls.

    ``total`` is read from ``len(iterable)`` when possible and is otherwise unknown. ``initial`` is
    the number of items already finished. Outside a PLynx run only log lines are written.
    """
    return ProgressBar(iterable, desc, total, unit, initial)
