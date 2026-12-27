"""Workflow discovery, reading, validation, and saving routes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import MutableMapping
from io import StringIO
from pathlib import Path
from typing import Any

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from plynx_sdk.protocol import AgentProvider
from ruamel.yaml import YAML

from plynx.api_models import (
    ApiErrorDetail,
    ApiErrorResponse,
    StageFields,
    ValidateWorkflowRequest,
    ValidateWorkflowResponse,
    WorkflowDocument,
    WorkflowInputSpec,
    WorkflowLayout,
    WorkflowListItem,
)
from plynx.config import load_workspace_config
from plynx.server.state import ServerStateDep, error_response
from plynx.store import atomic_write_text
from plynx.workflow.models import NodeRef, Workflow, load_workflow
from plynx.workflow.validator import get_stage_fields, get_unbound_run_inputs, validate_workflow

router = APIRouter()


def discover_workflows(workspace_root: Path) -> list[WorkflowListItem]:
    """Discover YAML workflow files configured in ``workspace_root``."""
    config = load_workspace_config(workspace_root)
    wf_dir_names: list[str] = config.workflows

    items: list[WorkflowListItem] = []
    seen_paths: set[str] = set()

    for dir_name in wf_dir_names:
        wf_dir = (workspace_root / dir_name).resolve()
        if not wf_dir.is_dir():
            continue
        for ext in ("*.yaml", "*.yml"):
            for candidate in sorted(wf_dir.rglob(ext)):
                if candidate.name.startswith((".", "#")):
                    continue
                try:
                    rel_path = candidate.resolve().relative_to(workspace_root.resolve()).as_posix()
                except ValueError:
                    rel_path = candidate.as_posix()
                if rel_path in seen_paths:
                    continue
                try:
                    wf = load_workflow(candidate)
                    name = wf.name or candidate.stem
                    stage_count = len(wf.stages)
                    items.append(
                        WorkflowListItem(
                            path=rel_path,
                            name=name,
                            stage_count=stage_count,
                        )
                    )
                    seen_paths.add(rel_path)
                except Exception:
                    continue

    items.sort(key=lambda it: it.path)
    return items


def _inputs_to_yaml_dict(inputs: dict[str, Any]) -> dict[str, Any]:
    inputs_out: dict[str, Any] = {}
    for port, val in inputs.items():
        if isinstance(val, NodeRef):
            inputs_out[port] = f"${val.from_node}.{val.output}"
        elif isinstance(val, str) and val.startswith("$"):
            inputs_out[port] = f"${val}"
        else:
            inputs_out[port] = val
    return inputs_out


def workflow_to_dict(wf: Workflow) -> dict[str, Any]:
    """Convert a ``Workflow`` model into a canonical YAML-serializable dictionary."""
    out: dict[str, Any] = {"version": wf.version}
    if wf.name:
        out["name"] = wf.name
    if wf.description:
        out["description"] = wf.description
    if wf.concurrency is not None:
        out["concurrency"] = wf.concurrency
    if wf.max_injected_nodes is not None:
        out["max_injected_nodes"] = wf.max_injected_nodes
    if wf.agent is not None and (
        wf.agent.provider != AgentProvider.DEFAULT
        or wf.agent.model != ""
        or wf.agent.max_injected_nodes is not None
    ):
        agent_out: dict[str, Any] = {"provider": wf.agent.provider.value}
        if wf.agent.model:
            agent_out["model"] = wf.agent.model
        if wf.agent.max_injected_nodes is not None:
            agent_out["max_injected_nodes"] = wf.agent.max_injected_nodes
        out["agent"] = agent_out

    custom_stages: dict[str, Any] = {}
    for sid, stage in wf.stages.items():
        if (
            sid == "main"
            and len(wf.stages) == 1
            and not stage.require_approval
            and stage.validator is None
            and not stage.inputs
            and not stage.outputs
            and (stage.title in (None, "Workflow"))
        ):
            continue
        s_data: dict[str, Any] = {}
        if stage.title and stage.title != sid:
            s_data["title"] = stage.title
        if stage.require_approval:
            s_data["require_approval"] = True
        if stage.inputs:
            s_data["inputs"] = [entry.model_dump(exclude_none=True) for entry in stage.inputs]
        if stage.outputs:
            s_data["outputs"] = [entry.model_dump(exclude_none=True) for entry in stage.outputs]
        if stage.validator is not None:
            val_data: dict[str, Any] = {
                "op": stage.validator.op,
                "mode": stage.validator.mode.value,
                "allow_graph_edits": stage.validator.allow_graph_edits.value,
            }
            val_inputs = _inputs_to_yaml_dict(stage.validator.inputs)
            if val_inputs:
                val_data["inputs"] = val_inputs
            s_data["validator"] = val_data
        custom_stages[sid] = s_data
    if custom_stages:
        out["stages"] = custom_stages

    nodes_out: dict[str, Any] = {}
    for nid, node in wf.nodes.items():
        n_data: dict[str, Any] = {"op": node.op}
        if node.title:
            n_data["title"] = node.title
        if node.stage and node.stage != "main":
            n_data["stage"] = node.stage
        if node.allow_graph_edits is not None:
            n_data["allow_graph_edits"] = node.allow_graph_edits.value
        inputs_out = _inputs_to_yaml_dict(node.inputs)
        if inputs_out:
            n_data["inputs"] = inputs_out
        if node.meta is not None:
            meta_dict = node.meta.model_dump(exclude_none=True)
            if meta_dict:
                n_data["meta"] = meta_dict
        nodes_out[nid] = n_data
    out["nodes"] = nodes_out
    return out


def dump_workflow_yaml(wf: Workflow) -> bytes:
    """Serialize a ``Workflow`` model to UTF-8 YAML bytes."""
    yaml = YAML()
    yaml.preserve_quotes = True
    buf = StringIO()
    yaml.dump(workflow_to_dict(wf), buf)
    return buf.getvalue().encode("utf-8")


def _render_workflow_yaml(wf_candidate: Path, workflow: Workflow) -> str:
    """Render ``workflow`` as YAML, preserving comments and formatting when editing existing files."""
    yaml = YAML()
    yaml.preserve_quotes = True
    existing_wf = None
    if wf_candidate.is_file():
        try:
            existing_wf = load_workflow(wf_candidate)
            if (
                existing_wf == workflow
                and list(existing_wf.stages) == list(workflow.stages)
                and list(existing_wf.nodes) == list(workflow.nodes)
            ):
                data = yaml.load(wf_candidate.read_text(encoding="utf-8"))
                buf = StringIO()
                yaml.dump(data, buf)
                return buf.getvalue()
        except Exception:
            pass

        try:
            data = yaml.load(wf_candidate.read_text(encoding="utf-8"))
            new_dict = workflow_to_dict(workflow)
            if isinstance(data, MutableMapping):
                for k, v in new_dict.items():
                    if (
                        k == "stages"
                        and k in data
                        and existing_wf is not None
                        and existing_wf.stages == workflow.stages
                        and list(existing_wf.stages) == list(workflow.stages)
                    ):
                        continue
                    data[k] = v
                for k in list(data.keys()):
                    if k not in new_dict:
                        del data[k]
            else:
                data = new_dict
            buf = StringIO()
            yaml.dump(data, buf)
            return buf.getvalue()
        except Exception:
            pass

    new_dict = workflow_to_dict(workflow)
    buf = StringIO()
    yaml.dump(new_dict, buf)
    return buf.getvalue()


@router.get("/workflows", response_model=list[WorkflowListItem])
async def list_workflows_endpoint(
    state: ServerStateDep,
) -> list[WorkflowListItem]:
    """Return list of discovered workflow files in the workspace."""
    return await asyncio.to_thread(discover_workflows, state.workspace_root)


async def _read_workflow(path: str, state: ServerStateDep) -> tuple[Path, Workflow] | JSONResponse:
    wf_candidate = (state.workspace_root / path).resolve()
    try:
        wf_candidate.relative_to(state.workspace_root)
    except ValueError:
        return error_response(
            400,
            "invalid_workflow_path",
            "workflow path must stay inside the workspace root",
        )
    if not wf_candidate.is_file():
        return error_response(404, "workflow_not_found", f"Workflow file not found: {path}")
    try:
        return wf_candidate, await asyncio.to_thread(load_workflow, wf_candidate)
    except Exception as exc:
        return error_response(400, "invalid_workflow", str(exc))


@router.get("/workflows/{path:path}/inputs", response_model=list[WorkflowInputSpec])
async def get_workflow_inputs(path: str, state: ServerStateDep) -> Any:
    """Return run inputs still unbound for the given workflow path."""
    result = await _read_workflow(path, state)
    if isinstance(result, JSONResponse):
        return result
    return get_unbound_run_inputs(result[1], state.registry)


@router.get("/workflows/{path:path}/stage-fields", response_model=list[StageFields])
async def get_workflow_stage_fields(path: str, state: ServerStateDep) -> Any:
    """Return the editable inputs and featured outputs for each workflow stage."""
    result = await _read_workflow(path, state)
    if isinstance(result, JSONResponse):
        return result
    return await describe_stage_fields(ValidateWorkflowRequest(workflow=result[1]), state)


@router.post("/workflows/stage-fields", response_model=list[StageFields])
async def describe_stage_fields(body: ValidateWorkflowRequest, state: ServerStateDep) -> Any:
    workflow = body.workflow
    issues = await asyncio.to_thread(validate_workflow, workflow, state.registry)
    errors = [issue for issue in issues if issue.severity == "error"]
    fields = get_stage_fields(workflow, state.registry)
    if errors:
        response = ApiErrorResponse(
            error=ApiErrorDetail(
                code="validation_failed",
                message="; ".join(issue.message for issue in errors),
                issues=errors,
                stage_fields=fields,
            )
        )
        return JSONResponse(
            status_code=422, content=response.model_dump(mode="json", exclude_unset=True)
        )
    return fields


@router.get("/workflows/{path:path}", response_model=WorkflowDocument)
async def get_workflow_endpoint(
    path: str,
    state: ServerStateDep,
) -> Any:
    """Return the workflow document and optional layout sidecar."""
    result = await _read_workflow(path, state)
    if isinstance(result, JSONResponse):
        return result
    wf_candidate, wf_model = result

    sidecar = wf_candidate.with_name(f".{wf_candidate.stem}.layout.json")
    layout: WorkflowLayout | None = None
    if sidecar.is_file():
        try:
            sidecar_text = await asyncio.to_thread(sidecar.read_text, encoding="utf-8")
            layout = WorkflowLayout.model_validate_json(sidecar_text)
        except Exception:
            layout = None

    return WorkflowDocument(workflow=wf_model, layout=layout)


@router.post("/workflows/validate", response_model=ValidateWorkflowResponse)
async def validate_workflow_endpoint(
    body: ValidateWorkflowRequest,
    state: ServerStateDep,
) -> ValidateWorkflowResponse:
    """Statically validate a workflow against the registered ops."""
    issues = await asyncio.to_thread(validate_workflow, body.workflow, state.registry)
    return ValidateWorkflowResponse(issues=issues)


@router.put("/workflows/{path:path}", response_model=WorkflowDocument)
async def save_workflow_endpoint(
    path: str,
    body: WorkflowDocument,
    state: ServerStateDep,
) -> Any:
    """Validate and save a workflow document and optional layout sidecar."""
    wf_candidate = (state.workspace_root / path).resolve()
    try:
        wf_candidate.relative_to(state.workspace_root)
    except ValueError:
        return error_response(
            400,
            "invalid_workflow_path",
            "workflow path must stay inside the workspace root",
        )

    if not path.endswith((".yaml", ".yml")):
        return error_response(
            400,
            "invalid_workflow_path",
            "Workflow path must end with .yaml or .yml",
        )

    issues = validate_workflow(body.workflow, state.registry)
    errors = [i for i in issues if i.severity == "error"]
    if errors:
        msg = "; ".join(i.message for i in errors)
        return error_response(422, "validation_failed", msg)

    yaml_text = await asyncio.to_thread(_render_workflow_yaml, wf_candidate, body.workflow)
    await asyncio.to_thread(atomic_write_text, wf_candidate, yaml_text)

    sidecar = wf_candidate.with_name(f".{wf_candidate.stem}.layout.json")
    if body.layout is not None:
        sidecar_json = (
            json.dumps(
                body.layout.model_dump(
                    mode="json", by_alias=True, exclude={"viewport"}, exclude_none=True
                ),
                indent=2,
            )
            + "\n"
        )
        await asyncio.to_thread(atomic_write_text, sidecar, sidecar_json)

    return WorkflowDocument(workflow=body.workflow, layout=body.layout)
