"""Materialize inputs for node execution (PROTOCOL.md section 5, PLAN.md task 3.3)."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from plynx_sdk.protocol import (
    AgentProvider,
    CheckpointAnswer,
    GraphEditPolicy,
    InputDirectoryValue,
    InputFileValue,
    InputsManifest,
    InputValue,
    OutputDirectoryValue,
    OutputFileValue,
    OutputValue,
    ResultDirectoryValue,
    ResultFileValue,
    ResultValue,
    ScalarValue,
    is_typed_answer,
)

from plynx.api_models import CheckpointState
from plynx.cas.blob_store import BlobStore, make_writable
from plynx.cas.ingest import ingest_directory, materialize_directory
from plynx.config import load_workspace_config, resolve_effective_agent_config
from plynx.local_uri import resolve_local_uri
from plynx.registry import OpRegistry
from plynx.workflow.models import NodeRef, NodeSpec


def safe_rmtree(path: Path) -> None:
    """Recursively remove a directory that can contain read-only files."""
    if not path.exists():
        return
    # Only Windows needs this. The mode belongs to the data, so it would also make every other
    # hardlink writable, such as a cached blob.
    if os.name == "nt":
        for root, _, files in os.walk(path):
            for f in files:
                p = Path(root) / f
                with contextlib.suppress(OSError):
                    make_writable(p)
    shutil.rmtree(path)


def materialize_input_file(
    *,
    dst_node_dir: Path,
    port_name: str,
    sha256: str,
    size_bytes: int,
    filename: str,
    blob_store: BlobStore,
) -> InputFileValue:
    """Materialize a single file input from CAS at ``inputs/<port>/<filename>`` as read-only."""
    target = dst_node_dir / "inputs" / port_name / filename
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_file():
        try:
            make_writable(target)
            target.unlink()
        except OSError:
            pass

    blob_store.materialize(sha256, target)
    return InputFileValue(
        path=f"inputs/{port_name}/{filename}",
        sha256=sha256,
        size_bytes=size_bytes,
    )


def materialize_input_directory(
    *,
    dst_node_dir: Path,
    port_name: str,
    result_dir: ResultDirectoryValue,
    blob_store: BlobStore,
) -> InputDirectoryValue:
    """Materialize a directory input from CAS at ``inputs/<port>`` as read-only."""
    target_dir = dst_node_dir / "inputs" / port_name
    if target_dir.exists():
        safe_rmtree(target_dir)

    materialize_directory(result_dir, target_dir, blob_store)
    return InputDirectoryValue(
        path=f"inputs/{port_name}",
        tree_sha256=result_dir.tree_sha256,
        entries=list(result_dir.entries),
    )


def _resolve_expected_port_type(
    port_name: str,
    port_types: Mapping[str, str],
    op_entry: Any,
) -> str | None:
    expected_type = port_types.get(port_name)
    if (
        expected_type is None
        and op_entry is not None
        and op_entry.allow_extra_inputs
        and op_entry.extra_inputs_type is not None
    ):
        return str(op_entry.extra_inputs_type.type)
    return expected_type


def _materialize_node_ref(
    *,
    port_name: str,
    binding: NodeRef,
    dst_node_dir: Path,
    completed_outputs: Mapping[str, Mapping[str, ResultValue | OutputValue]],
    blob_store: BlobStore,
    workspace_root: Path,
) -> InputValue | None:
    src_outs = completed_outputs.get(binding.from_node, {})
    out_val = src_outs.get(binding.output)
    if out_val is None:
        return None

    if isinstance(out_val, ResultFileValue):
        return materialize_input_file(
            dst_node_dir=dst_node_dir,
            port_name=port_name,
            sha256=out_val.sha256,
            size_bytes=out_val.size_bytes,
            filename=out_val.filename,
            blob_store=blob_store,
        )
    if isinstance(out_val, OutputFileValue):
        src_file = (
            workspace_root
            / ".plynx"
            / "runs"
            / dst_node_dir.parent.parent.name
            / "nodes"
            / binding.from_node
            / out_val.path
        )
        sha, size = blob_store.put_file(src_file)
        return materialize_input_file(
            dst_node_dir=dst_node_dir,
            port_name=port_name,
            sha256=sha,
            size_bytes=size,
            filename=src_file.name,
            blob_store=blob_store,
        )
    if isinstance(out_val, ResultDirectoryValue):
        return materialize_input_directory(
            dst_node_dir=dst_node_dir,
            port_name=port_name,
            result_dir=out_val,
            blob_store=blob_store,
        )
    if isinstance(out_val, OutputDirectoryValue):
        src_dir = (
            workspace_root
            / ".plynx"
            / "runs"
            / dst_node_dir.parent.parent.name
            / "nodes"
            / binding.from_node
            / out_val.path
        )
        res_dir = ingest_directory(src_dir, blob_store)
        return materialize_input_directory(
            dst_node_dir=dst_node_dir,
            port_name=port_name,
            result_dir=res_dir,
            blob_store=blob_store,
        )
    if isinstance(out_val, ScalarValue):
        return ScalarValue(value=out_val.value)
    return None


def _materialize_literal_binding(
    *,
    node_id: str,
    port_name: str,
    binding: Any,
    expected_type: str | None,
    dst_node_dir: Path,
    blob_store: BlobStore,
    workspace_root: Path,
) -> InputValue:
    if expected_type == "file" and isinstance(binding, (str, Path)):
        if not str(binding).strip():
            raise FileNotFoundError(f"Input '{node_id}.{port_name}': empty file path")
        raw_path = Path(binding)
        file_path = raw_path if raw_path.is_absolute() else (workspace_root / raw_path).resolve()
        if not file_path.is_file():
            raise FileNotFoundError(f"Input '{node_id}.{port_name}': file not found: {binding}")
        sha, size = blob_store.put_file(file_path, allow_hardlink=False)
        return materialize_input_file(
            dst_node_dir=dst_node_dir,
            port_name=port_name,
            sha256=sha,
            size_bytes=size,
            filename=file_path.name,
            blob_store=blob_store,
        )
    if expected_type == "directory" and isinstance(binding, (str, Path)):
        if not str(binding).strip():
            raise FileNotFoundError(f"Input '{node_id}.{port_name}': empty directory path")
        raw_path = Path(binding)
        dir_path = raw_path if raw_path.is_absolute() else (workspace_root / raw_path).resolve()
        if not dir_path.is_dir():
            raise FileNotFoundError(
                f"Input '{node_id}.{port_name}': directory not found: {binding}"
            )
        res_dir = ingest_directory(dir_path, blob_store, allow_hardlink=False)
        return materialize_input_directory(
            dst_node_dir=dst_node_dir,
            port_name=port_name,
            result_dir=res_dir,
            blob_store=blob_store,
        )
    return ScalarValue(value=binding)


def resolve_own_agent_config(
    node_id: str,
    spec: NodeSpec,
    completed_outputs: Mapping[str, Mapping[str, ResultValue | OutputValue]],
    run_inputs: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """Return the ``provider`` and ``model`` set on the node itself, without inherited values."""
    own: dict[str, str] = {}
    for name, unset in (("provider", AgentProvider.DEFAULT.value), ("model", "")):
        value: Any = spec.inputs.get(name)
        if run_inputs and f"{node_id}.{name}" in run_inputs:
            value = run_inputs[f"{node_id}.{name}"]
        elif isinstance(value, NodeRef):
            output = completed_outputs.get(value.from_node, {}).get(value.output)
            value = output.value if isinstance(output, ScalarValue) else None
        if isinstance(value, str) and value.strip() not in ("", unset):
            own[name] = value.strip()
    return own


def materialize_inputs(
    *,
    node_id: str,
    spec: NodeSpec,
    dst_node_dir: Path,
    completed_outputs: Mapping[str, Mapping[str, ResultValue | OutputValue]],
    blob_store: BlobStore,
    workspace_root: Path,
    registry: OpRegistry | None = None,
    run_inputs: Mapping[str, Any] | None = None,
    input_sources: Mapping[str, str] | None = None,
    answers: Mapping[str, CheckpointAnswer] | None = None,
    db_checkpoints: Sequence[CheckpointState] | None = None,
    workflow_agent_provider: str | AgentProvider | None = None,
    workflow_agent_model: str | None = None,
    cli_agent_provider: str | AgentProvider | None = None,
    cli_agent_model: str | None = None,
) -> InputsManifest:
    """Resolve and materialize all inputs for a node into its ``inputs/`` directory.

    Preserves original file extensions and filenames, makes inputs read-only,
    and returns a validated ``InputsManifest``.
    """
    op_entry = registry.get(spec.op) if registry is not None else None
    port_types: dict[str, str] = {}
    resolved_inputs: dict[str, InputValue] = {}
    implicit_nulls: set[str] = set()
    if op_entry is not None:
        for port in op_entry.inputs:
            port_types[port.name] = port.type
            key = f"{node_id}.{port.name}"
            if port.required or port.name in spec.inputs:
                continue
            if port.default is None:
                # Keep the implicit Python default out of the execution manifest and cache key.
                if input_sources and input_sources.get(key) == "default":
                    implicit_nulls.add(key)
                continue
            if run_inputs and key in run_inputs:
                continue
            resolved_inputs[port.name] = _materialize_literal_binding(
                node_id=node_id,
                port_name=port.name,
                binding=port.default,
                expected_type=port.type,
                dst_node_dir=dst_node_dir,
                blob_store=blob_store,
                workspace_root=workspace_root,
            )

    # 1. Resolve bindings from workflow node spec
    for port_name, binding in spec.inputs.items():
        if isinstance(binding, NodeRef):
            ref_val = _materialize_node_ref(
                port_name=port_name,
                binding=binding,
                dst_node_dir=dst_node_dir,
                completed_outputs=completed_outputs,
                blob_store=blob_store,
                workspace_root=workspace_root,
            )
            if ref_val is not None:
                resolved_inputs[port_name] = ref_val
        elif not (run_inputs and f"{node_id}.{port_name}" in run_inputs):
            expected_type = _resolve_expected_port_type(port_name, port_types, op_entry)
            resolved_inputs[port_name] = _materialize_literal_binding(
                node_id=node_id,
                port_name=port_name,
                binding=binding,
                expected_type=expected_type,
                dst_node_dir=dst_node_dir,
                blob_store=blob_store,
                workspace_root=workspace_root,
            )

    # 2. Overrides from run_inputs (CLI --set, --input)
    if run_inputs:
        prefix = f"{node_id}."
        for key, raw_val in run_inputs.items():
            if key.startswith(prefix) and not (raw_val is None and key in implicit_nulls):
                port_name = key[len(prefix) :]
                expected_type = _resolve_expected_port_type(port_name, port_types, op_entry)
                resolved_inputs[port_name] = _materialize_literal_binding(
                    node_id=node_id,
                    port_name=port_name,
                    binding=raw_val,
                    expected_type=expected_type,
                    dst_node_dir=dst_node_dir,
                    blob_store=blob_store,
                    workspace_root=workspace_root,
                )

    # URI ports retain a scalar reference, including when wired to a string output.
    if op_entry is not None:
        declared_ports = {port.name: port for port in op_entry.inputs}
        for port_name, value in resolved_inputs.items():
            uri_port = declared_ports.get(port_name, op_entry.extra_inputs_type)
            if uri_port is None or uri_port.uri_kind is None:
                continue
            if isinstance(value, ScalarValue) and value.value is None and uri_port.nullable:
                continue
            try:
                resolved_inputs[port_name] = ScalarValue(
                    value=resolve_local_uri(
                        value.value if isinstance(value, ScalarValue) else None,
                        workspace_root,
                        uri_port.uri_kind,
                    )
                )
            except ValueError as exc:
                raise ValueError(f"Input '{node_id}.{port_name}': {exc}") from exc

    # 2b. 4-level provider & model resolution for AgentOp / StageValidatorOp (before cache key)
    effective_graph_edit_policy: GraphEditPolicy | None = spec.allow_graph_edits
    if op_entry is not None and op_entry.agent_role is not None:
        if effective_graph_edit_policy is None:
            effective_graph_edit_policy = op_entry.allow_graph_edits
        from plynx.engine.env import load_dotenv_file

        ws_cfg = load_workspace_config(workspace_root)
        merged_env = dict(os.environ)
        merged_env.update(load_dotenv_file(workspace_root / ".env"))

        bound_node_prov: object = None
        if "provider" in spec.inputs:
            prov_in = resolved_inputs.get("provider")
            bound_node_prov = prov_in.value if isinstance(prov_in, ScalarValue) else None

        bound_node_model: object = None
        if "model" in spec.inputs:
            model_in = resolved_inputs.get("model")
            bound_node_model = model_in.value if isinstance(model_in, ScalarValue) else None

        set_prov = run_inputs.get(f"{node_id}.provider") if run_inputs else None
        set_model = run_inputs.get(f"{node_id}.model") if run_inputs else None

        eff_cli_prov = (
            cli_agent_provider
            if cli_agent_provider is not None
            else (run_inputs.get("__agent_provider__") if run_inputs else None)
        )
        eff_cli_model = (
            cli_agent_model
            if cli_agent_model is not None
            else (run_inputs.get("__agent_model__") if run_inputs else None)
        )

        eff_provider, eff_model = resolve_effective_agent_config(
            workspace_config=ws_cfg,
            workflow_provider=workflow_agent_provider,
            workflow_model=workflow_agent_model,
            cli_provider=eff_cli_prov,
            cli_model=eff_cli_model,
            node_provider=bound_node_prov,
            node_model=bound_node_model,
            set_provider=set_prov,
            set_model=set_model,
            env=merged_env,
        )
        resolved_inputs["provider"] = ScalarValue(value=eff_provider)
        resolved_inputs["model"] = ScalarValue(value=eff_model)

    # 3. Checkpoint answers
    cp_answers: dict[str, CheckpointAnswer] = {}
    if answers:
        prefix = f"{node_id}."
        for key, ans in answers.items():
            if key.startswith(prefix) and not is_typed_answer(ans):
                cp_answers[key[len(prefix) :]] = ans

    if db_checkpoints:
        for cp in db_checkpoints:
            if cp.node_id == node_id and cp.answer is not None:
                cp_answers[cp.checkpoint_id] = (
                    json.loads(cp.answer)
                    if cp.typed
                    else (cp.answers if cp.answers is not None else cp.answer)
                )

    return InputsManifest(
        inputs=resolved_inputs,
        checkpoint_answers=cp_answers,
        allow_graph_edits=effective_graph_edit_policy,
    )
