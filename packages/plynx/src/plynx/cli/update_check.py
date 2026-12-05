"""Offline-safe, 24h-cached PyPI update notifier for ``plynx`` (stdlib only)."""

from __future__ import annotations

import contextlib
import http.client
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections.abc import Mapping
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Final

from plynx._files import atomic_write_text

UPDATE_CHECK_TTL_SECONDS: Final[float] = 86400.0
PYPI_JSON_URL: Final[str] = "https://pypi.org/pypi/plynx/json"
PYPI_TIMEOUT_SECONDS: Final[float] = 1.5

_VERSION_RE = re.compile(
    r"^v?(?P<release>\d+(?:\.\d+)*)"
    r"(?:[._-]?(?P<pre_tag>a|alpha|b|beta|rc|c|pre|preview|dev)(?P<pre_num>\d*))?"
    r"(?:[._-]?post(?P<post_num>\d+))?(?:\+[a-z0-9]+(?:[._-][a-z0-9]+)*)?$",
    re.IGNORECASE,
)

_PRE_STAGE_RANK: dict[str, int] = {
    "dev": 0,
    "a": 1,
    "alpha": 1,
    "b": 2,
    "beta": 2,
    "c": 3,
    "rc": 3,
    "pre": 3,
    "preview": 3,
}

ParsedVersion = tuple[tuple[int, ...], int, int, int]


def parse_version_tuple(raw: str) -> tuple[ParsedVersion, bool] | None:
    """Parse ``raw`` into ``((release_nums, pre_rank, pre_num, post_num), is_prerelease)``."""
    cleaned = raw.strip()
    if len(cleaned) > 128:
        return None
    match = _VERSION_RE.fullmatch(cleaned)
    if match is None:
        return None

    nums = [int(part) for part in match.group("release").split(".")]
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()

    pre_tag = match.group("pre_tag")
    pre_num_raw = match.group("pre_num")
    post_num_raw = match.group("post_num")
    post_num = int(post_num_raw) if post_num_raw else -1

    if pre_tag is not None:
        rank = _PRE_STAGE_RANK[pre_tag.lower()]
        pre_num = int(pre_num_raw) if pre_num_raw else 0
        return (tuple(nums), rank, pre_num, post_num), True

    return (tuple(nums), 4, 0, post_num), False


def is_newer_version(installed: str, candidate: str) -> bool:
    """Return True if ``candidate`` is newer than ``installed`` (ignoring pre-releases for stable installs)."""
    parsed_inst = parse_version_tuple(installed)
    parsed_cand = parse_version_tuple(candidate)
    if parsed_inst is None or parsed_cand is None:
        return False
    inst_key, inst_is_pre = parsed_inst
    cand_key, cand_is_pre = parsed_cand
    if cand_is_pre and not inst_is_pre:
        return False
    return inst_key < cand_key


def _installed_plynx_version() -> str:
    try:
        return version("plynx")
    except PackageNotFoundError:
        from plynx import __version__

        return __version__


def _is_suppressed_by_env(
    env: Mapping[str, str],
    *,
    allow_in_pytest: bool = False,
) -> bool:
    if "NO_UPDATE_NOTIFIER" in env:
        return True
    if env.get("CI", "").strip().lower() in ("1", "true", "yes"):
        return True
    return bool(not allow_in_pytest and "PYTEST_CURRENT_TEST" in env)


def _spawn_detached_refresh(cache_path: Path) -> None:
    popen_kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        flags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)) | int(
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        )
        popen_kwargs["creationflags"] = flags
    else:
        popen_kwargs["start_new_session"] = True

    with contextlib.suppress(OSError):
        subprocess.Popen(
            [sys.executable, "-m", "plynx.cli.update_check", str(cache_path)],
            **popen_kwargs,
        )


def _read_cache(path: Path) -> tuple[float, str]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            latest = payload.get("latest_version", "")
            checked = payload.get("checked_at", 0)
            return float(checked), latest.strip() if isinstance(latest, str) else ""
    except (OSError, TypeError, ValueError, OverflowError):
        pass
    return 0.0, ""


def check_for_update(
    workspace_root: Path,
    *,
    env: Mapping[str, str] | None = None,
    installed_version: str | None = None,
    now: float | None = None,
    allow_in_pytest: bool = False,
) -> tuple[str, str] | None:
    """Return ``(installed_version, latest_version)`` if a newer release is cached, else ``None``."""
    effective_env = os.environ if env is None else env
    if _is_suppressed_by_env(effective_env, allow_in_pytest=allow_in_pytest):
        return None

    plynx_dir = workspace_root / ".plynx"
    if not plynx_dir.is_dir():
        return None

    cache_path = plynx_dir / "update_check.json"
    current_time = time.time() if now is None else now
    checked_at, latest_version = _read_cache(cache_path)

    if checked_at <= 0 or not 0 <= current_time - checked_at < UPDATE_CHECK_TTL_SECONDS:
        _spawn_detached_refresh(cache_path)

    if not latest_version:
        return None
    installed = (installed_version or _installed_plynx_version()).strip()
    if is_newer_version(installed, latest_version):
        return installed, latest_version
    return None


def refresh_update_cache(
    cache_path: Path,
    *,
    now: float | None = None,
) -> None:
    """Cache the latest applicable PyPI version and the time of the attempt."""
    if _is_suppressed_by_env(os.environ) or not cache_path.parent.is_dir():
        return
    _, latest_version = _read_cache(cache_path)
    try:
        req = urllib.request.Request(
            PYPI_JSON_URL,
            headers={"Accept": "application/json", "User-Agent": "plynx-update-check"},
        )
        with urllib.request.urlopen(req, timeout=PYPI_TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        info = data["info"]
        candidate = str(info["version"]).strip()
        parsed = parse_version_tuple(candidate)
        installed = parse_version_tuple(_installed_plynx_version())
        if parsed is not None and (not parsed[1] or (installed and installed[1])):
            latest_version = candidate
    except (http.client.HTTPException, OSError, ValueError, KeyError, TypeError):
        pass

    ts = time.time() if now is None else now
    with contextlib.suppress(OSError):
        atomic_write_text(
            cache_path,
            json.dumps({"checked_at": ts, "latest_version": latest_version}, indent=2) + "\n",
            create_parent=False,
        )


if __name__ == "__main__" and len(sys.argv) == 2:
    refresh_update_cache(Path(sys.argv[1]))
