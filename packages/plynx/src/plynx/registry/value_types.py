"""Static declarations exported by a pack's top-level types.py."""

from __future__ import annotations

import ast
from collections import Counter
from pathlib import Path, PureWindowsPath
from typing import Any

from plynx_sdk.protocol import ScalarValue
from plynx_sdk.values import PRIMITIVES, check_shape, record_schema

from plynx.api_models import ValueTypeSpec, WidgetSpec

# A failed declaration stays addressable so only its users inherit its diagnostic.
Declaration = ValueTypeSpec | WidgetSpec | str


def resolve_pack_asset(root: Path, rel: str, ext: str) -> Path | None:
    """Resolve a pack-relative asset path with extension and containment checks."""
    if "\\" in rel or PureWindowsPath(rel).anchor or ".." in Path(rel).parts:
        return None
    candidate = root / rel
    if candidate.suffix != f".{ext}":
        return None
    try:
        resolved = candidate.resolve()
        if not resolved.is_relative_to(root.resolve()) or not resolved.is_file():
            return None
        return resolved
    except (OSError, ValueError):
        return None


def _keywords(
    call: ast.Call, expected: set[str], *, optional: frozenset[str] = frozenset()
) -> dict[str, ast.expr]:
    values = {kw.arg: kw.value for kw in call.keywords if kw.arg}
    if (
        call.args
        or len(values) != len(call.keywords)
        or not expected <= values.keys() <= expected | optional
    ):
        raise ValueError(f"expected keyword arguments {sorted(expected)}")
    return values


def _schema(
    node: ast.expr, records: dict[str, ast.ClassDef], path: str, seen: set[str]
) -> dict[str, Any]:
    if isinstance(node, ast.Subscript) and ast.unparse(node.value) == "list":
        return {"type": "array", "items": _schema(node.slice, records, path, seen)}
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        types = _primitive_union(node, path)
        return {"type": types[0] if len(types) == 1 else types}
    name = ast.unparse(node)
    if name in PRIMITIVES:
        return {"type": PRIMITIVES[name]}
    if name not in records or name in seen:
        raise ValueError(f"{path}: unsupported or recursive field type {name}")
    record = records[name]
    if record.keywords or len(record.bases) != 1:
        raise ValueError(f"{path}: expected a total TypedDict without inheritance")
    properties = {}
    for field in record.body:
        if (
            isinstance(field, ast.Expr)
            and isinstance(field.value, ast.Constant)
            and isinstance(field.value.value, str)
        ):
            continue
        if (
            not isinstance(field, ast.AnnAssign)
            or not isinstance(field.target, ast.Name)
            or field.value is not None
        ):
            raise ValueError(f"{path}: expected required annotated fields")
        key = field.target.id
        if key in properties:
            raise ValueError(f"{path}.{key}: duplicate field")
        properties[key] = _schema(field.annotation, records, f"{path}.{key}", seen | {name})
    return record_schema(properties)


def _primitive_union(node: ast.expr, path: str) -> list[str]:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return list(
            dict.fromkeys(_primitive_union(node.left, path) + _primitive_union(node.right, path))
        )
    name = ast.unparse(node)
    if name not in PRIMITIVES:
        raise ValueError(f"{path}: expected a primitive in union, got {name}")
    return [PRIMITIVES[name]]


def _widget(
    name: str, call: ast.Call, declarations: dict[str, Declaration], root: Path
) -> WidgetSpec:
    args = _keywords(call, {"value", "versions", "views"}, optional=frozenset({"context"}))
    record = declarations.get(ast.unparse(args["value"]))
    if not isinstance(record, ValueTypeSpec):
        raise ValueError("value must reference an earlier named record")
    versions = ast.literal_eval(args["versions"])
    if (
        not isinstance(versions, list)
        or not versions
        or any(type(v) is not int or v < 1 for v in versions)
    ):
        raise ValueError("versions must be a nonempty list of positive integers")
    context = ast.literal_eval(args["context"]) if "context" in args else {}
    if not isinstance(context, dict):
        raise ValueError("context must be a JSON object")
    ScalarValue(value=context)
    widget = WidgetSpec(
        id=name,
        value_id=record.id,
        versions=versions,
        views=ast.literal_eval(args["views"]),
        context=context,
    )
    if not widget.views:
        raise ValueError("views must include mini or full")
    for view_name, view in widget.views.items():
        for ext in ("html", "css", "js"):
            asset = getattr(view, ext)
            if asset is None:
                continue
            if resolve_pack_asset(root, asset, ext) is None:
                raise ValueError(
                    f"{view_name}.{ext}: expected packaged .{ext} asset, got {asset!r}"
                )
    return widget


def discover_declarations(root: Path, pack: str) -> dict[str, Declaration]:
    path = root / "types.py"
    if not path.is_file():
        return {}
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: Counter[str] = Counter()
    for stmt in tree.body:
        if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names[stmt.name] += 1
        elif isinstance(stmt, (ast.Assign, ast.AnnAssign)):
            targets = stmt.targets if isinstance(stmt, ast.Assign) else [stmt.target]
            names.update(t.id for t in targets if isinstance(t, ast.Name))
    declarations: dict[str, Declaration] = {}
    records: dict[str, ast.ClassDef] = {}
    functions: dict[str, ast.FunctionDef] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.FunctionDef):
            functions[stmt.name] = stmt
        if isinstance(stmt, ast.ClassDef) and any(
            ast.unparse(base) == "TypedDict" for base in stmt.bases
        ):
            records[stmt.name] = stmt
        if isinstance(stmt, ast.ClassDef):
            markers = [
                d
                for d in stmt.decorator_list
                if isinstance(d, ast.Call) and ast.unparse(d.func) == "value_type"
            ]
            if not markers:
                continue
            name = stmt.name
            call = markers[0]
        elif (
            isinstance(stmt, ast.Assign)
            and isinstance(stmt.value, ast.Call)
            and ast.unparse(stmt.value.func) == "Widget"
        ):
            if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], ast.Name):
                raise ValueError(f"{pack}.types: Widget requires one named assignment")
            name = stmt.targets[0].id
            call = stmt.value
        else:
            continue
        field = f"{pack}.types.{name}"
        try:
            if names[name] != 1:
                raise ValueError("duplicate declaration")
            if isinstance(stmt, ast.ClassDef):
                if len(stmt.decorator_list) != 1:
                    raise ValueError("expected only @value_type")
                args = _keywords(call, {"version", "validator", "example"})
                version = ast.literal_eval(args["version"])
                if type(version) is not int or version < 1:
                    raise ValueError("version must be a positive integer")
                validator = ast.unparse(args["validator"])
                fn = functions.get(validator)
                if (
                    fn is None
                    or names[validator] != 1
                    or len(fn.args.posonlyargs + fn.args.args) != 2
                    or fn.args.kwonlyargs
                    or fn.args.vararg
                    or fn.args.kwarg
                ):
                    raise ValueError(
                        "validator must reference an earlier function taking value and context"
                    )
                schema = _schema(ast.Name(id=name), records, name, set())
                example = ast.literal_eval(args["example"])
                ScalarValue(value=example)
                check_shape(example, schema, "example")
                declarations[name] = ValueTypeSpec(
                    id=f"{pack}:{name}",
                    version=version,
                    validator=f"{pack}.types:{validator}",
                    example=example,
                    json_schema=schema,
                )
            else:
                declarations[name] = _widget(f"{pack}:{name}", call, declarations, root)
        except (ValueError, TypeError) as exc:
            declarations[name] = f"{field}: {exc}"
    return declarations
