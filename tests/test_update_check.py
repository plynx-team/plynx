"""Unit tests for offline-safe cached PyPI update notifier (Task 6)."""

from __future__ import annotations

import http.client
import io
import json
import os
import subprocess
import sys
import time
import unittest.mock as mock
import urllib.error
from pathlib import Path

import pytest
from click.testing import CliRunner
from plynx.cli import main as cli_main
from plynx.cli.update_check import (
    UPDATE_CHECK_TTL_SECONDS,
    _spawn_detached_refresh,
    check_for_update,
    is_newer_version,
    refresh_update_cache,
)


@pytest.mark.parametrize(
    ("installed", "candidate", "expected"),
    [
        ("2.1.0", "2.2.0", True),
        ("2.1.0", "2.1.1", True),
        ("2.1.0", "3.0.0", True),
        ("2.1.0", "2.1.0", False),
        ("2.1.0", "2.1", False),
        ("2.2.0", "2.1.9", False),
        # Stable install ignores PyPI pre-releases
        ("2.1.0", "2.2.0a1", False),
        ("2.1.0", "2.2.0b2", False),
        ("2.1.0", "2.2.0rc1", False),
        ("2.1.0", "2.2.0.dev1", False),
        # Pre-release install accepts newer pre-releases and final release
        ("2.2.0a1", "2.2.0b1", True),
        ("2.2.0rc1", "2.2.0", True),
        ("2.2.0rc2", "2.2.0rc1", False),
    ],
)
def test_version_tuple_comparison(installed: str, candidate: str, expected: bool) -> None:
    """Version comparison handles newer, equal, local newer, and pre-release filtering."""
    assert is_newer_version(installed, candidate) is expected


def test_no_plynx_dir_created_when_absent(tmp_path: Path) -> None:
    """check_for_update never creates .plynx/ or spawns a refresh when .plynx/ is absent."""
    with mock.patch("plynx.cli.update_check._spawn_detached_refresh") as mock_spawn:
        res = check_for_update(
            tmp_path,
            env={},
            installed_version="2.1.0",
            allow_in_pytest=True,
        )
    assert res is None
    assert not (tmp_path / ".plynx").exists()
    mock_spawn.assert_not_called()


def test_ttl_caching_and_immediate_suppression_after_upgrade(tmp_path: Path) -> None:
    """Fresh cache returns notice in 0 subprocesses; upgrading plynx suppresses notice immediately."""
    plynx_dir = tmp_path / ".plynx"
    plynx_dir.mkdir()
    cache_path = plynx_dir / "update_check.json"
    now = 1_750_000_000.0
    cache_path.write_text(
        json.dumps({"checked_at": now - 100.0, "latest_version": "2.4.0"}),
        encoding="utf-8",
    )

    with mock.patch("plynx.cli.update_check._spawn_detached_refresh") as mock_spawn:
        # 1. Fresh cache (<24h), installed 2.1.0 < 2.4.0 -> returns notice without spawning
        res_old = check_for_update(
            tmp_path,
            env={},
            installed_version="2.1.0",
            now=now,
            allow_in_pytest=True,
        )
        assert res_old == ("2.1.0", "2.4.0")
        mock_spawn.assert_not_called()

        # 2. User upgrades to 2.4.0 -> immediately suppressed even before TTL expires
        res_upgraded = check_for_update(
            tmp_path,
            env={},
            installed_version="2.4.0",
            now=now,
            allow_in_pytest=True,
        )
        assert res_upgraded is None
        mock_spawn.assert_not_called()

        # 3. Stale cache (>=24h) -> spawns detached background refresh
        res_stale = check_for_update(
            tmp_path,
            env={},
            installed_version="2.1.0",
            now=now + UPDATE_CHECK_TTL_SECONDS + 10.0,
            allow_in_pytest=True,
        )
        assert res_stale == ("2.1.0", "2.4.0")
        mock_spawn.assert_called_once_with(cache_path)


@pytest.mark.parametrize(
    "failure", [urllib.error.URLError("offline"), http.client.IncompleteRead(b"")]
)
def test_offline_worker_exits_zero_preserves_prior_version_and_updates_timestamp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offline/timeout failures exit 0 silently, keep prior latest_version, and bump checked_at."""
    plynx_dir = tmp_path / ".plynx"
    plynx_dir.mkdir()
    cache_path = plynx_dir / "update_check.json"
    cache_path.write_text(
        json.dumps({"checked_at": 1000.0, "latest_version": "2.3.1"}),
        encoding="utf-8",
    )

    for key in ("NO_UPDATE_NOTIFIER", "CI", "PYTEST_CURRENT_TEST"):
        monkeypatch.delenv(key, raising=False)
    with mock.patch("urllib.request.urlopen", side_effect=failure):
        refresh_update_cache(cache_path, now=5000.0)
    assert capsys.readouterr() == ("", "")
    assert json.loads(cache_path.read_text()) == {"latest_version": "2.3.1", "checked_at": 5000.0}


@pytest.mark.parametrize(("installed", "latest"), [("2.1", "2.1"), ("2.2rc1", "2.2rc2")])
def test_worker_release_channel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, installed: str, latest: str
) -> None:
    cache = tmp_path / "update_check.json"
    cache.write_text(json.dumps({"checked_at": 1, "latest_version": "2.1"}))
    for key in ("NO_UPDATE_NOTIFIER", "CI", "PYTEST_CURRENT_TEST"):
        monkeypatch.delenv(key, raising=False)
    with (
        mock.patch(
            "urllib.request.urlopen", return_value=io.BytesIO(b'{"info":{"version":"2.2rc2"}}')
        ),
        mock.patch("plynx.cli.update_check._installed_plynx_version", return_value=installed),
    ):
        refresh_update_cache(cache, now=100)
    assert json.loads(cache.read_text()) == {"latest_version": latest, "checked_at": 100}


@pytest.mark.parametrize(
    ("key", "value"), [("PYTEST_CURRENT_TEST", ""), ("CI", "yes"), ("NO_UPDATE_NOTIFIER", "")]
)
def test_worker_and_reader_respect_opt_out(tmp_path: Path, key: str, value: str) -> None:
    cache = tmp_path / ".plynx" / "update_check.json"
    cache.parent.mkdir()
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("PYTEST_CURRENT_TEST", "CI", "NO_UPDATE_NOTIFIER")
    }
    env[key] = value
    with (
        mock.patch.dict(os.environ, env, clear=True),
        mock.patch("urllib.request.urlopen") as fetch,
        mock.patch("subprocess.Popen") as spawn,
    ):
        refresh_update_cache(cache)
        assert check_for_update(tmp_path) is None
        fetch.assert_not_called()
        spawn.assert_not_called()
    result = subprocess.run(
        [sys.executable, "-m", "plynx.cli.update_check", str(cache)], env=env, capture_output=True
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    assert not cache.exists()


@pytest.mark.parametrize("platform", ["nt", "posix"])
def test_detached_launch(tmp_path: Path, platform: str) -> None:
    cache = tmp_path / "update_check.json"
    with (
        mock.patch("plynx.cli.update_check.os.name", platform),
        mock.patch("subprocess.Popen", side_effect=OSError) as spawn,
    ):
        _spawn_detached_refresh(cache)
    flags = {"creationflags": 0x08000008} if platform == "nt" else {"start_new_session": True}
    spawn.assert_called_once_with(
        [sys.executable, "-m", "plynx.cli.update_check", str(cache)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        **flags,
    )


def test_env_suppression_agent_guide_banner_and_zero_output_on_ops_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NO_UPDATE_NOTIFIER=1 and CI=1 suppress checks; agent-guide shows banner; ops --json has zero notice."""
    plynx_dir = tmp_path / ".plynx"
    plynx_dir.mkdir()
    cache_path = plynx_dir / "update_check.json"
    cache_path.write_text(
        json.dumps({"checked_at": time.time(), "latest_version": "9.9.0"}),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    # 1. Env var opt-out guards
    assert (
        check_for_update(
            tmp_path,
            env={"NO_UPDATE_NOTIFIER": "1"},
            installed_version="2.1.0",
            allow_in_pytest=True,
        )
        is None
    )
    assert (
        check_for_update(
            tmp_path,
            env={"CI": "1"},
            installed_version="2.1.0",
            allow_in_pytest=True,
        )
        is None
    )
    assert (
        check_for_update(
            tmp_path,
            env={"CI": "true"},
            installed_version="2.1.0",
            allow_in_pytest=True,
        )
        is None
    )

    runner = CliRunner()
    with mock.patch(
        "plynx.cli.update_check.check_for_update",
        side_effect=lambda ws: check_for_update(
            ws,
            env={},
            installed_version="2.1.0",
            allow_in_pytest=True,
        ),
    ):
        # 2. plynx agent-guide prepends Markdown blockquote on stdout regardless of TTY
        guide_res = runner.invoke(cli_main, ["agent-guide"])
        assert guide_res.exit_code == 0
        assert guide_res.stdout.startswith(
            "> **Note:** PLynx v9.9.0 is available (installed: v2.1.0)."
        )
        assert "do NOT upgrade automatically without asking." in guide_res.stdout
        assert "# PLynx User Agent Reference" in guide_res.stdout
        assert guide_res.stderr == ""

        # 3. plynx ops --json emits pure JSON and zero update notice
        ops_res = runner.invoke(cli_main, ["ops", "--json"])
        assert ops_res.exit_code == 0
        parsed_ops = json.loads(ops_res.stdout)
        assert isinstance(parsed_ops, list)
        assert "9.9.0" not in ops_res.stdout
        assert ops_res.stderr == ""


def test_human_notice_streams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("CI", raising=False)
    (tmp_path / ".plynx").mkdir()
    runner = CliRunner()
    with mock.patch(
        "plynx.cli.update_check.check_for_update", return_value=("1.0", "2.0")
    ) as check:
        with mock.patch("click.testing._NamedTextIOWrapper.isatty", return_value=True):
            result = runner.invoke(cli_main, ["runs"])
            assert result.exit_code == 0, result.output
            assert "v2.0" in result.stderr and "v2.0" not in result.stdout
            for args in (
                ["runs", "--json"],
                ["runs", "--stats", "--json"],
                ["ops", "--packs", "--json"],
            ):
                result = runner.invoke(cli_main, args)
                assert result.exit_code == 0, result.output
                assert json.loads(result.stdout) is not None
                assert not result.stderr
        result = runner.invoke(cli_main, ["runs"])
        assert result.stderr == ""
        check.assert_called_once()
