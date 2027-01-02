"""Static workflow validator (PROTOCOL.md sections 2 & 3)."""

from __future__ import annotations

import graphlib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

from plynx_sdk.protocol import ScalarValue, SideEffect
from plynx_sdk.values import check_shape
from pydantic import ValidationError

from plynx.api_models import (
    InputPortSpec,
    OpEntry,
    OutputPortSpec,
    StageFields,
    StageInputField,
    StageOutputField,
    ValidationIssue,
    WorkflowInputSpec,
)
from plynx.local_uri import parse_local_uri
from plynx.registry import (
    OpRegistry,
    PackRegistry,
    check_pack_description_hygiene,
    find_workspace_root,
    is_direct_builtin_pack,
    read_raw_pack_description,
)
from plynx.workflow.models import (
    REF_STRING_PATTERN,
    STAGE_ID_FOR_VALIDATOR_PATTERN,
    NodeRef,
    StageValidatorSpec,
    Workflow,
    load_workflow,
    stage_validator_node_id,
)


def literal_matches_port_spec(value: Any, port: InputPortSpec) -> tuple[bool, str | None]:
    if value is None:
        if port.required and not port.nullable:
            return False, f"required input '{port.name}' cannot be null"
        if not port.nullable and port.default is not None:
            return False, f"input '{port.name}' cannot be null"
        return True, None

    if port.value_type:
        try:
            ScalarValue(value=value)
            check_shape(value, port.value_type.json_schema, port.name)
        except ValueError as exc:
            return False, str(exc)
        return True, None

    type_ok = False
    if port.type == "str":
        type_ok = isinstance(value, str)
    elif port.type == "int":
        type_ok = isinstance(value, int) and not isinstance(value, bool)
    elif port.type == "float":
        type_ok = isinstance(value, (int, float)) and not isinstance(value, bool)
    elif port.type == "bool":
        type_ok = isinstance(value, bool)
    elif port.type == "json":
        type_ok = isinstance(value, (dict, list))
    elif port.type in ("file", "directory"):
        type_ok = isinstance(value, str)

    if not type_ok:
        return (
            False,
            f"port type mismatch on input '{port.name}': "
            f"expected '{port.type}', got literal '{type(value).__name__}'",
        )

    if port.options is not None and value not in port.options:
        return (
            False,
            f"input '{port.name}' value {value!r} is not in allowed options {port.options}",
        )

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if port.min is not None and value < port.min:
            return (
                False,
                f"input '{port.name}' value {value} is less than minimum {port.min}",
            )
        if port.max is not None and value > port.max:
            return (
                False,
                f"input '{port.name}' value {value} is greater than maximum {port.max}",
            )

    return True, None


def _check_uri_preset(
    value: Any,
    port: InputPortSpec,
    name: str,
    *,
    listed: bool,
    supplied: bool,
) -> tuple[Literal["error", "warning"], str] | None:
    """Check the format of a URI literal. The path may not exist on this machine."""
    if not port.uri_kind or not isinstance(value, str):
        return None
    if not value.strip():
        if listed:
            return "warning", f"empty preset on input '{name}'; remove the line"
        if supplied:
            return None
        return "error", f"empty input '{name}'; set a {port.uri_kind} path or remove the line"
    try:
        parse_local_uri(value, port.uri_kind)
    except ValueError as exc:
        return "error", f"input '{name}': {exc}"
    return None


def ports_compatible(
    src: OutputPortSpec, dst: InputPortSpec | OutputPortSpec
) -> tuple[bool, str | None]:
    if dst.value_type and (
        not src.value_type
        or src.value_type.id != dst.value_type.id
        or src.value_type.version != dst.value_type.version
    ):
        return False, f"expected {dst.value_type.id} version {dst.value_type.version}"
    if src.type != dst.type and not (src.type == "int" and dst.type == "float"):
        return (
            False,
            f"port type mismatch: expected '{dst.type}', got '{src.type}'",
        )
    if (
        dst.type == "file"
        and dst.media is not None
        and src.media is not None
        and dst.media != src.media
    ):
        return (
            False,
            f"port type media mismatch: expected '{dst.media}', got '{src.media}'",
        )
    return True, None


def _iter_unbound_required_ports(
    workflow: Workflow,
    registry: OpRegistry,
) -> Iterator[tuple[str, str, InputPortSpec]]:
    for node_id, node in workflow.nodes.items():
        op_entry = registry.get(node.op)
        if op_entry is None or not op_entry.valid:
            continue
        for port in op_entry.inputs:
            if port.name not in node.inputs and port.required and port.default is None:
                yield node.stage, node_id, port
    for stage_id, stage in workflow.stages.items():
        if stage.validator is None:
            continue
        val_op = registry.get(stage.validator.op)
        if val_op is None or not val_op.valid:
            continue
        val_nid = stage_validator_node_id(stage_id)
        for port in val_op.inputs:
            if port.name not in stage.validator.inputs and port.required and port.default is None:
                yield stage_id, val_nid, port


def get_unbound_run_inputs(
    workflow: Workflow,
    registry: OpRegistry,
) -> list[WorkflowInputSpec]:
    """Return all required input ports that have no default and are not bound in ``workflow``."""
    return [
        WorkflowInputSpec(node_id=node_id, stage_id=stage_id, **port.model_dump())
        for stage_id, node_id, port in _iter_unbound_required_ports(workflow, registry)
    ]


def _resolve_stage_port(
    workflow: Workflow,
    registry: OpRegistry,
    stage_id: str,
    list_name: str,
    ref: str,
) -> tuple[str, InputPortSpec | OutputPortSpec]:
    match = REF_STRING_PATTERN.fullmatch(ref)
    if match is None:
        raise ValueError("expected '$node.port'")
    node_id, port_name = match.groups()
    node = workflow.nodes.get(node_id)
    if node is None:
        raise ValueError(f"missing node '{node_id}'")
    if node.stage != stage_id:
        raise ValueError(f"node '{node_id}' belongs to stage '{node.stage}'")
    op = registry.get(node.op)
    if op is None or not op.valid:
        raise ValueError(f"ports unavailable for op '{node.op}'")

    is_input = list_name == "inputs"
    ports = op.inputs if is_input else op.outputs
    port = next((port for port in ports if port.name == port_name), None)
    if port is None:
        direction = "input" if is_input else "output"
        opposite = op.outputs if is_input else op.inputs
        if any(other.name == port_name for other in opposite):
            raise ValueError(f"wrong direction: '{port_name}' is not an {direction} port")
        raise ValueError(f"unknown {direction} port '{port_name}'")
    if is_input and isinstance(node.inputs.get(port_name), NodeRef):
        raise ValueError("input is already wired in YAML")
    return node_id, port


def _resolve_stage_declarations(
    workflow: Workflow, registry: OpRegistry, issues: list[ValidationIssue]
) -> dict[str, StageFields]:
    fields = {}
    for stage_id, stage in workflow.stages.items():
        stage_fields = StageFields(stage_id=stage_id, inputs=[], outputs=[])
        fields[stage_id] = stage_fields
        for list_name, declarations in (("inputs", stage.inputs), ("outputs", stage.outputs)):
            seen: set[str] = set()
            for declaration in declarations:
                ref = declaration.ref
                try:
                    if ref in seen:
                        raise ValueError("duplicate reference")
                    seen.add(ref)
                    node_id, port = _resolve_stage_port(
                        workflow, registry, stage_id, list_name, ref
                    )
                except ValueError as exc:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            stage_id=stage_id,
                            message=f"Stage '{stage_id}' {list_name} {ref!r}: {exc}",
                        )
                    )
                    continue
                label = declaration.label if declaration.label is not None else port.name
                if isinstance(port, InputPortSpec):
                    node = workflow.nodes[node_id]
                    has_preset = False
                    preset: Any = None
                    if port.name in node.inputs and not isinstance(node.inputs[port.name], NodeRef):
                        raw_preset = node.inputs[port.name]
                        matches, _ = literal_matches_port_spec(raw_preset, port)
                        if matches:
                            has_preset = True
                            preset = raw_preset
                    stage_fields.inputs.append(
                        StageInputField(
                            ref=ref,
                            node_id=node_id,
                            label=label,
                            source="declared",
                            has_preset=has_preset,
                            preset=preset,
                            **port.model_dump(),
                        )
                    )
                else:
                    stage_fields.outputs.append(
                        StageOutputField(ref=ref, node_id=node_id, label=label, **port.model_dump())
                    )
    return fields


STAGE_MAX_RECOMMENDED_INPUTS = 6
STAGE_MAX_RECOMMENDED_OUTPUTS = 3
STAGE_MAX_RECOMMENDED_LABEL_LEN = 40


def _check_stage_field_hygiene(
    workflow: Workflow,
    issues: list[ValidationIssue],
) -> None:
    for stage_id, stage in workflow.stages.items():
        if len(stage.inputs) > STAGE_MAX_RECOMMENDED_INPUTS:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    stage_id=stage_id,
                    message=(
                        f"Stage '{stage_id}' exposes {len(stage.inputs)} stage inputs "
                        f"(> {STAGE_MAX_RECOMMENDED_INPUTS}); keep 1-4 primary run inputs in "
                        f"stages.{stage_id}.inputs and assign defaults on node ports for "
                        "optional knobs"
                    ),
                )
            )
        if len(stage.outputs) > STAGE_MAX_RECOMMENDED_OUTPUTS:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    stage_id=stage_id,
                    message=(
                        f"Stage '{stage_id}' features {len(stage.outputs)} stage outputs "
                        f"(> {STAGE_MAX_RECOMMENDED_OUTPUTS}); feature 1-2 primary deliverables "
                        f"in stages.{stage_id}.outputs (secondary outputs remain available under "
                        "'View all outputs')"
                    ),
                )
            )
        for declaration in (*stage.inputs, *stage.outputs):
            label = declaration.label
            if label is not None and (
                "\n" in label or "\r" in label or len(label) > STAGE_MAX_RECOMMENDED_LABEL_LEN
            ):
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        stage_id=stage_id,
                        message=(
                            f"Stage '{stage_id}' label for {declaration.ref!r} is "
                            f"{len(label)} chars (or multiline); use a concise 2-4 word label "
                            "(<= 28 chars)"
                        ),
                    )
                )


def get_stage_fields(workflow: Workflow, registry: OpRegistry) -> list[StageFields]:
    """Describe valid authored fields and unbound required inputs."""
    fields = _resolve_stage_declarations(workflow, registry, [])
    declared_refs = {field.ref for stage_fields in fields.values() for field in stage_fields.inputs}
    for stage_id, node_id, port in _iter_unbound_required_ports(workflow, registry):
        ref = f"${node_id}.{port.name}"
        if ref not in declared_refs:
            fields[stage_id].inputs.append(
                StageInputField(
                    ref=ref,
                    node_id=node_id,
                    label=port.name,
                    source="required",
                    **port.model_dump(),
                )
            )
    return list(fields.values())


def _resolve_node_ops(
    workflow: Workflow,
    registry: OpRegistry,
    issues: list[ValidationIssue],
) -> dict[str, OpEntry]:
    node_ops: dict[str, OpEntry] = {}
    for node_id, node in workflow.nodes.items():
        op_entry = registry.get(node.op)
        if op_entry is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=node_id,
                    message=f"Node '{node_id}': unknown op '{node.op}'",
                )
            )
            continue
        if not op_entry.valid:
            reason = op_entry.error or "invalid op declaration"
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=node_id,
                    message=f"Node '{node_id}': invalid op '{node.op}': {reason}",
                )
            )
            continue
        if op_entry.side_effects == SideEffect.WRITE and op_entry.cacheable:
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=node_id,
                    message=(
                        f"Node '{node_id}': op '{node.op}' declares side_effects='write' "
                        "with cacheable=True; side-effecting write ops must set cacheable=False"
                    ),
                )
            )
        if node.allow_graph_edits is not None and op_entry.agent_role is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=node_id,
                    message=(
                        f"Node '{node_id}': 'allow_graph_edits' is only supported on "
                        f"AgentOp / StageValidatorOp operations (got '{node.op}')"
                    ),
                )
            )
        node_ops[node_id] = op_entry
    return node_ops


def _validate_stage_validators(
    workflow: Workflow,
    registry: OpRegistry,
    node_ops: dict[str, OpEntry],
    stage_index: dict[str, int],
    run_inputs: dict[str, Any] | None,
    issues: list[ValidationIssue],
) -> list[OpEntry]:
    validator_ops: list[OpEntry] = []
    for stage_id, stage in workflow.stages.items():
        val_spec: StageValidatorSpec | None = stage.validator
        if val_spec is None:
            continue
        val_nid = stage_validator_node_id(stage_id)
        if not STAGE_ID_FOR_VALIDATOR_PATTERN.match(stage_id):
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=val_nid,
                    message=(
                        f"Stage '{stage_id}': stage ID with validator must match "
                        "^[a-zA-Z0-9][a-zA-Z0-9_-]*$"
                    ),
                )
            )
        op_entry = registry.get(val_spec.op)
        if op_entry is None:
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=val_nid,
                    message=f"Stage '{stage_id}' validator: unknown op '{val_spec.op}'",
                )
            )
            continue
        if not op_entry.valid:
            reason = op_entry.error or "invalid op declaration"
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=val_nid,
                    message=(f"Stage '{stage_id}' validator: invalid op '{val_spec.op}': {reason}"),
                )
            )
            continue
        if op_entry.agent_role not in ("validator", "agent"):
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=val_nid,
                    message=(
                        f"Stage '{stage_id}' validator: op '{val_spec.op}' must be a "
                        "StageValidatorOp or AgentOp"
                    ),
                )
            )
            continue

        validator_ops.append(op_entry)
        dst_inputs = {port.name: port for port in op_entry.inputs}

        for port in op_entry.inputs:
            if port.name in val_spec.inputs:
                continue
            bound = bool(run_inputs and f"{val_nid}.{port.name}" in run_inputs)
            if not bound and port.required and port.default is None:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        node_id=val_nid,
                        message=(
                            f"Stage '{stage_id}' validator: unbound run input "
                            f"'{port.name}' (type '{port.type}')"
                        ),
                    )
                )

        for port_name, val in val_spec.inputs.items():
            dst_port = dst_inputs.get(port_name)
            if dst_port is None:
                if op_entry.allow_extra_inputs:
                    dst_port = op_entry.extra_inputs_type
                else:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=val_nid,
                            message=(
                                f"Stage '{stage_id}' validator: unknown input port "
                                f"'{port_name}' for op '{val_spec.op}'"
                            ),
                        )
                    )
            if isinstance(val, NodeRef):
                src_nid = val.from_node
                if src_nid not in workflow.nodes:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=val_nid,
                            message=(
                                f"Stage '{stage_id}' validator: input '{port_name}' "
                                f"references missing node '{src_nid}'"
                            ),
                        )
                    )
                    continue
                src_stage = workflow.nodes[src_nid].stage
                if stage_index[stage_id] < stage_index[src_stage]:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=val_nid,
                            message=(
                                f"Stage '{stage_id}' validator: backward stage edge "
                                f"from node '{src_nid}' (stage '{src_stage}')"
                            ),
                        )
                    )
                src_op = node_ops.get(src_nid)
                if src_op is not None:
                    src_outputs = {p.name: p for p in src_op.outputs}
                    src_port = src_outputs.get(val.output)
                    if src_port is None:
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                node_id=val_nid,
                                message=(
                                    f"Stage '{stage_id}' validator: input '{port_name}' "
                                    f"references unknown output '{val.output}' on '{src_nid}'"
                                ),
                            )
                        )
                    elif dst_port is not None:
                        compatible, mismatch_reason = ports_compatible(src_port, dst_port)
                        if not compatible:
                            issues.append(
                                ValidationIssue(
                                    severity="error",
                                    node_id=val_nid,
                                    message=(
                                        f"Stage '{stage_id}' validator: {mismatch_reason} "
                                        f"on input '{port_name}' from '{src_nid}.{val.output}'"
                                    ),
                                )
                            )
            elif dst_port is not None:
                matches, err_msg = literal_matches_port_spec(val, dst_port)
                if not matches:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=val_nid,
                            message=f"Stage '{stage_id}' validator: {err_msg}",
                        )
                    )
                elif problem := _check_uri_preset(
                    val,
                    dst_port,
                    port_name,
                    listed=False,
                    supplied=bool(run_inputs and f"{val_nid}.{port_name}" in run_inputs),
                ):
                    issues.append(
                        ValidationIssue(
                            severity=problem[0],
                            node_id=val_nid,
                            message=f"Stage '{stage_id}' validator: {problem[1]}",
                        )
                    )
    return validator_ops


_PATH_LIKE_STR_OUTPUT_NAMES = frozenset(
    {
        "path",
        "filepath",
        "file_path",
        "output_path",
        "out_path",
        "dir_path",
    }
)
_PATH_LIKE_STR_OUTPUT_SUFFIXES = ("_path", "_filepath", "_dir")


def _check_path_like_str_outputs(
    node_ops: dict[str, OpEntry],
    issues: list[ValidationIssue],
) -> None:
    for node_id, op_entry in node_ops.items():
        if op_entry.pack == "standard_io":
            continue
        for out_port in op_entry.outputs:
            if out_port.type != "str" or out_port.media is not None:
                continue
            lower_name = out_port.name.lower()
            if lower_name in _PATH_LIKE_STR_OUTPUT_NAMES or lower_name.endswith(
                _PATH_LIKE_STR_OUTPUT_SUFFIXES
            ):
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        node_id=node_id,
                        message=(
                            f"Node '{node_id}': output port '{out_port.name}' on '{op_entry.id}' "
                            "is a raw 'str' path; use a typed CAS output annotation "
                            "(TextFile, MarkdownFile, JsonFile, CsvFile, ImageFile, Path, or "
                            "Directory) so PLynx caches and previews the artifact"
                        ),
                    )
                )


def _check_pack_lockfiles(
    node_ops: dict[str, OpEntry],
    registry: OpRegistry,
    issues: list[ValidationIssue],
) -> None:
    discovered_packs: dict[str, Path] = getattr(registry, "discovered_packs", {})
    checked_packs: set[str] = set()
    for op_entry in node_ops.values():
        pack_name = op_entry.pack
        if pack_name in checked_packs:
            continue
        checked_packs.add(pack_name)
        pack_dir = discovered_packs.get(pack_name)
        if pack_dir is None or is_direct_builtin_pack(pack_dir):
            continue
        if not (pack_dir / "uv.lock").is_file():
            issues.append(
                ValidationIssue(
                    severity="warning",
                    node_id=None,
                    message=f"Pack '{pack_name}' is missing 'uv.lock' (reproducibility hazard)",
                )
            )
        if (pack_dir / "pyproject.toml").is_file():
            desc_warning = check_pack_description_hygiene(
                pack_name, read_raw_pack_description(pack_dir)
            )
            if desc_warning is not None:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        node_id=None,
                        message=desc_warning,
                    )
                )


def _stage_input_refs(workflow: Workflow) -> set[str]:
    return {declared.ref for stage in workflow.stages.values() for declared in stage.inputs}


def _check_unbound_inputs(
    workflow: Workflow,
    node_ops: dict[str, OpEntry],
    run_inputs: dict[str, Any] | None,
    issues: list[ValidationIssue],
) -> None:
    listed = _stage_input_refs(workflow)
    for node_id, node in workflow.nodes.items():
        dst_op = node_ops.get(node_id)
        if dst_op is None:
            continue
        for port in dst_op.inputs:
            if port.name in node.inputs:
                continue
            # A stage asks for a listed reference, so there is nothing to write in YAML.
            if port.uri_kind and f"${node_id}.{port.name}" in listed:
                continue
            bound_in_run_inputs = bool(run_inputs and f"{node_id}.{port.name}" in run_inputs)
            if not bound_in_run_inputs and port.required and port.default is None:
                issues.append(
                    ValidationIssue(
                        severity="warning",
                        node_id=node_id,
                        message=(
                            f"Node '{node_id}': unbound run input '{port.name}' "
                            f"(type '{port.type}')"
                        ),
                    )
                )


def _validate_node_inputs(
    workflow: Workflow,
    node_ops: dict[str, OpEntry],
    stage_index: dict[str, int],
    dep_graph: dict[str, set[str]],
    run_inputs: dict[str, Any] | None,
    issues: list[ValidationIssue],
) -> None:
    listed = _stage_input_refs(workflow)
    for node_id, node in workflow.nodes.items():
        dst_op = node_ops.get(node_id)
        dst_inputs: dict[str, InputPortSpec] = (
            {port.name: port for port in dst_op.inputs} if dst_op is not None else {}
        )

        for port_name, val in node.inputs.items():
            dst_port = dst_inputs.get(port_name)
            if dst_op is not None and dst_port is None:
                if dst_op.allow_extra_inputs:
                    dst_port = dst_op.extra_inputs_type
                else:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=node_id,
                            message=(
                                f"Node '{node_id}': unknown input port '{port_name}' "
                                f"for op '{node.op}'"
                            ),
                        )
                    )

            if isinstance(val, NodeRef):
                src_node_id = val.from_node
                if src_node_id not in workflow.nodes:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=node_id,
                            message=(
                                f"Node '{node_id}': input '{port_name}' references "
                                f"missing node '{src_node_id}'"
                            ),
                        )
                    )
                    continue

                dep_graph[node_id].add(src_node_id)

                src_stage = workflow.nodes[src_node_id].stage
                dst_stage = node.stage
                if stage_index[dst_stage] < stage_index[src_stage]:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=node_id,
                            message=(
                                f"Node '{node_id}': backward stage edge from node "
                                f"'{src_node_id}' (stage '{src_stage}') to node "
                                f"'{node_id}' (stage '{dst_stage}')"
                            ),
                        )
                    )

                src_op = node_ops.get(src_node_id)
                if src_op is not None:
                    src_outputs = {port.name: port for port in src_op.outputs}
                    src_port = src_outputs.get(val.output)
                    if src_port is None:
                        issues.append(
                            ValidationIssue(
                                severity="error",
                                node_id=node_id,
                                message=(
                                    f"Node '{node_id}': input '{port_name}' references "
                                    f"unknown output '{val.output}' on node '{src_node_id}'"
                                ),
                            )
                        )
                    elif dst_port is not None:
                        compatible, mismatch_reason = ports_compatible(src_port, dst_port)
                        if not compatible:
                            issues.append(
                                ValidationIssue(
                                    severity="error",
                                    node_id=node_id,
                                    message=(
                                        f"Node '{node_id}': {mismatch_reason} on input "
                                        f"'{port_name}' from '{src_node_id}.{val.output}'"
                                    ),
                                )
                            )
            elif dst_port is not None:
                matches, err_msg = literal_matches_port_spec(val, dst_port)
                if not matches:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            node_id=node_id,
                            message=f"Node '{node_id}': {err_msg}",
                        )
                    )
                elif node.meta and node.meta.superseded_by:
                    continue  # A replaced node never starts.
                elif problem := _check_uri_preset(
                    val,
                    dst_port,
                    port_name,
                    listed=f"${node_id}.{port_name}" in listed,
                    supplied=bool(run_inputs and f"{node_id}.{port_name}" in run_inputs),
                ):
                    issues.append(
                        ValidationIssue(
                            severity=problem[0],
                            node_id=node_id,
                            message=f"Node '{node_id}': {problem[1]}",
                        )
                    )


def _check_side_effect_gates(
    workflow: Workflow,
    node_ops: dict[str, OpEntry],
    stage_index: dict[str, int],
    dep_graph: dict[str, set[str]],
    issues: list[ValidationIssue],
) -> None:
    stage_order = list(workflow.stages.keys())
    ancestors: dict[str, set[str]] = {}
    for nid in workflow.nodes:
        visited: set[str] = set()
        stack = list(dep_graph.get(nid, ()))
        while stack:
            cur = stack.pop()
            if cur in visited or cur == nid:
                continue
            visited.add(cur)
            stack.extend(dep_graph.get(cur, ()))
        ancestors[nid] = visited

    for node_id, node in workflow.nodes.items():
        dst_op = node_ops.get(node_id)
        if dst_op is None or dst_op.side_effects != SideEffect.WRITE:
            continue

        w_stage_idx = stage_index[node.stage]
        prior_gate_indices = [
            idx
            for idx, sid in enumerate(stage_order[:w_stage_idx])
            if workflow.stages[sid].require_approval
        ]
        if not prior_gate_indices:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    node_id=node_id,
                    message=(
                        f"Node '{node_id}' ('{node.op}') has external write side effects "
                        "(side_effects='write') without a preceding stage "
                        "'require_approval: true' gate"
                    ),
                )
            )
            continue

        latest_gate_idx = max(prior_gate_indices)
        unguarded_upstream = [
            u_nid
            for u_nid in sorted(ancestors[node_id])
            if stage_index[workflow.nodes[u_nid].stage] > latest_gate_idx
            and (
                stage_index[workflow.nodes[u_nid].stage] < w_stage_idx
                or (
                    node_ops.get(u_nid) is not None
                    and node_ops[u_nid].side_effects != SideEffect.NONE
                )
            )
        ]
        if unguarded_upstream:
            upstream_list = ", ".join(f"'{u}'" for u in unguarded_upstream)
            issues.append(
                ValidationIssue(
                    severity="warning",
                    node_id=node_id,
                    message=(
                        f"Node '{node_id}' ('{node.op}') has external write side effects "
                        f"(side_effects='write') fed by unapproved upstream node(s) "
                        f"{upstream_list} after the last 'require_approval: true' gate"
                    ),
                )
            )


def validate_workflow(
    workflow: Workflow,
    registry: OpRegistry,
    *,
    run_inputs: dict[str, Any] | None = None,
) -> list[ValidationIssue]:
    """Validate ``workflow`` against ``registry`` and return all validation issues."""
    issues: list[ValidationIssue] = []
    stage_index = {stage_id: idx for idx, stage_id in enumerate(workflow.stages.keys())}

    node_ops = _resolve_node_ops(workflow, registry, issues)
    _resolve_stage_declarations(workflow, registry, issues)
    _check_stage_field_hygiene(workflow, issues)
    validator_ops = _validate_stage_validators(
        workflow, registry, node_ops, stage_index, run_inputs, issues
    )
    all_ops_for_locks = dict(node_ops)
    for idx, v_op in enumerate(validator_ops):
        all_ops_for_locks[f"__val__{idx}"] = v_op
    _check_pack_lockfiles(all_ops_for_locks, registry, issues)
    _check_path_like_str_outputs(node_ops, issues)
    _check_unbound_inputs(workflow, node_ops, run_inputs, issues)

    dep_graph: dict[str, set[str]] = {node_id: set() for node_id in workflow.nodes}
    _validate_node_inputs(workflow, node_ops, stage_index, dep_graph, run_inputs, issues)

    sorter = graphlib.TopologicalSorter(dep_graph)
    try:
        sorter.prepare()
    except graphlib.CycleError as exc:
        cycle_nodes: list[str] = list(exc.args[1]) if len(exc.args) > 1 else []
        culprit = cycle_nodes[0] if cycle_nodes else next(iter(workflow.nodes), "")
        cycle_display = " -> ".join(reversed(cycle_nodes)) if cycle_nodes else "cycle"
        issues.append(
            ValidationIssue(
                severity="error",
                node_id=culprit or None,
                message=f"Node '{culprit}': cycle detected ({cycle_display})",
            )
        )
    else:
        _check_side_effect_gates(workflow, node_ops, stage_index, dep_graph, issues)

    return issues


def validate_workflow_file(
    path: Path,
    registry: OpRegistry | None = None,
    *,
    run_inputs: dict[str, Any] | None = None,
    workspace_root: Path | None = None,
) -> list[ValidationIssue]:
    """Load and validate a workflow YAML file, returning any parse or validation issues."""
    if registry is None:
        ws_root = (workspace_root or find_workspace_root()).resolve()
        reg: OpRegistry = PackRegistry(ws_root)
    else:
        reg = registry
    try:
        workflow = load_workflow(path)
    except ValidationError as exc:
        issues: list[ValidationIssue] = []
        for err in exc.errors():
            loc_parts = [str(part) for part in err.get("loc", ())]
            node_id: str | None = None
            if len(loc_parts) >= 2 and loc_parts[0] == "nodes":
                node_id = loc_parts[1]
            prefix = f"Node '{node_id}': " if node_id else ""
            if len(loc_parts) >= 3 and loc_parts[0] == "stages":
                prefix = f"Stage '{loc_parts[1]}' {'.'.join(loc_parts[2:])}: "
            issues.append(
                ValidationIssue(
                    severity="error",
                    node_id=node_id,
                    message=f"{prefix}{err.get('msg', str(exc))}",
                )
            )
        return issues or [ValidationIssue(severity="error", message=str(exc))]
    except (ValueError, OSError) as exc:
        return [ValidationIssue(severity="error", message=str(exc))]

    return validate_workflow(workflow, reg, run_inputs=run_inputs)
