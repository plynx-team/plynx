"""Named JSON records and port-local renderer declarations."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from types import UnionType
from typing import Any, TypeVar, Union, get_args, get_origin, get_type_hints, is_typeddict

_Record = TypeVar("_Record", bound=type)
PRIMITIVES = {"str": "string", "int": "integer", "float": "number", "bool": "boolean"}


def record_schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _runtime_schema(annotation: Any, _seen: frozenset[str] = frozenset()) -> dict[str, Any]:
    if is_typeddict(annotation):
        name = getattr(annotation, "__qualname__", annotation.__name__)
        if name in _seen:
            raise ValueError(f"Recursive TypedDict is not supported: {name}")
        next_seen = _seen | {name}
        return record_schema(
            {k: _runtime_schema(v, next_seen) for k, v in get_type_hints(annotation).items()}
        )
    if get_origin(annotation) is list:
        return {"type": "array", "items": _runtime_schema(get_args(annotation)[0], _seen)}
    if get_origin(annotation) in (UnionType, Union):
        types: list[str] = []
        for item in get_args(annotation):
            item_name = getattr(item, "__name__", None)
            if item_name not in PRIMITIVES:
                raise ValueError(f"Unsupported union member type: {item!r}")
            types.append(PRIMITIVES[item_name])
        deduped = list(dict.fromkeys(types))
        return {"type": deduped[0] if len(deduped) == 1 else deduped}
    ann_name = getattr(annotation, "__name__", None)
    if ann_name not in PRIMITIVES:
        raise ValueError(f"Unsupported value field type: {annotation!r}")
    return {"type": PRIMITIVES[ann_name]}


def check_shape(value: Any, schema: dict[str, Any], path: str) -> None:
    kind = schema["type"]
    if kind == "object" and isinstance(value, dict):
        properties = schema["properties"]
        for name, sub in properties.items():
            if name not in value:
                raise ValueError(f"{path}.{name}: missing required field")
            check_shape(value[name], sub, f"{path}.{name}")
        for name in value.keys() - properties.keys():
            raise ValueError(f"{path}.{name}: unknown field")
        return
    if kind == "array" and isinstance(value, list):
        for index, item in enumerate(value):
            check_shape(item, schema["items"], f"{path}[{index}]")
        return
    allowed = {"integer": (int,), "number": (int, float), "string": (str,), "boolean": (bool,)}
    kinds = [kind] if isinstance(kind, str) else kind
    if not any(type(value) in allowed.get(option, ()) for option in kinds):
        raise ValueError(f"{path}: expected {' or '.join(kinds)}, got {type(value).__name__}")


@dataclass(frozen=True)
class ValueDeclaration:
    version: int
    validator: Callable[..., None]
    example: Any
    json_schema: dict[str, Any]


def validate_value(
    value: Any,
    schema: dict[str, Any],
    validator: Callable[..., None],
    context: dict[str, Any],
    path: str,
) -> None:
    from plynx_sdk.protocol import ScalarValue

    ScalarValue(value)
    check_shape(value, schema, path)
    validator(deepcopy(value), deepcopy(context))


def value_type(
    *, version: int, validator: Callable[..., None], example: Any
) -> Callable[[_Record], _Record]:
    """Mark a total TypedDict as one JSON port. The validator receives value and context."""

    def declare(record: _Record) -> _Record:
        declaration = ValueDeclaration(version, validator, example, _runtime_schema(record))
        record.__plynx_value__ = declaration  # type: ignore[attr-defined]
        return record

    return declare


@dataclass(frozen=True)
class Widget:
    """Declare view assets for a named value. Full views can opt into `confirm_edits`."""

    value: type
    versions: list[int]
    views: dict[str, dict[str, str | bool]]
    context: dict[str, Any] = field(default_factory=dict)
