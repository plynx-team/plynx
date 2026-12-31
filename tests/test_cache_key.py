"""Tests for cache key computation (PROTOCOL.md section 6, PLAN.md task 3.4)."""

from __future__ import annotations

from pathlib import Path

import pytest
from plynx.cas import (
    canonical_json,
    compute_cache_key,
    compute_cache_key_raw,
    compute_inputs_hash,
    compute_params_hash,
    hash_bytes,
)
from plynx_sdk.protocol import (
    GraphEditPolicy,
    InputDirectoryValue,
    InputFileValue,
    InputsManifest,
    ScalarValue,
)


def test_golden_cache_key() -> None:
    """Accept: golden test with a fixed expected hash."""
    op_entrypoint = "standard_io/demo:Echo"
    file_sha256 = "11" * 32
    uv_lock_sha256 = "22" * 32
    inputs_hash = hash_bytes(canonical_json({"doc": "33" * 32}).encode("utf-8"))
    params_hash = hash_bytes(
        canonical_json({"text": "hello", "__checkpoint_answers__": {"cp_0": "foo"}}).encode("utf-8")
    )

    key = compute_cache_key_raw(
        op_entrypoint=op_entrypoint,
        file_sha256=file_sha256,
        uv_lock_sha256=uv_lock_sha256,
        inputs_hash=inputs_hash,
        params_hash=params_hash,
    )

    # Fixed expected hash calculated from the exact PROTOCOL.md formula
    expected_golden = "66e2c855bc1ae575485f30096ac1f3e23ba8ae2fc17511601900bbb10960652a"
    assert key == expected_golden


def test_each_component_change_alters_the_key() -> None:
    """Accept: each component change alters the key."""
    base_kwargs = {
        "op_entrypoint": "standard_io/demo:Echo",
        "file_sha256": "11" * 32,
        "uv_lock_sha256": "22" * 32,
        "inputs_hash": compute_inputs_hash({"file": "33" * 32}),
        "params_hash": compute_params_hash({"text": "hi"}, checkpoint_answers={"cp_0": "1"}),
    }
    base_key = compute_cache_key_raw(**base_kwargs)

    # 1. Change op_entrypoint
    k1 = compute_cache_key_raw(**{**base_kwargs, "op_entrypoint": "standard_io/text:Concat"})
    assert k1 != base_key

    # 2. Change file_sha256 (source file of op)
    k2 = compute_cache_key_raw(**{**base_kwargs, "file_sha256": "aa" * 32})
    assert k2 != base_key

    # 3. Change uv_lock_sha256
    k3 = compute_cache_key_raw(**{**base_kwargs, "uv_lock_sha256": "bb" * 32})
    assert k3 != base_key

    # 4. Change inputs_hash
    k4 = compute_cache_key_raw(
        **{**base_kwargs, "inputs_hash": compute_inputs_hash({"file": "44" * 32})}
    )
    assert k4 != base_key

    # 5. Change params_hash via scalar value
    k5 = compute_cache_key_raw(
        **{
            **base_kwargs,
            "params_hash": compute_params_hash(
                {"text": "different"},
                checkpoint_answers={"cp_0": "1"},
            ),
        }
    )
    assert k5 != base_key

    # 6. Change params_hash via checkpoint answer
    k6 = compute_cache_key_raw(
        **{
            **base_kwargs,
            "params_hash": compute_params_hash({"text": "hi"}, checkpoint_answers={"cp_0": "2"}),
        }
    )
    assert k6 != base_key


def test_unrelated_file_change_in_pack_does_not_alter_key(tmp_path: Path) -> None:
    """Accept: a change in an unrelated file of the pack does not alter the key."""
    pack_dir = tmp_path / "my_pack"
    pack_dir.mkdir()
    op_file = pack_dir / "my_op.py"
    op_file.write_text("class MyOp:\n    pass\n", encoding="utf-8")
    uv_lock = pack_dir / "uv.lock"
    uv_lock.write_text("lockfile v1\n", encoding="utf-8")
    unrelated_file = pack_dir / "helper.py"
    unrelated_file.write_text("def helper(): return 42\n", encoding="utf-8")

    inputs = InputsManifest(
        inputs={
            "f": InputFileValue(path="inputs/f/file.txt", sha256="aa" * 32, size_bytes=10),
            "d": InputDirectoryValue(path="inputs/d", tree_sha256="bb" * 32),
            "p": ScalarValue(value="param_val"),
        }
    )

    key_before = compute_cache_key(
        op_entrypoint="my_pack/my_op:MyOp",
        op_source_file=op_file,
        inputs=inputs,
        pack_dir=pack_dir,
    )

    # Modify unrelated file in the pack
    unrelated_file.write_text("def helper(): return 9999\n# added comments\n", encoding="utf-8")
    (pack_dir / "README.md").write_text("# Doc\n", encoding="utf-8")

    key_after = compute_cache_key(
        op_entrypoint="my_pack/my_op:MyOp",
        op_source_file=op_file,
        inputs=inputs,
        pack_dir=pack_dir,
    )

    # Key must be completely identical
    assert key_before == key_after

    # But modifying the op file itself DOES change the key
    op_file.write_text("class MyOp:\n    # changed\n    pass\n", encoding="utf-8")
    key_op_changed = compute_cache_key(
        op_entrypoint="my_pack/my_op:MyOp",
        op_source_file=op_file,
        inputs=inputs,
        pack_dir=pack_dir,
    )
    assert key_op_changed != key_before


def _write_pack_files(pack_dir: Path, files: dict[str, str]) -> None:
    for relative_path, content in files.items():
        path = pack_dir / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def _pack_key(pack_dir: Path, source: str = "op_a.py", *, lock: Path | None = None) -> str:
    return compute_cache_key(
        op_entrypoint=f"{pack_dir.name}/{Path(source).stem}:Run",
        op_source_file=pack_dir / source,
        inputs=InputsManifest(inputs={}),
        pack_dir=pack_dir,
        uv_lock_path=lock,
    )


def test_transitive_imports_invalidate_only_the_dependent_op(tmp_path: Path) -> None:
    pack_dir = tmp_path / "my_pack"
    package = pack_dir / "src" / "my_pack"
    _write_pack_files(
        package,
        {
            "__init__.py": "",
            "op_a.py": (
                "def run():\n"
                "    from .shared import fn\n"
                "    from my_pack.utils import parse\n"
                "    import my_pack.utils.commands\n"
            ),
            "op_b.py": "def run(): pass\n",
            "shared.py": "from my_pack.sub.leaf import fn\n",
            "sub/leaf.py": "from .. import shared\ndef fn(): return 1\n",
            "utils/__init__.py": "from .parser import parse\n",
            "utils/parser.py": "def parse(): return 1\n",
            "utils/commands.py": "",
        },
    )

    def keys() -> tuple[str, str]:
        return (
            _pack_key(pack_dir, "src/my_pack/op_a.py"),
            _pack_key(pack_dir, "src/my_pack/op_b.py"),
        )

    op_a_key, op_b_key = keys()
    for path in ("sub/leaf.py", "utils/parser.py", "utils/__init__.py", "utils/commands.py"):
        with (package / path).open("a", encoding="utf-8") as handle:
            handle.write("# edited\n")
        changed_a, unchanged_b = keys()
        assert changed_a != op_a_key, path
        assert unchanged_b == op_b_key, path
        op_a_key = changed_a

    (package / "op_b.py").write_text("def run(): return 2\n", encoding="utf-8")
    unchanged_a, changed_b = keys()
    assert unchanged_a == op_a_key
    assert changed_b != op_b_key


def test_ancestor_package_initializers_are_walked(tmp_path: Path) -> None:
    pack_dir = tmp_path / "my_pack"
    _write_pack_files(
        pack_dir,
        {
            "src/my_pack/__init__.py": "from . import root_helper\n",
            "src/my_pack/root_helper.py": "value = 1\n",
            "src/my_pack/group/__init__.py": "from . import group_helper\n",
            "src/my_pack/group/group_helper.py": "value = 1\n",
            "src/my_pack/group/op_a.py": "",
        },
    )
    source = "src/my_pack/group/op_a.py"
    before = _pack_key(pack_dir, source)
    for helper in ("src/my_pack/root_helper.py", "src/my_pack/group/group_helper.py"):
        (pack_dir / helper).write_text("value = 2\n", encoding="utf-8")
        after = _pack_key(pack_dir, source)
        assert after != before, helper
        before = after


@pytest.mark.parametrize(
    "statement", ["import helper", "from my_pack import helper", "from . import helper"]
)
def test_flat_pack_imports_include_helper(tmp_path: Path, statement: str) -> None:
    pack_dir = tmp_path / "my_pack"
    _write_pack_files(
        pack_dir,
        {"op_a.py": f"{statement}\n", "helper.py": "value = 1\n"},
    )
    before = _pack_key(pack_dir)
    (pack_dir / "helper.py").write_text("value = 2\n", encoding="utf-8")
    assert _pack_key(pack_dir) != before


def test_flat_pack_walks_root_initializer_and_relative_imports(tmp_path: Path) -> None:
    pack_dir = tmp_path / "checkout"
    _write_pack_files(
        pack_dir,
        {
            "__init__.py": "from . import bootstrap\n",
            "bootstrap.py": "value = 1\n",
            "op_a.py": "from my_pack.group import helper\n",
            "group/helper.py": "from .. import leaf\n",
            "leaf.py": "value = 1\n",
        },
    )

    def key() -> str:
        return compute_cache_key(
            op_entrypoint="my_pack/op_a:Run",
            op_source_file=pack_dir / "op_a.py",
            inputs=InputsManifest(inputs={}),
            pack_dir=pack_dir,
        )

    before = key()
    for helper in ("bootstrap.py", "leaf.py"):
        (pack_dir / helper).write_text("value = 2\n", encoding="utf-8")
        after = key()
        assert after != before, helper
        before = after


def test_source_outside_pack_uses_single_file_hash(tmp_path: Path) -> None:
    _write_pack_files(tmp_path, {"op_a.py": "import helper\n", "pack/helper.py": ""})
    source = tmp_path / "op_a.py"
    entrypoint = "pack/op_a:Run"
    expected = compute_cache_key_raw(
        op_entrypoint=entrypoint,
        file_sha256=hash_bytes(source.read_bytes()),
        inputs_hash=compute_inputs_hash({}),
        params_hash=compute_params_hash({}),
    )
    for pack_dir in (None, tmp_path / "pack"):
        assert (
            compute_cache_key(
                op_entrypoint=entrypoint,
                op_source_file=source,
                inputs=InputsManifest(inputs={}),
                pack_dir=pack_dir,
            )
            == expected
        )


def test_star_import_walks_immediate_child_modules(tmp_path: Path) -> None:
    _write_pack_files(
        tmp_path,
        {
            "op_a.py": "from helpers import *\n",
            "helpers/__init__.py": "",
            "helpers/child.py": "",
            "helpers/sub/__init__.py": "",
            "helpers/sub/leaf.py": "",
        },
    )
    before = _pack_key(tmp_path)
    (tmp_path / "helpers/sub/leaf.py").write_text("value = 1\n", encoding="utf-8")
    assert _pack_key(tmp_path) == before
    (tmp_path / "helpers/child.py").write_text("value = 2\n", encoding="utf-8")
    after_child = _pack_key(tmp_path)
    assert after_child != before
    (tmp_path / "helpers/sub/__init__.py").write_text("from . import leaf\n", encoding="utf-8")
    assert _pack_key(tmp_path) != after_child


@pytest.mark.parametrize("layout", ["src/my_pack", "my_pack"])
def test_pack_data_excludes_loose_files_and_generated_files(tmp_path: Path, layout: str) -> None:
    pack_dir = tmp_path / "my_pack"
    _write_pack_files(
        pack_dir,
        {
            f"{layout}/__init__.py": "",
            f"{layout}/op_a.py": "",
            f"{layout}/op_b.py": "",
            f"{layout}/templates/prompt.txt": "Hello\n",
        },
    )

    def keys() -> tuple[str, str]:
        return _pack_key(pack_dir, f"{layout}/op_a.py"), _pack_key(pack_dir, f"{layout}/op_b.py")

    before = keys()
    _write_pack_files(
        pack_dir,
        {
            "README.md": "Pack docs\n",
            "build/old.py": "",
            "tests/__init__.py": "",
            "tests/fixture.txt": "",
            f"{layout}/.ruff_cache/foo": "",
            f"{layout}/__pycache__/ignored.txt": "",
            f"{layout}/pack.egg-info/PKG-INFO": "",
            f"{layout}/old.pyc": "",
            f"{layout}/old.pyo": "",
        },
    )
    assert keys() == before
    (pack_dir / layout / "templates/prompt.txt").write_text("Goodbye\n", encoding="utf-8")
    after = keys()
    assert after[0] != before[0]
    assert after[1] != before[1]


@pytest.mark.parametrize("invalid_source", [b"def broken(:\n", b"\xff"])
def test_imported_invalid_module_is_hashed_as_bytes(tmp_path: Path, invalid_source: bytes) -> None:
    _write_pack_files(tmp_path, {"op_a.py": "import helper\n", "helper.py": ""})
    helper = tmp_path / "helper.py"
    helper.write_bytes(invalid_source)
    before = _pack_key(tmp_path)
    helper.write_bytes(invalid_source + b"# edited\n")
    assert _pack_key(tmp_path) != before


def test_pack_dependency_files_invalidate_the_key(tmp_path: Path) -> None:
    _write_pack_files(tmp_path, {"op_a.py": "", "pyproject.toml": "[project]\n"})
    before = _pack_key(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nversion = "0.1.0"\n', encoding="utf-8")
    unlocked = _pack_key(tmp_path)
    assert unlocked != before

    _write_pack_files(tmp_path, {"uv.lock": "version = 1\n", "custom.lock": "version = 2\n"})
    locked = _pack_key(tmp_path)
    custom_lock = tmp_path / "custom.lock"
    custom = _pack_key(tmp_path, lock=custom_lock)
    assert locked != unlocked
    assert custom != locked
    (tmp_path / "uv.lock").write_text("version = 3\n", encoding="utf-8")
    assert _pack_key(tmp_path) != locked
    assert _pack_key(tmp_path, lock=custom_lock) == custom


def _pinned_inputs() -> InputsManifest:
    return InputsManifest(
        inputs={
            "doc": InputFileValue(path="inputs/doc/a.txt", sha256="33" * 32, size_bytes=3),
            "frames": InputDirectoryValue(path="inputs/frames", tree_sha256="44" * 32),
            "prompt": ScalarValue(value="hello"),
            "provider": ScalarValue(value="mock"),
            "model": ScalarValue(value="m1"),
        },
        checkpoint_answers={"cp_0": "yes"},
        allow_graph_edits=GraphEditPolicy.CONFIRM,
    )


def test_compute_cache_key_output_is_pinned(tmp_path: Path) -> None:
    """A changed value here makes every stored result unreachable."""
    pack = tmp_path / "pinned_pack"
    source = pack / "src" / "pinned_pack" / "ops.py"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"class MyOp:\n    pass\n")
    (pack / "pyproject.toml").write_bytes(b'[project]\nname = "pinned-pack"\n')
    (pack / "uv.lock").write_bytes(b"lockfile v1\n")

    key = compute_cache_key(
        op_entrypoint="pinned_pack/ops:MyOp",
        op_source_file=source,
        inputs=_pinned_inputs(),
        pack_dir=pack,
    )

    assert key == "f09f04daf384ba551703123d73461949b6dcd8e4421b519baafe3abaea75625c"
