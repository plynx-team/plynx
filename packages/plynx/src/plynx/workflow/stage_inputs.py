"""Validate stage forms before creating a run or resolving an input gate."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from fractions import Fraction
from pathlib import Path
from typing import Any

from plynx_sdk.protocol import ProtocolError, ScalarValue

from plynx.api_models import (
    InputPortSpec,
    InputReviewMode,
    InputSource,
    StageFields,
    StageInputField,
)
from plynx.local_uri import resolve_local_uri
from plynx.workflow.validator import literal_matches_port_spec


class StageInputError(ValueError):
    def __init__(self, fields: dict[str, str]) -> None:
        self.fields = fields
        super().__init__(", ".join(f"{key}: {message}" for key, message in fields.items()))


def field_error(field: InputPortSpec, value: Any, root: Path) -> str | None:
    if value is None:
        return None if field.nullable else "This input cannot be null"
    valid, message = literal_matches_port_spec(value, field)
    if not valid:
        return message
    try:
        ScalarValue(value=value)
    except ProtocolError as exc:
        return str(exc)
    if field.step and field.type in ("int", "float"):
        offset = Fraction(str(value)) - Fraction(str(field.min or 0))
        if offset % Fraction(str(field.step)):
            return f"Expected increments of {field.step} from {field.min or 0}"
    if field.uri_kind:
        try:
            resolve_local_uri(value, root, field.uri_kind)
        except ValueError as exc:
            return str(exc)
    if field.type in ("file", "directory"):
        try:
            path = root / value
            exists = path.is_file() if field.type == "file" else path.is_dir()
        except (OSError, ValueError):
            exists = False
        if not value.strip() or not exists:
            return f"Expected an existing {field.type} path"
    return None


def needs_value(field: StageInputField, values: Mapping[str, Any]) -> bool:
    """Whether a stage must ask for ``field``: no saved value and nothing to fall back on.

    An empty ``FileUri`` or ``DirectoryUri`` preset is not a value.
    """
    if field.ref[1:] in values:
        return False
    if field.has_preset:
        preset = field.preset
        return bool(field.uri_kind) and isinstance(preset, str) and not preset.strip()
    return field.required


def resolve_stage_inputs(
    fields: Sequence[StageInputField],
    submitted: Mapping[str, Any],
    existing: Mapping[str, Any],
    root: Path,
    *,
    source: InputSource,
    allow_missing: bool = False,
) -> tuple[dict[str, Any], dict[str, InputSource]]:
    editable = {field.ref[1:]: field for field in fields}
    errors = {key: "Not editable in this stage" for key in submitted.keys() - editable.keys()}
    values = {}
    sources: dict[str, InputSource] = {}
    for key, field in editable.items():
        if key in submitted:
            value = submitted[key]
            sources[key] = source
        elif key in existing:
            value = existing[key]
        elif allow_missing and needs_value(field, existing):
            continue
        elif field.has_preset:
            value = field.preset
            sources[key] = "preset"
        elif not field.required:
            value = field.default
            sources[key] = "default"
        else:
            errors[key] = "This input is required"
            continue
        error = field_error(field, value, root)
        if error:
            errors[key] = error
        values[key] = value
    if errors:
        raise StageInputError(errors)
    return values, sources


def launch_inputs(
    stages: Sequence[StageFields],
    supplied: dict[str, Any],
    root: Path,
    source: InputSource,
    reviewed_stage: str | None,
    mode: InputReviewMode,
) -> tuple[dict[str, Any], dict[str, InputSource]]:
    """Keep explicit launch overrides. A stage form may only edit its own fields."""
    values = dict(supplied)
    sources = {key: source for key in supplied}
    if reviewed_stage is not None and (not stages or stages[0].stage_id != reviewed_stage):
        raise StageInputError({"reviewed_stage": "Expected the first workflow stage"})
    for stage in stages:
        reviewed = stage.stage_id == reviewed_stage
        if mode == "review" and not reviewed:
            # Future stages resolve their defaults when the operator starts them.
            continue
        submitted = (
            supplied
            if reviewed
            else {f.ref[1:]: supplied[f.ref[1:]] for f in stage.inputs if f.ref[1:] in supplied}
        )
        resolved, origins = resolve_stage_inputs(
            stage.inputs, submitted, {}, root, source=source, allow_missing=not reviewed
        )
        values.update(resolved)
        sources.update(origins)
    return values, sources
