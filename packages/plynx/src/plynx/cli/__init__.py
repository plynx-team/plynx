"""Click CLI entry point for ``plynx`` (PROTOCOL.md section 11)."""

from __future__ import annotations

import asyncio
import json
import sys
import webbrowser
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import click
import uvicorn
from plynx_sdk.protocol import AgentProvider, SideEffect
from pydantic import ValidationError

from plynx.api_models import (
    CheckpointState,
    InputPortSpec,
    NodeStatus,
    OpEntry,
    ResetApplyResponse,
    ResetWrite,
    RunListResponse,
    RunStatus,
    StageGateKind,
    StageGateStatus,
    normalize_run_title,
)
from plynx.cli.interaction import (
    is_non_interactive,
    load_cli_answers,
    make_terminal_checkpoint_callback,
    make_terminal_stage_approval_callback,
    make_terminal_stage_inputs_callback,
    parse_key_value_pair,
    run_with_cancel_signals,
)
from plynx.engine import LocalExecutor, Scheduler, SchedulerOptions, create_executor
from plynx.engine.reset import ResetPlanError, apply_reset, plan_reset
from plynx.registry import (
    OpRegistry,
    PackRegistry,
    check_pack_description_hygiene,
    find_workspace_root,
    summarize_op_description,
)
from plynx.store import AmbiguousRunIdError, RunOwnershipError, RunStore, StoreError
from plynx.store.run_store import atomic_write_text, is_patch_approval_options
from plynx.store.telemetry import compute_run_stats, detect_baseline_drift
from plynx.workflow.models import (
    Workflow,
    extract_validator_stage_id,
    load_workflow,
    stage_validator_node_id,
)
from plynx.workflow.stage_inputs import StageInputError, field_error
from plynx.workflow.validator import validate_workflow, validate_workflow_file


def _parse_scalar_value(raw: str) -> Any:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return raw
    if parsed is None or isinstance(parsed, (int, float, bool, list, dict)):
        return parsed
    return raw


def _input_port(workflow: Workflow, registry: OpRegistry, key: str) -> InputPortSpec | None:
    node_id, _, name = key.partition(".")
    stage = workflow.stages.get(extract_validator_stage_id(node_id) or "")
    node = workflow.nodes.get(node_id) or (stage.validator if stage else None)
    op = registry.get(node.op) if node else None
    if op and name:
        for port in op.inputs:
            if port.name == name:
                return port
        if op.allow_extra_inputs:
            return op.extra_inputs_type
    raise click.ClickException(f"Unknown input {key!r}. Expected node.port")


def _parse_run_inputs(
    workflow: Workflow,
    registry: OpRegistry,
    root: Path,
    set_pairs: tuple[str, ...],
    input_pairs: tuple[str, ...],
) -> dict[str, Any]:
    values = {}
    for flag, pairs in (("--set", set_pairs), ("--input", input_pairs)):
        for pair in pairs:
            try:
                key, raw = parse_key_value_pair(pair, flag=flag)
            except click.BadParameter as exc:
                raise click.ClickException(exc.format_message()) from exc
            port = _input_port(workflow, registry, key)
            value = (
                raw
                if flag == "--input" or (port and port.type == "str")
                else _parse_scalar_value(raw)
            )
            if port and (error := field_error(port, value, root)):
                raise click.ClickException(f"{key}: {error}")
            values[key] = value
    return values


def _relative_workflow_path(workflow: Path, workspace_root: Path) -> str:
    resolved_wf = workflow.resolve()
    try:
        rel = resolved_wf.relative_to(workspace_root.resolve())
        return rel.as_posix()
    except ValueError:
        return workflow.as_posix()


def _resolve_run_id_or_exit(store: RunStore, prefix: str) -> str:
    try:
        return store.resolve_run_id(prefix)
    except AmbiguousRunIdError as exc:
        click.echo(f"error: ambiguous run ID prefix {exc.prefix!r}; candidates:", err=True)
        for candidate in exc.candidates:
            click.echo(f"  {candidate}", err=True)
        sys.exit(1)
    except StoreError as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)


def _maybe_print_interactive_update_notice(
    workspace_root: Path,
    *,
    non_interactive: bool = False,
    as_json: bool = False,
) -> None:
    if as_json or is_non_interactive(non_interactive) or not sys.stderr.isatty():
        return
    from plynx.cli.update_check import check_for_update

    update_info = check_for_update(workspace_root)
    if update_info is not None:
        installed_ver, latest_ver = update_info
        click.echo(
            f"Note: PLynx v{latest_ver} is available (installed: v{installed_ver}). "
            "Upgrade with: uv tool upgrade plynx",
            err=True,
        )


@click.group()
def main() -> None:
    """PLynx v2 local-first workflow engine."""


@main.command("init")
@click.argument("target_dir", type=click.Path(path_type=Path), required=False, default=None)
def init_cmd(target_dir: Path | None) -> None:
    """Initialize a new PLynx workspace in TARGET_DIR (default: current directory)."""
    dest = (target_dir or Path.cwd()).resolve()
    dest.mkdir(parents=True, exist_ok=True)

    (dest / ".plynx").mkdir(parents=True, exist_ok=True)

    workflows_dir = dest / "workflows"
    workflows_dir.mkdir(parents=True, exist_ok=True)
    gitkeep_wf = workflows_dir / ".gitkeep"
    if not any(workflows_dir.iterdir()):
        gitkeep_wf.touch(exist_ok=True)

    packs_dir = dest / "custom_packs"
    packs_dir.mkdir(parents=True, exist_ok=True)
    (packs_dir / ".gitkeep").touch(exist_ok=True)

    cfg_file = dest / "plynx.yaml"
    if not cfg_file.is_file():
        cfg_file.write_text(
            "# PLynx workspace configuration (PROTOCOL.md section 12)\n"
            "workflows: workflows\n"
            "packs:\n"
            "  - custom_packs\n",
            encoding="utf-8",
        )

    git_root: Path | None = None
    for candidate in [dest, *dest.parents]:
        if (candidate / ".git").exists():
            git_root = candidate
            break

    skill_roots = [dest / ".agents" / "skills"]
    if (dest / ".claude").is_dir() or (dest / "CLAUDE.md").is_file():
        skill_roots.append(dest / ".claude" / "skills")

    bundled = Path(__file__).resolve().parent.parent / "skills"
    for skill in sorted(bundled.glob("plynx-*/SKILL.md")):
        content = skill.read_text(encoding="utf-8")
        for root in skill_roots:
            target = root / skill.parent.name / skill.name
            if target.parent.resolve() not in {r / skill.parent.name for r in skill_roots}:
                raise click.ClickException(f"Cannot refresh linked skill directory {target.parent}")
            atomic_write_text(target, content)

    if git_root is not None:
        target_gi = (
            dest / ".gitignore" if (dest / ".gitignore").is_file() else git_root / ".gitignore"
        )
        entry = ".plynx/"
        if target_gi.is_file():
            content = target_gi.read_text(encoding="utf-8")
            lines = [line.strip() for line in content.splitlines()]
            if entry not in lines and ".plynx" not in lines:
                separator = "" if content.endswith("\n") or not content else "\n"
                target_gi.write_text(f"{content}{separator}{entry}\n", encoding="utf-8")
        else:
            target_gi.write_text(f"{entry}\n", encoding="utf-8")

    click.echo(f"Initialized PLynx workspace in {dest}")
    _maybe_print_interactive_update_notice(dest)


@main.command("validate")
@click.argument("workflow", type=click.Path(path_type=Path))
def validate_cmd(workflow: Path) -> None:
    """Statically validate a workflow YAML file without executing any node code."""
    if not workflow.is_file():
        click.echo(f"error: workflow file not found: {workflow}", err=True)
        sys.exit(1)
    workspace_root = find_workspace_root()
    registry = PackRegistry(workspace_root)
    issues = validate_workflow_file(workflow, registry=registry)
    errors = [issue for issue in issues if issue.severity == "error"]
    for issue in issues:
        click.echo(f"{issue.severity}: {issue.message}", err=True)
    if errors:
        sys.exit(1)
    click.echo(f"OK: {workflow}")


_CLI_AGENT_PROVIDER_CHOICES = tuple(p.value for p in AgentProvider if p != AgentProvider.DEFAULT)


def _parse_run_title(value: str | None) -> str | None:
    try:
        return normalize_run_title(value)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--title") from exc


@main.command("run")
@click.argument("workflow", type=click.Path(path_type=Path))
@click.option("--title", help="Display title for this run.")
@click.option("set_pairs", "--set", multiple=True, help="Set scalar input (node.port=value).")
@click.option("input_pairs", "--input", multiple=True, help="Set file/dir input (node.port=path).")
@click.option(
    "answers_file",
    "--answers",
    type=click.Path(path_type=Path),
    default=None,
    help=(
        "JSON file of checkpoint answers ({'node.cp_n': 'value'} or "
        "{'node.cp_n': {'question_id': 'value'}} for batch checkpoints)."
    ),
)
@click.option(
    "answer_pairs",
    "--answer",
    multiple=True,
    help=(
        "Set checkpoint answer (node.cp_n=value, or node.cp_n.question_id=value for "
        "batch checkpoints; repeat for multi-select)."
    ),
)
@click.option("--concurrency", type=int, default=None, help="Maximum concurrent nodes.")
@click.option(
    "--agent-provider",
    type=click.Choice(_CLI_AGENT_PROVIDER_CHOICES),
    default=None,
    help="Default coding-agent CLI provider for this run.",
)
@click.option(
    "--agent-model",
    type=str,
    default=None,
    help="Default coding-agent model override for this run.",
)
@click.option(
    "--max-injected-nodes",
    type=click.IntRange(min=0),
    default=None,
    help="Maximum dynamic agent-injected nodes permitted in this run.",
)
@click.option(
    "--non-interactive",
    is_flag=True,
    default=False,
    help="Exit 2 instead of prompting on open checkpoints or stage gates.",
)
@click.option("--no-cache", is_flag=True, default=False, help="Bypass the content cache.")
def run_cmd(
    workflow: Path,
    title: str | None,
    set_pairs: tuple[str, ...],
    input_pairs: tuple[str, ...],
    answers_file: Path | None,
    answer_pairs: tuple[str, ...],
    concurrency: int | None,
    agent_provider: str | None,
    agent_model: str | None,
    max_injected_nodes: int | None,
    non_interactive: bool,
    no_cache: bool,
) -> None:
    """Execute a workflow in-process."""
    run_title = _parse_run_title(title)
    if not workflow.is_file():
        click.echo(f"error: workflow file not found: {workflow}", err=True)
        sys.exit(1)

    workspace_root = find_workspace_root()
    _maybe_print_interactive_update_notice(workspace_root, non_interactive=non_interactive)
    registry = PackRegistry(workspace_root)
    try:
        wf_model = load_workflow(workflow)
    except (ValidationError, ValueError, OSError) as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    run_inputs = _parse_run_inputs(wf_model, registry, workspace_root, set_pairs, input_pairs)

    issues = validate_workflow(wf_model, registry, run_inputs=run_inputs)
    errors = [issue for issue in issues if issue.severity == "error"]
    warnings = [issue for issue in issues if issue.severity == "warning"]
    for issue in warnings:
        click.echo(f"{issue.severity}: {issue.message}", err=True)
    if errors:
        for issue in errors:
            click.echo(f"{issue.severity}: {issue.message}", err=True)
        sys.exit(1)

    try:
        answers = load_cli_answers(answers_file, answer_pairs)
    except click.ClickException as exc:
        click.echo(f"error: {exc.format_message()}", err=True)
        sys.exit(1)

    effective_non_interactive = is_non_interactive(non_interactive)

    store = RunStore(workspace_root)
    executor = create_executor(workspace_root)
    scheduler = Scheduler(store, executor, registry)

    workflow_bytes = workflow.read_bytes()
    sidecar = workflow.with_name(f".{workflow.stem}.layout.json")
    layout_bytes = sidecar.read_bytes() if sidecar.is_file() else None
    wf_rel_path = _relative_workflow_path(workflow, workspace_root)

    def _print_node_status(node_id: str, status: NodeStatus, _attempt: int) -> None:
        click.echo(f"{node_id} {status.value}")

    async def _run_workflow(cancel_event: asyncio.Event) -> Any:
        prompt_lock = asyncio.Lock()
        opts = SchedulerOptions(
            concurrency=concurrency,
            title=run_title,
            run_inputs=run_inputs,
            input_review_mode="missing" if effective_non_interactive else "review",
            answers=answers,
            non_interactive=effective_non_interactive,
            no_cache=no_cache,
            agent_provider=agent_provider,
            agent_model=agent_model,
            max_injected_nodes=max_injected_nodes,
            cancel_event=cancel_event,
            checkpoint_callback=(
                None
                if effective_non_interactive
                else make_terminal_checkpoint_callback(prompt_lock=prompt_lock)
            ),
            stage_approval_callback=(
                None
                if effective_non_interactive
                else make_terminal_stage_approval_callback(prompt_lock=prompt_lock)
            ),
            stage_inputs_callback=(
                None
                if effective_non_interactive
                else make_terminal_stage_inputs_callback(
                    prompt_lock=prompt_lock, existing=run_inputs, workspace_root=workspace_root
                )
            ),
            on_node_status=_print_node_status,
        )
        return await scheduler.run(
            wf_model,
            workflow_path=wf_rel_path,
            workflow_bytes=workflow_bytes,
            layout_bytes=layout_bytes,
            options=opts,
        )

    try:
        final_state = asyncio.run(run_with_cancel_signals(_run_workflow))
    except StageInputError as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"run_id: {final_state.id}")

    if final_state.status == RunStatus.SUCCESS:
        sys.exit(0)
    if final_state.status == RunStatus.WAITING_FOR_USER:
        sys.exit(2)
    if final_state.status == RunStatus.CANCELED:
        sys.exit(130)
    sys.exit(1)


@main.command("duplicate")
@click.argument("run_id")
def duplicate_cmd(run_id: str) -> None:
    """Copy an idle run and print the child run ID."""
    store = RunStore(find_workspace_root())
    source_id = _resolve_run_id_or_exit(store, run_id)
    try:
        child_id = store.duplicate_run(source_id)
    except (StoreError, OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(child_id)


@main.command("reset")
@click.argument("run_id")
@click.argument("nodes", nargs=-1)
@click.option("set_pairs", "--set", multiple=True, help="Set scalar input (node.port=value).")
@click.option("input_pairs", "--input", multiple=True, help="Set file/dir input (node.port=path).")
@click.option("--preview", is_flag=True, help="Show the reset plan and exit.")
@click.option(
    "--plan-id",
    type=str,
    default=None,
    help="Apply a previously previewed plan non-interactively.",
)
@click.option(
    "acknowledge_writes",
    "--acknowledge-write",
    multiple=True,
    help="Acknowledge an affected external-write node (repeatable; used with --plan-id).",
)
@click.option(
    "--non-interactive",
    is_flag=True,
    default=False,
    help="Never prompt for confirmation (requires --preview or --plan-id).",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Emit the reset preview or apply receipt as JSON.",
)
def reset_cmd(
    run_id: str,
    nodes: tuple[str, ...],
    set_pairs: tuple[str, ...],
    input_pairs: tuple[str, ...],
    preview: bool,
    plan_id: str | None,
    acknowledge_writes: tuple[str, ...],
    non_interactive: bool,
    as_json: bool,
) -> None:
    """Reset nodes and edit unconnected inputs on pending or reset nodes."""
    if not nodes and not set_pairs and not input_pairs:
        raise click.UsageError("Select at least one node or supply --set or --input")
    if preview and plan_id is not None:
        raise click.UsageError("--preview cannot be combined with --plan-id")
    if acknowledge_writes and plan_id is None:
        raise click.UsageError("--acknowledge-write requires --plan-id")

    root = find_workspace_root()
    store = RunStore(root)
    registry = PackRegistry(root)
    resolved_id = _resolve_run_id_or_exit(store, run_id)
    try:
        overrides = {}
        if set_pairs or input_pairs:
            state = store.get_run_state(resolved_id, accepted_snapshot=True)
            assert state and state.workflow_snapshot
            overrides = _parse_run_inputs(
                state.workflow_snapshot, registry, root, set_pairs, input_pairs
            )
        if plan_id is not None:
            store.recover_reset(resolved_id)
            prior = store.reset_receipt(resolved_id, plan_id)
            if prior is not None and prior.reset is not None:
                expected_writes = prior.reset.external_writes
            else:
                expected_writes = plan_reset(
                    store, registry, resolved_id, nodes, overrides=overrides
                ).external_writes
            writes_by_node = {w.node_id: w for w in expected_writes}
            acked = [
                writes_by_node.get(nid, ResetWrite(node_id=nid, op=""))
                for nid in dict.fromkeys(acknowledge_writes)
            ]
            receipt = apply_reset(
                store,
                registry,
                resolved_id,
                nodes,
                plan_id,
                acknowledged_writes=acked,
                overrides=overrides,
                source="cli",
            )
        else:
            plan = plan_reset(store, registry, resolved_id, nodes, overrides=overrides)
            if preview and as_json:
                click.echo(json.dumps(plan.model_dump(mode="json"), indent=2))
                return
            if not preview and is_non_interactive(non_interactive):
                raise click.ClickException(
                    "Non-interactive reset requires --preview or --plan-id <id> "
                    "(and --acknowledge-write <node> for external writes)"
                )
            click.echo(f"Reset preview {plan.plan_id} for run {resolved_id}")
            for label, ids in (
                ("Selected roots", plan.roots),
                ("Pending edits", plan.pending_edits),
                ("Overrides", [f"{k}={json.dumps(v)}" for k, v in plan.overrides.items()]),
                ("Affected consumers", plan.downstream_nodes),
                ("Validators", plan.validators),
                (
                    "Stage inputs",
                    [f.ref for fields in plan.stage_input_fields.values() for f in fields],
                ),
                ("Stage approvals", plan.stage_approvals),
                ("External writes", [f"{w.node_id} ({w.op})" for w in plan.external_writes]),
            ):
                click.echo(f"{label}: {', '.join(ids) or 'none'}")
            if preview:
                return
            if not click.confirm("Apply this reset plan?"):
                click.echo("Reset declined.")
                return
            if plan.external_writes:
                click.echo("Resuming can repeat these external writes:")
                for write in plan.external_writes:
                    click.echo(f"  {write.node_id} ({write.op})")
                if not click.confirm("Acknowledge these writes and reset?"):
                    click.echo("Reset declined.")
                    return
            receipt = apply_reset(
                store,
                registry,
                resolved_id,
                plan.roots,
                plan.plan_id,
                acknowledged_writes=plan.external_writes,
                overrides=overrides,
                source="cli",
            )

        if as_json:
            state = store.get_run_state(resolved_id, include_recorded_ports=True)
            assert state is not None
            payload = ResetApplyResponse(receipt=receipt, run=state)
            click.echo(json.dumps(payload.model_dump(mode="json"), indent=2))
            return
        click.echo(f"Reset receipt: {receipt.occurrence_id} (decision {receipt.sequence})")
        click.echo(f"Run {resolved_id}: {store.get_run_status(resolved_id)}")
        click.echo(f"To continue, run plynx resume {resolved_id}")
    except (ResetPlanError, StoreError) as exc:
        raise click.ClickException(str(exc)) from exc


@main.command("resume")
@click.argument("run_id")
@click.option("set_pairs", "--set", multiple=True, help="Set scalar input (node.port=value).")
@click.option("input_pairs", "--input", multiple=True, help="Set file/dir input (node.port=path).")
@click.option(
    "answers_file",
    "--answers",
    type=click.Path(path_type=Path),
    default=None,
    help=(
        "JSON file of checkpoint answers ({'node.cp_n': 'value'} or "
        "{'node.cp_n': {'question_id': 'value'}} for batch checkpoints)."
    ),
)
@click.option(
    "answer_pairs",
    "--answer",
    multiple=True,
    help=(
        "Set checkpoint answer (node.cp_n=value, or node.cp_n.question_id=value for "
        "batch checkpoints; repeat for multi-select)."
    ),
)
@click.option(
    "approve_stages",
    "--approve-stage",
    multiple=True,
    help="Approve a waiting stage approval gate (<stage_id>).",
)
@click.option(
    "approve_patches",
    "--approve-patch",
    multiple=True,
    help="Approve and apply a waiting stage validator graph patch (<stage_id>).",
)
@click.option(
    "ignore_patches",
    "--ignore-patch",
    multiple=True,
    help="Ignore a waiting stage validator graph patch and continue without it (<stage_id>).",
)
@click.option(
    "reject_patches",
    "--reject-patch",
    multiple=True,
    help="Reject a waiting stage validator graph patch and fail the run (<stage_id>).",
)
@click.option("--concurrency", type=int, default=None, help="Maximum concurrent nodes.")
@click.option(
    "--agent-provider",
    type=click.Choice(_CLI_AGENT_PROVIDER_CHOICES),
    default=None,
    help="Override default coding-agent CLI provider when resuming.",
)
@click.option(
    "--agent-model",
    type=str,
    default=None,
    help="Override default coding-agent model when resuming.",
)
@click.option(
    "--max-injected-nodes",
    type=click.IntRange(min=0),
    default=None,
    help="Override maximum dynamic agent-injected nodes when resuming.",
)
@click.option(
    "--non-interactive",
    is_flag=True,
    default=False,
    help="Exit 2 instead of prompting on open checkpoints or stage gates.",
)
def resume_cmd(
    run_id: str,
    set_pairs: tuple[str, ...],
    input_pairs: tuple[str, ...],
    answers_file: Path | None,
    answer_pairs: tuple[str, ...],
    approve_stages: tuple[str, ...],
    approve_patches: tuple[str, ...],
    ignore_patches: tuple[str, ...],
    reject_patches: tuple[str, ...],
    concurrency: int | None,
    agent_provider: str | None,
    agent_model: str | None,
    max_injected_nodes: int | None,
    non_interactive: bool,
) -> None:
    """Continue a pending, failed, canceled, or waiting run, reusing completed node outputs."""
    patch_flag_sets = (
        ("--approve-patch", set(approve_patches)),
        ("--ignore-patch", set(ignore_patches)),
        ("--reject-patch", set(reject_patches)),
    )
    has_patch_conflict = False
    for i, (flag_a, set_a) in enumerate(patch_flag_sets):
        for flag_b, set_b in patch_flag_sets[i + 1 :]:
            for sid in sorted(set_a & set_b):
                click.echo(
                    f"error: stage {sid!r} cannot be passed to both {flag_a} and {flag_b}",
                    err=True,
                )
                has_patch_conflict = True
    if has_patch_conflict:
        sys.exit(1)

    try:
        answers = load_cli_answers(answers_file, answer_pairs)
    except click.ClickException as exc:
        click.echo(f"error: {exc.format_message()}", err=True)
        sys.exit(1)

    workspace_root = find_workspace_root()
    _maybe_print_interactive_update_notice(workspace_root, non_interactive=non_interactive)
    store = RunStore(workspace_root)
    resolved_id = _resolve_run_id_or_exit(store, run_id)

    registry = PackRegistry(workspace_root)
    executor = create_executor(workspace_root)
    scheduler = Scheduler(store, executor, registry)

    effective_non_interactive = is_non_interactive(non_interactive)

    def _print_node_status(node_id: str, status: NodeStatus, _attempt: int) -> None:
        click.echo(f"{node_id} {status.value}")

    stored_state = store.get_run_state(resolved_id)
    if stored_state is None:
        click.echo(f"error: run {resolved_id!r} not found", err=True)
        sys.exit(1)

    cli_inputs = {}
    if set_pairs or input_pairs:
        if stored_state.workflow_snapshot is None:
            raise click.ClickException("Cannot read workflow.snapshot.yaml")
        cli_inputs = _parse_run_inputs(
            stored_state.workflow_snapshot, registry, workspace_root, set_pairs, input_pairs
        )
    gates = []
    for sid in dict.fromkeys(approve_stages):
        gate = stored_state.stage_gates.get(sid)
        if (
            not gate
            or gate.kind != StageGateKind.APPROVAL
            or gate.status != StageGateStatus.WAITING
        ):
            raise click.ClickException(
                f"--approve-stage: no waiting stage approval gate for stage {sid!r}"
            )
        gates.append(gate)
    if cli_inputs:
        gates.extend(
            gate
            for gate in stored_state.stage_gates.values()
            if gate.kind == StageGateKind.INPUT and gate.status == StageGateStatus.WAITING
        )

    patch_answers: list[tuple[CheckpointState, str]] = []
    for decision, stages in (
        ("Approve Patch", approve_patches),
        ("Ignore", ignore_patches),
        ("Reject", reject_patches),
    ):
        for sid in dict.fromkeys(stages):
            cp = next(
                (
                    cp
                    for cp in stored_state.checkpoints
                    if cp.node_id == stage_validator_node_id(sid)
                    and cp.answer is None
                    and is_patch_approval_options(cp.options)
                    and cp.graph_patch is not None
                ),
                None,
            )
            if cp is None:
                raise click.ClickException(
                    f"no open graph patch confirmation checkpoint for stage {sid!r}"
                )
            key = f"{cp.node_id}.{cp.checkpoint_id}"
            if key in answers and answers[key] != decision:
                raise click.ClickException(f"Conflicting answers for patch checkpoint {key}")
            patch_answers.append((cp, decision))

    async def _resume_workflow(cancel_event: asyncio.Event) -> Any:
        prompt_lock = asyncio.Lock()
        opts = SchedulerOptions(
            concurrency=concurrency,
            run_inputs=cli_inputs,
            answers=answers,
            non_interactive=effective_non_interactive,
            no_cache=None,
            agent_provider=agent_provider,
            agent_model=agent_model,
            max_injected_nodes=max_injected_nodes,
            cancel_event=cancel_event,
            checkpoint_callback=(
                None
                if effective_non_interactive
                else make_terminal_checkpoint_callback(prompt_lock=prompt_lock)
            ),
            stage_approval_callback=(
                None
                if effective_non_interactive
                else make_terminal_stage_approval_callback(prompt_lock=prompt_lock)
            ),
            stage_inputs_callback=(
                None
                if effective_non_interactive
                else make_terminal_stage_inputs_callback(
                    prompt_lock=prompt_lock,
                    existing=stored_state.run_inputs | cli_inputs,
                    workspace_root=workspace_root,
                )
            ),
            on_node_status=_print_node_status,
        )
        return await scheduler.resume(
            resolved_id,
            options=opts,
            gates=gates,
            patch_answers=patch_answers,
            observed_answers={
                key: cp.occurrence_id or key
                for cp in stored_state.checkpoints
                if (key := f"{cp.node_id}.{cp.checkpoint_id}") in answers
            },
        )

    try:
        final_state = asyncio.run(run_with_cancel_signals(_resume_workflow))
    except (StoreError, StageInputError) as exc:
        click.echo(f"error: {exc}", err=True)
        sys.exit(1)

    if final_state.status == RunStatus.SUCCESS:
        sys.exit(0)
    if final_state.status == RunStatus.WAITING_FOR_USER:
        sys.exit(2)
    if final_state.status == RunStatus.CANCELED:
        sys.exit(130)
    sys.exit(1)


@main.command("run-node")
@click.argument("node_dir", type=click.Path(path_type=Path))
@click.option(
    "--op",
    "op_override",
    type=str,
    default=None,
    help="Explicit op (<pack>/<module>:<Name>) if not using a run directory snapshot.",
)
@click.option(
    "--allow-side-effects",
    is_flag=True,
    default=False,
    help="Allow executing operations that declare side_effects='write'.",
)
def run_node_cmd(node_dir: Path, op_override: str | None, allow_side_effects: bool) -> None:
    """Re-run one node attempt from NODE_DIR in a scratch copy without touching SQLite."""
    resolved_dir = node_dir.resolve()
    if not resolved_dir.is_dir():
        click.echo(f"error: node directory not found: {node_dir}", err=True)
        sys.exit(1)
    if not (resolved_dir / "inputs.json").is_file():
        click.echo(f"error: inputs.json not found in {node_dir}", err=True)
        sys.exit(1)

    op = op_override
    if op is None:
        if resolved_dir.parent.name == "nodes":
            snapshot_path = resolved_dir.parent.parent / "workflow.snapshot.yaml"
            if snapshot_path.is_file():
                try:
                    wf_model = load_workflow(snapshot_path)
                except (ValidationError, ValueError, OSError) as exc:
                    click.echo(f"error: failed to read workflow snapshot: {exc}", err=True)
                    sys.exit(1)
                node_spec = wf_model.nodes.get(resolved_dir.name)
                if node_spec is not None:
                    op = node_spec.op
                else:
                    val_stage = extract_validator_stage_id(resolved_dir.name)
                    if val_stage is not None:
                        st_spec = wf_model.stages.get(val_stage)
                        if st_spec is not None and st_spec.validator is not None:
                            op = st_spec.validator.op
        if op is None:
            click.echo(
                f"error: could not determine op for {node_dir}; pass --op <pack>/<module>:<Name>",
                err=True,
            )
            sys.exit(1)

    workspace_root = find_workspace_root(resolved_dir)
    if (
        workspace_root == resolved_dir
        and not (resolved_dir / ".plynx").exists()
        and not (resolved_dir / "plynx.yaml").is_file()
    ):
        workspace_root = find_workspace_root()
    registry = PackRegistry(workspace_root)
    op_entry = registry.get(op)
    if (
        op_entry is not None
        and op_entry.side_effects == SideEffect.WRITE
        and not allow_side_effects
    ):
        click.echo(
            f"error: op '{op}' declares side_effects='write' (external state mutation). "
            "Pass --allow-side-effects after confirming with the user.",
            err=True,
        )
        sys.exit(1)

    executor = LocalExecutor(workspace_root)

    def _write_stdout(chunk: str) -> None:
        click.echo(chunk, nl=False)
        sys.stdout.flush()

    def _write_stderr(chunk: str) -> None:
        click.echo(chunk, nl=False, err=True)
        sys.stderr.flush()

    async def _run_scratch(cancel_event: asyncio.Event) -> int:
        return await executor.run_in_scratch(
            resolved_dir,
            op,
            cancel_event=cancel_event,
            on_stdout=_write_stdout,
            on_stderr=_write_stderr,
        )

    exit_code = asyncio.run(run_with_cancel_signals(_run_scratch))
    sys.exit(exit_code)


@main.command("runs")
@click.argument("run_id", required=False, default=None)
@click.option(
    "--limit",
    type=click.IntRange(min=1),
    default=20,
    show_default=True,
    help="Maximum runs to list.",
)
@click.option(
    "--stats",
    is_flag=True,
    default=False,
    help="Report per-node execution stats, cache-hit rates, injections, and baseline drift.",
)
@click.option("--title", help="Rename an idle run. Pass an empty title to clear it.")
@click.option(
    "--workflow",
    "workflow_filter",
    type=str,
    default=None,
    help="Filter runs or stats by workflow path.",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Emit the run list, stats, or run details as JSON.",
)
def runs_cmd(
    run_id: str | None,
    limit: int,
    stats: bool,
    title: str | None,
    workflow_filter: str | None,
    as_json: bool,
) -> None:
    """List runs, inspect or rename a run, or report execution telemetry."""
    if title is not None and (run_id is None or stats):
        raise click.UsageError("--title requires RUN_ID and cannot be combined with --stats")
    run_title = _parse_run_title(title)
    workspace_root = find_workspace_root()
    _maybe_print_interactive_update_notice(workspace_root, as_json=as_json)
    store = RunStore(workspace_root)
    store.reconcile_dead_owners()

    norm_wf_filter: str | None = None
    if workflow_filter:
        wf_cand = Path(workflow_filter)
        if wf_cand.exists():
            norm_wf_filter = _relative_workflow_path(wf_cand, workspace_root)
        else:
            norm_wf_filter = workflow_filter.replace("\\", "/")

    if stats:
        total_runs, node_stats, drift_alerts = compute_run_stats(
            store,
            workflow_path=norm_wf_filter,
        )
        if as_json:
            payload = {
                "total_runs": total_runs,
                "nodes": [item.model_dump(mode="json") for item in node_stats],
                "drift_alerts": [alert.model_dump(mode="json") for alert in drift_alerts],
            }
            click.echo(json.dumps(payload, indent=2))
            return

        if not node_stats:
            click.echo("No runs found.")
            return

        for alert in drift_alerts:
            click.echo(f"[DRIFT] {alert.message}")
        if drift_alerts:
            click.echo("")

        stat_headers = (
            "WORKFLOW",
            "NODE",
            "OP",
            "RUNS",
            "CACHE HIT%",
            "AVG DUR",
            "FAILURES",
            "INJECTED",
        )
        stat_rows: list[tuple[str, str, str, str, str, str, str, str]] = []
        for st in node_stats:
            avg_s = (
                f"{st.avg_duration_seconds:.2f}s" if st.avg_duration_seconds is not None else "-"
            )
            stat_rows.append(
                (
                    st.workflow_path,
                    st.node_id,
                    st.op or "-",
                    str(st.executions),
                    f"{st.cache_hit_rate * 100:.0f}%",
                    avg_s,
                    str(st.failures),
                    str(st.dynamic_injections),
                )
            )
        widths = [len(h) for h in stat_headers]
        for s_row in stat_rows:
            for idx, cell in enumerate(s_row):
                widths[idx] = max(widths[idx], len(cell))
        click.echo("  ".join(h.ljust(widths[i]) for i, h in enumerate(stat_headers)))
        click.echo("  ".join("-" * widths[i] for i in range(len(stat_headers))))
        for s_row in stat_rows:
            click.echo("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(s_row)))
        return

    if run_id is not None:
        resolved_id = _resolve_run_id_or_exit(store, run_id)
        if title is not None:
            try:
                store.set_run_title(resolved_id, run_title)
            except RunOwnershipError as exc:
                raise click.ClickException(str(exc)) from exc
        state = store.get_run_state(resolved_id)
        if state is None:
            click.echo(f"error: run {resolved_id!r} not found", err=True)
            sys.exit(1)
        if as_json:
            click.echo(json.dumps(state.model_dump(mode="json"), indent=2))
            return
        created_str = datetime.fromtimestamp(state.created_at, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
        click.echo(f"Run:      {state.id}")
        if state.title:
            click.echo(f"Title:    {state.title}")
        if state.parent_run_id:
            click.echo(f"Parent:   {state.parent_run_id}")
        click.echo(f"Status:   {state.status.value}")
        click.echo(f"Workflow: {state.workflow_path}")
        click.echo(f"Created:  {created_str} UTC")
        if state.error:
            click.echo(f"Error:    {state.error}")
        if state.nodes:
            click.echo("Nodes:")
            for nid, nstate in state.nodes.items():
                extras: list[str] = []
                if nstate.cache_hit:
                    extras.append("cache_hit")
                if nstate.attempt:
                    extras.append(f"attempt={nstate.attempt}")
                if nstate.warnings:
                    extras.append(f"warnings={len(nstate.warnings)}")
                if nstate.error:
                    extras.append(f"error={nstate.error}")
                suffix = f" ({', '.join(extras)})" if extras else ""
                click.echo(f"  {nid}: {nstate.status.value}{suffix}")
        return

    runs = store.list_runs(limit=limit, workflow_path=norm_wf_filter)

    drift_alerts = detect_baseline_drift(store, workflow_path=norm_wf_filter)
    if as_json:
        click.echo(RunListResponse(runs=runs, drift_alerts=drift_alerts).model_dump_json(indent=2))
        return
    if not runs:
        click.echo("No runs found.")
        return

    for alert in drift_alerts:
        click.echo(f"[DRIFT] {alert.message}")
    if drift_alerts:
        click.echo("")

    headers = ("ID", "TITLE", "STATUS", "WORKFLOW", "CREATED", "ERROR")
    rows: list[tuple[str, str, str, str, str, str]] = []
    for run in runs:
        created_str = datetime.fromtimestamp(run.created_at, tz=UTC).strftime("%Y-%m-%d %H:%M:%S")
        rows.append(
            (
                run.id,
                run.title or "-",
                run.status.value,
                run.workflow_path,
                created_str,
                run.error or "-",
            )
        )

    widths = [len(h) for h in headers]
    for row in rows:
        for idx, cell in enumerate(row):
            widths[idx] = max(widths[idx], len(cell))

    click.echo("  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)))
    click.echo("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        click.echo("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)))


def _format_pack_ops_cell(op_count: int, op_names: list[str]) -> str:
    if op_count == 0:
        return "0"
    shown = op_names[:5]
    remaining = op_count - len(shown)
    if remaining > 0:
        return f"{op_count} ({', '.join(shown)}, +{remaining} more)"
    return f"{op_count} ({', '.join(shown)})"


def _print_ops_table(headers: tuple[str, ...], rows: Sequence[tuple[str, ...]]) -> None:
    widths = [max(len(cell) for cell in column) for column in zip(headers, *rows, strict=True)]
    for row in (headers, tuple("-" * w for w in widths), *rows):
        click.echo("  ".join(cell.ljust(w) for cell, w in zip(row, widths, strict=True)))


@main.command("ops")
@click.argument("op_ids", nargs=-1)
@click.option(
    "--packs",
    "list_packs_only",
    is_flag=True,
    default=False,
    help="List discovered Node Packs, op counts, and descriptions.",
)
@click.option(
    "--pack",
    "pack_filters",
    multiple=True,
    help="Filter operations to specific pack name(s).",
)
@click.option(
    "--json",
    "as_json",
    is_flag=True,
    default=False,
    help="Dump full OpEntry schemas (or pack summaries with --packs) as JSON.",
)
def ops_cmd(
    op_ids: tuple[str, ...],
    list_packs_only: bool,
    pack_filters: tuple[str, ...],
    as_json: bool,
) -> None:
    """List registered operations or discovered Node Packs."""
    workspace_root = find_workspace_root()
    registry = PackRegistry(workspace_root)
    pack_filter_set = set(pack_filters)

    if list_packs_only:
        if op_ids:
            raise click.ClickException(
                "--packs lists pack summaries. Omit --packs to select operation IDs."
            )
        packs = registry.list_packs()
        if pack_filter_set:
            packs = [p for p in packs if p.pack in pack_filter_set]

        descriptions = registry.raw_pack_descriptions
        for pack in packs:
            if pack.pack != "standard_io":
                warning = check_pack_description_hygiene(pack.pack, descriptions[pack.pack])
                if warning:
                    click.echo(f"warning: {warning}", err=True)
        if as_json:
            click.echo(json.dumps([asdict(p) for p in packs], indent=2))
            return

        if not packs:
            click.echo("No packs found.")
            return

        pack_headers = ("PACK", "OPS", "CATEGORIES", "DESCRIPTION")
        pack_rows: list[tuple[str, str, str, str]] = [
            (
                p.pack,
                _format_pack_ops_cell(p.op_count, p.ops),
                ", ".join(p.categories) or "-",
                summarize_op_description(p.description, max_len=140) or "-",
            )
            for p in packs
        ]
        _print_ops_table(pack_headers, pack_rows)
        return

    ops = registry.list_ops()
    if pack_filter_set:
        ops = [op for op in ops if op.pack in pack_filter_set]

    if op_ids:
        by_id = {op.id: op for op in ops}
        selected: dict[str, OpEntry] = {}
        for query in op_ids:
            matches = [by_id[query]] if query in by_id else [op for op in ops if op.name == query]
            if not matches:
                raise click.ClickException(f"unknown operation {query!r}")
            if len(matches) > 1:
                candidates = ", ".join(op.id for op in matches)
                raise click.ClickException(
                    f"ambiguous operation name {query!r}; matches: {candidates}"
                )
            selected[matches[0].id] = matches[0]
        ops = list(selected.values())

    if as_json:
        data = [op.model_dump(mode="json") for op in ops]
        click.echo(json.dumps(data, indent=2))
        return

    if not ops:
        click.echo("No operations found.")
        return

    headers = ("NAME", "PACK", "CATEGORY", "SIDE EFFECTS", "INPUTS", "OUTPUTS", "DESCRIPTION")
    rows: list[tuple[str, str, str, str, str, str, str]] = []
    for op in ops:
        inputs_str = ", ".join(f"{p.name}: {p.type}" for p in op.inputs) or "-"
        outputs_str = ", ".join(f"{p.name}: {p.type}" for p in op.outputs) or "-"
        rows.append(
            (
                op.name,
                op.pack,
                op.category,
                op.side_effects.value,
                inputs_str,
                outputs_str,
                summarize_op_description(op.description) or "-",
            )
        )

    _print_ops_table(headers, rows)


@main.command("clean")
@click.option(
    "--days",
    default=14,
    type=click.IntRange(min=0),
    show_default=True,
    help="Delete runs older than N days and saved items unused for N days (must be >= 0).",
)
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Report what would be deleted without deleting.",
)
def clean_cmd(days: int, dry_run: bool) -> None:
    """Delete old unpinned runs, abandoned saved items and unreferenced blobs."""
    if days < 0:
        click.echo("error: --days must be non-negative", err=True)
        sys.exit(1)
    from plynx.cas import clean

    workspace_root = find_workspace_root()
    res = clean(workspace_root, days=days, dry_run=dry_run)
    prefix = "[dry-run] " if dry_run else ""
    folders = "folder" if res.item_folders_deleted == 1 else "folders"
    click.echo(
        f"{prefix}Deleted {res.runs_deleted} runs, {res.cache_entries_deleted} cache entries, "
        f"{res.blobs_deleted} blobs, {res.item_folders_deleted} {folders} of saved items "
        f"({res.bytes_reclaimed} bytes reclaimed)."
    )


@main.command("ui")
@click.option("--port", type=int, default=8080, show_default=True, help="Local port to bind.")
@click.option(
    "--host",
    type=str,
    default="127.0.0.1",
    show_default=True,
    help="Host to bind (loopback only).",
)
@click.option("--no-browser", is_flag=True, default=False, help="Do not open a browser window.")
def ui_cmd(port: int, no_browser: bool, host: str = "127.0.0.1") -> None:
    """Start the local server on 127.0.0.1 and serve the UI."""
    from plynx.server import create_app, validate_host

    try:
        validate_host(host)
    except ValueError as exc:
        raise click.BadParameter(str(exc), param_hint="--host") from exc

    workspace_root = find_workspace_root()
    _maybe_print_interactive_update_notice(workspace_root)
    app = create_app(workspace_root, host=host)
    url = f"http://{host}:{port}"
    if not no_browser:
        webbrowser.open(url)
    config = uvicorn.Config(
        app,
        host=host,
        port=port,
        log_level="info",
        timeout_graceful_shutdown=5,
    )

    class _PlynxServer(uvicorn.Server):
        async def shutdown(self, sockets: list[Any] | None = None) -> None:
            app.state.server.request_shutdown()
            await super().shutdown(sockets=sockets)

    _PlynxServer(config).run()


def _find_agent_guide() -> Path | None:
    """Locate bundled ``AGENT_GUIDE.md`` in wheel or editable repo layout."""
    pkg_guide = Path(__file__).resolve().parent.parent / "AGENT_GUIDE.md"
    if pkg_guide.is_file():
        return pkg_guide
    repo_root = Path(__file__).resolve().parents[5]
    repo_guide = repo_root / "docs" / "AGENT_GUIDE.md"
    if repo_guide.is_file():
        return repo_guide
    return None


def _slice_agent_guide(full_text: str, section: str) -> str:
    title, *sections = full_text.split("\n## ")
    for block in sections:
        heading, _, _ = block.partition("\n")
        if heading.lower() == section:
            return f"{title.rstrip()}\n\n## {block.rstrip()}\n"
    raise click.ClickException(f"Missing {section!r} section in AGENT_GUIDE.md")


@main.command("agent-guide")
@click.option(
    "--section",
    type=click.Choice(("workflow", "pack", "run", "cache", "widgets")),
    default=None,
    help="Print only a specific section of the agent reference.",
)
@click.option("--all", "show_all", is_flag=True, help="Print the complete agent reference.")
def agent_guide_cmd(section: str | None, show_all: bool) -> None:
    """Print the PLynx agent quick reference. Use --all for the complete guide."""
    if section is not None and show_all:
        raise click.UsageError("--all cannot be combined with --section")
    guide_path = _find_agent_guide()
    if guide_path is None:
        click.echo("error: AGENT_GUIDE.md not found in installation", err=True)
        sys.exit(1)
    from plynx.cli.update_check import check_for_update

    update_info = check_for_update(find_workspace_root())
    if update_info is not None:
        installed_ver, latest_ver = update_info
        click.echo(
            f"> **Note:** PLynx v{latest_ver} is available (installed: v{installed_ver}). "
            "Let the user know they can upgrade (`uv tool upgrade plynx` or `pip install -U plynx`); "
            "do NOT upgrade automatically without asking.\n"
        )
    guide = guide_path.read_text(encoding="utf-8")
    click.echo(guide if show_all else _slice_agent_guide(guide, section or "start here"), nl=False)
