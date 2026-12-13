"""Per-attempt run titles for SDK operations."""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

MAX_RUN_TITLE_LEN = 120


@dataclass
class _TitleState:
    title: str | None = None


_CURRENT_TITLE: ContextVar[_TitleState | None] = ContextVar("_plynx_run_title", default=None)


@contextmanager
def title_context() -> Iterator[_TitleState]:
    """Collect the latest title requested during one operation attempt."""
    state = _TitleState()
    token = _CURRENT_TITLE.set(state)
    try:
        yield state
    finally:
        _CURRENT_TITLE.reset(token)


def current_run_title() -> str | None:
    state = _CURRENT_TITLE.get()
    return state.title if state is not None else None


def set_run_title(title: str) -> None:
    """Set the display title of the current run when this attempt succeeds or pauses."""
    if not isinstance(title, str):
        raise TypeError("run title must be a string")
    state = _CURRENT_TITLE.get()
    if state is None:
        return
    normalized = " ".join(title.split())
    if normalized:
        if len(normalized) > MAX_RUN_TITLE_LEN:
            normalized = normalized[: MAX_RUN_TITLE_LEN - 1].rstrip() + "…"
        state.title = normalized
