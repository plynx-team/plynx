"""Tests for ``plynx ops`` CLI command (Task 2.6)."""

from __future__ import annotations

import json
from pathlib import Path

from click.testing import CliRunner
from plynx.cli import main as cli_main

EXPECTED_STANDARD_IO_OPS = {
    "standard_io/agent:AgentBool",
    "standard_io/agent:AgentJson",
    "standard_io/agent:AgentPrompt",
    "standard_io/agent:AgentText",
    "standard_io/agent:StageSupervisor",
    "standard_io/http:HttpGetJson",
    "standard_io/http:HttpPostJson",
    "standard_io/interactive:AskChoice",
    "standard_io/interactive:AskQuestions",
    "standard_io/demo:Echo",
    "standard_io/demo:ReadText",
    "standard_io/demo:WriteText",
    "standard_io/text:Concat",
}


def test_cli_ops_human_table() -> None:
    """plynx ops outputs a human-readable table listing every op in standard_io."""
    runner = CliRunner()
    result = runner.invoke(cli_main, ["ops"])
    assert result.exit_code == 0, result.output

    lines = result.output.splitlines()
    assert len(lines) >= 3
    header = lines[0]
    for col in ("NAME", "PACK", "CATEGORY", "SIDE EFFECTS", "INPUTS", "OUTPUTS", "DESCRIPTION"):
        assert col in header

    # Ensure every demo op in standard_io is listed
    output_text = result.output
    for op_id in EXPECTED_STANDARD_IO_OPS:
        op_name = op_id.split(":")[-1]
        assert op_name in output_text
        assert "standard_io" in output_text


def test_cli_ops_json() -> None:
    """plynx ops --json dumps full OpEntry schemas as valid JSON."""
    runner = CliRunner()
    result = runner.invoke(cli_main, ["ops", "--json"])
    assert result.exit_code == 0, result.output

    data = json.loads(result.output)
    assert isinstance(data, list)
    assert len(data) >= len(EXPECTED_STANDARD_IO_OPS)

    discovered_ids = {entry["id"] for entry in data}
    for expected_id in EXPECTED_STANDARD_IO_OPS:
        assert expected_id in discovered_ids

    # Validate schema fields of each entry
    for entry in data:
        assert "id" in entry
        assert "name" in entry
        assert "pack" in entry
        assert "category" in entry
        assert "inputs" in entry
        assert "outputs" in entry
        assert "side_effects" in entry
        assert entry["side_effects"] in ("none", "read", "write")
        assert "valid" in entry
        assert entry["valid"] is True

    by_id = {entry["id"]: entry for entry in data}
    assert by_id["standard_io/demo:Echo"]["side_effects"] == "none"
    assert by_id["standard_io/agent:AgentPrompt"]["side_effects"] == "read"
    assert by_id["standard_io/http:HttpGetJson"]["side_effects"] == "read"
    assert by_id["standard_io/http:HttpPostJson"]["side_effects"] == "write"
    assert by_id["standard_io/http:HttpPostJson"]["cacheable"] is False


def test_cli_ops_no_ops_found(tmp_path: Path, monkeypatch: object) -> None:
    """When an isolated empty workspace has no packs, plynx ops handles it gracefully."""
    # Note: discover_builtin_packs_dirs finds repo builtin_packs in normal development,
    # so we mock discover_packs to return an empty dict to test the empty branch.
    import unittest.mock as mock

    runner = CliRunner()
    with mock.patch("plynx.cli.PackRegistry") as mock_reg_cls:
        mock_reg = mock.MagicMock()
        mock_reg.list_ops.return_value = []
        mock_reg_cls.return_value = mock_reg

        result = runner.invoke(cli_main, ["ops"])
        assert result.exit_code == 0
        assert "No operations found." in result.output


def test_cli_ops_packs_and_progressive_filters(tmp_path: Path, monkeypatch: object) -> None:
    """plynx ops supports --packs, --pack, positional OP_IDS, 1-line summaries, and hygiene warnings."""
    import pytest

    mp = pytest.MonkeyPatch()
    try:
        (tmp_path / ".plynx").mkdir()
        mp.chdir(tmp_path)
        pack_dir = tmp_path / "custom_packs" / "demo_pack"
        src_dir = pack_dir / "src" / "demo_pack"
        src_dir.mkdir(parents=True)
        (src_dir / "__init__.py").write_text("", encoding="utf-8")
        long_line = "Summary sentence for progressive op discovery " * 3
        (src_dir / "tools.py").write_text(
            f'''from plynx_sdk import Op

class CustomUniqueOp(Op):
    """{long_line}

    Args:
        value: Arbitrary input text.
    """
    TITLE = "Custom Unique"
    CATEGORY = "Demo / Tools"

    def run(self, value: str) -> str:
        return value

class Echo(Op):
    """Collides with standard_io Echo name."""
    TITLE = "Demo Echo"
    CATEGORY = "Demo / Tools"

    def run(self, text: str) -> str:
        return text
''',
            encoding="utf-8",
        )
        (pack_dir / "pyproject.toml").write_text(
            '[project]\nname = "demo_pack"\nversion = "0.1.0"\n'
            'description = "Add your description here"\n',
            encoding="utf-8",
        )

        runner = CliRunner()

        # 1. --packs table + stderr placeholder hygiene warning
        packs_res = runner.invoke(cli_main, ["ops", "--packs"])
        assert packs_res.exit_code == 0, packs_res.output
        for col in ("PACK", "OPS", "CATEGORIES", "DESCRIPTION"):
            assert col in packs_res.stdout.splitlines()[0]
        assert "standard_io" in packs_res.stdout
        assert "demo_pack" in packs_res.stdout
        assert "2 (CustomUniqueOp, Echo)" in packs_res.stdout
        assert "warning: Pack 'demo_pack'" in packs_res.stderr

        # 2. --packs --json emits clean JSON on stdout
        packs_json_res = runner.invoke(cli_main, ["ops", "--packs", "--json"])
        assert packs_json_res.exit_code == 0
        packs_data = json.loads(packs_json_res.stdout)
        by_pack = {p["pack"]: p for p in packs_data}
        assert f"+{by_pack['standard_io']['op_count'] - 5} more" in packs_res.stdout
        assert by_pack["demo_pack"]["op_count"] == 2
        assert by_pack["demo_pack"]["ops"] == ["CustomUniqueOp", "Echo"]
        assert by_pack["demo_pack"]["categories"] == ["Demo / Tools"]
        assert "warning: Pack 'demo_pack'" in packs_json_res.stderr

        scoped = runner.invoke(cli_main, ["ops", "--packs", "--pack", "demo_pack", "--json"])
        assert [p["pack"] for p in json.loads(scoped.stdout)] == ["demo_pack"]
        union = runner.invoke(
            cli_main,
            [
                "ops",
                "--pack",
                "demo_pack",
                "--pack",
                "standard_io",
                "CustomUniqueOp",
                "Concat",
                "Concat",
                "--json",
            ],
        )
        assert [p["name"] for p in json.loads(union.stdout)] == ["CustomUniqueOp", "Concat"]

        # 3. --pack filter and 1-line truncated summary in plain table vs full docstring in --json
        pack_table = runner.invoke(cli_main, ["ops", "--pack", "demo_pack"])
        assert pack_table.exit_code == 0
        assert "CustomUniqueOp" in pack_table.stdout
        assert "Concat" not in pack_table.stdout
        assert "Args:" not in pack_table.stdout
        assert (" ".join(long_line.split())[:97] + "...") in pack_table.stdout
        assert len(pack_table.stdout.splitlines()) == 4

        # 4. Positional OP_IDS: full ID and unique bare Name
        targeted = runner.invoke(
            cli_main,
            ["ops", "standard_io/text:Concat", "CustomUniqueOp", "--json"],
        )
        assert targeted.exit_code == 0, targeted.output
        targeted_data = json.loads(targeted.stdout)
        assert [e["id"] for e in targeted_data] == [
            "standard_io/text:Concat",
            "demo_pack/tools:CustomUniqueOp",
        ]
        assert "Args:\n    value: Arbitrary input text." in targeted_data[1]["description"]

        # 5. Ambiguous bare name exits 1 with candidates on stderr
        ambig = runner.invoke(cli_main, ["ops", "Echo"])
        assert ambig.exit_code == 1
        assert "ambiguous operation name 'Echo'" in ambig.stderr
        assert "demo_pack/tools:Echo" in ambig.stderr
        assert "standard_io/demo:Echo" in ambig.stderr

        # Scoping with --pack resolves ambiguity
        scoped_echo = runner.invoke(cli_main, ["ops", "--pack", "demo_pack", "Echo", "--json"])
        assert scoped_echo.exit_code == 0
        assert [e["id"] for e in json.loads(scoped_echo.stdout)] == ["demo_pack/tools:Echo"]

        # 6. Unknown op exits 1
        unknown = runner.invoke(cli_main, ["ops", "NoSuchOperation"])
        assert unknown.exit_code == 1
        assert "unknown operation 'NoSuchOperation'" in unknown.stderr
        incompatible = runner.invoke(cli_main, ["ops", "--packs", "NoSuchOperation"])
        assert incompatible.exit_code == 1 and "--packs" in incompatible.stderr
    finally:
        mp.undo()
