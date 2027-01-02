"""Pydantic models for statuses, run state, SSE events, and REST API bodies.

Single source of truth for REST/SSE contracts and generated TypeScript types (Task 0.4).
"""

from __future__ import annotations

import json
from enum import StrEnum
from typing import Annotated, Any, Literal

from plynx_sdk.protocol import (
    AgentProvider as AgentProvider,
)
from plynx_sdk.protocol import (
    AgentTurnStatus as AgentTurnStatus,
)
from plynx_sdk.protocol import CheckpointQuestion, is_typed_answer, validate_batch_answers
from plynx_sdk.protocol import (
    CombinedLogSource as CombinedLogSource,
)
from plynx_sdk.protocol import (
    GraphEditPolicy as GraphEditPolicy,
)
from plynx_sdk.protocol import (
    SideEffect as SideEffect,
)
from plynx_sdk.protocol import (
    ValidatorMode as ValidatorMode,
)
from plynx_sdk.run_title import MAX_RUN_TITLE_LEN
from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from plynx import __version__
from plynx.workflow.models import Workflow


def normalize_run_title(title: str | None) -> str | None:
    """Validate and trim a title supplied by a user."""
    if title is None:
        return None
    if any(ord(char) < 32 for char in title):
        raise ValueError("Run title must be a single line without control characters")
    title = title.strip()
    if len(title) > MAX_RUN_TITLE_LEN:
        raise ValueError(f"Run title must be at most {MAX_RUN_TITLE_LEN} characters")
    return title or None


_UserRunTitle = Annotated[str | None, AfterValidator(normalize_run_title)]


class NodeStatus(StrEnum):
    """Node execution statuses (ARCHITECTURE.md section 'Statuses')."""

    PENDING = "PENDING"
    BUILDING_ENVIRONMENT = "BUILDING_ENVIRONMENT"
    RUNNING = "RUNNING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELED = "CANCELED"
    BLOCKED = "BLOCKED"


class RunStatus(StrEnum):
    """Run execution statuses (ARCHITECTURE.md section 'Statuses')."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    WAITING_FOR_USER = "WAITING_FOR_USER"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"
    CANCELED = "CANCELED"


InputReviewMode = Literal["missing", "review"]
InputSource = Literal["cli", "api", "stage", "preset", "default"]


class StageGateStatus(StrEnum):
    """Stage gate approval statuses (PROTOCOL.md section 7)."""

    WAITING = "WAITING"
    APPROVED = "APPROVED"


class StageGateKind(StrEnum):
    """Kind of stage gate: pre-stage input collection or post-stage approval."""

    INPUT = "input"
    APPROVAL = "approval"


class NodeLogStream(StrEnum):
    """Stream identifier carried by SSE ``node_log`` events."""

    STDOUT = "stdout"
    STDERR = "stderr"
    COMBINED = "combined"


PortType = Literal["str", "int", "float", "bool", "json", "file", "directory"]
LogStream = Literal["stdout", "stderr"]
EventType = Literal[
    "run_status",
    "node_status",
    "node_checkpoint",
    "checkpoint_resolved",
    "stage_approval",
    "stage_resolved",
    "node_log",
    "node_progress",
]


# ---------------------------------------------------------------------------
# Run state models (PROTOCOL.md sections 7 & 10)
# ---------------------------------------------------------------------------


class NodeProgress(BaseModel):
    """Latest state of an operation's progress bar, as kept in ``progress.json``."""

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    desc: str
    n: int | float
    total: int | float | None
    unit: str
    postfix: str
    started_at: float
    updated_at: float


class NodeSavedItems(BaseModel):
    """Count of saved items from ``items.json``, when the operation uses them."""

    model_config = ConfigDict(extra="forbid", strict=True)

    done: int
    total: int | None


class NodeRunState(BaseModel):
    """Per-node execution state within a run."""

    model_config = ConfigDict(extra="forbid")

    node_id: str
    status: NodeStatus
    cache_hit: bool = False
    cache_key: str | None = None
    attempt: int = 0
    exit_code: int | None = None
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)
    started_at: float | None = None
    finished_at: float | None = None
    progress: NodeProgress | None = None
    saved_items: NodeSavedItems | None = None


SINGLE_QUESTION_ID = "default"


class CheckpointQuestionState(BaseModel):
    """One question of a checkpoint prompt."""

    model_config = ConfigDict(extra="forbid")

    id: str
    question: str
    header: str = ""
    options: list[str] = Field(default_factory=list)
    multi_select: bool = False
    allow_freeform: bool = True
    repair_input: str | None = None


def is_batch_checkpoint(questions: list[CheckpointQuestionState]) -> bool:
    """Return whether answers are a map of question id to value (not a single string)."""
    if not questions:
        return False
    return not (len(questions) == 1 and questions[0].id == SINGLE_QUESTION_ID)


class StageOutputRetarget(BaseModel):
    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)

    stage: str
    from_ref: str = Field(alias="from")
    to: str


class GraphPatchModel(BaseModel):
    """Proposed dynamic DAG patch inside an agent turn or confirmation checkpoint."""

    model_config = ConfigDict(extra="forbid")

    reason: str
    add_nodes: dict[str, dict[str, Any]] = Field(default_factory=dict)
    rewire_inputs: dict[str, dict[str, Any]] = Field(default_factory=dict)
    retarget_stage_outputs: list[StageOutputRetarget] = Field(default_factory=list)


class CheckpointState(BaseModel):
    """State of a checkpoint prompt requested by a node.

    ``questions`` is empty for rows created before batch checkpoints; treat it as one
    ``default`` question built from ``question`` / ``options`` / ``allow_freeform``.
    For batch checkpoints ``answer`` holds the JSON-encoded answer map and ``answers`` the
    decoded map.
    """

    model_config = ConfigDict(extra="forbid")
    occurrence_id: str | None = None

    node_id: str
    checkpoint_id: str
    question: str
    options: list[str] | None = None
    allow_freeform: bool = False
    questions: list[CheckpointQuestionState] = Field(default_factory=list)
    typed: dict[str, Any] | None = None
    graph_patch: GraphPatchModel | None = None
    answer: str | None = None
    answers: dict[str, str | list[str]] | None = None
    created_at: float
    answered_at: float | None = None

    def validate_answer(self, encoded: str) -> str | dict[str, Any]:
        if self.typed is not None:
            proposal = json.loads(encoded)
            if not is_typed_answer(proposal):
                raise ValueError("Expected a typed answer")
            return dict(proposal)
        if is_batch_checkpoint(self.questions):
            return validate_batch_answers(
                [CheckpointQuestion(**q.model_dump()) for q in self.questions], json.loads(encoded)
            )
        if not encoded.strip() or (
            self.options and not self.allow_freeform and encoded not in self.options
        ):
            raise ValueError("Expected a non-empty answer matching the checkpoint options")
        return encoded


class StageGateState(BaseModel):
    """State of a stage gate (input collection or post-stage approval)."""

    model_config = ConfigDict(extra="forbid")

    stage_id: str
    kind: StageGateKind = StageGateKind.APPROVAL
    occurrence_id: str
    fields: list[StageInputField] = Field(default_factory=list)
    status: StageGateStatus
    created_at: float
    decided_at: float | None = None


class RunSummary(BaseModel):
    """Summary row for a run in ``GET /runs``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str | None = None
    parent_run_id: str | None = None
    workflow_path: str
    workflow_sha256: str
    status: RunStatus
    owner_pid: int | None = None
    cancel_requested: bool = False
    pinned: bool = False
    created_at: float
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None


class NodePosition(BaseModel):
    """2D canvas position for a node in the layout sidecar."""

    model_config = ConfigDict(extra="forbid")

    x: float
    y: float


class Viewport(BaseModel):
    """Canvas viewport coordinates and zoom in the layout sidecar."""

    model_config = ConfigDict(extra="forbid")

    x: float = 0.0
    y: float = 0.0
    zoom: float = 1.0


class WorkflowLayout(BaseModel):
    """Layout sidecar ``.<name>.layout.json`` (PROTOCOL.md section 2)."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(default=1, alias="schema")
    nodes: dict[str, NodePosition] = Field(default_factory=dict)
    stage_positions: dict[str, NodePosition] | None = None
    viewport: Viewport | None = None


class ResetWrite(BaseModel):
    node_id: str
    op: str


# Older reset responses and persisted receipts omit the edit fields.
_RESET_EDIT_FIELD: dict[str, Any] = {"x-ts-optional": True}


class NodeResetDetail(BaseModel):
    roots: list[str]
    affected_nodes: list[str]
    external_writes: list[ResetWrite] = Field(default_factory=list)
    cleared_inputs: dict[str, Any] = Field(default_factory=dict)
    overrides: dict[str, Any] = Field(default_factory=dict, json_schema_extra=_RESET_EDIT_FIELD)
    override_sources: dict[str, InputSource] = Field(
        default_factory=dict, json_schema_extra=_RESET_EDIT_FIELD
    )


class DecisionOccurrence(BaseModel):
    """Frozen request and its committed resolution in run-local arrival order."""

    sequence: int
    occurrence_id: str
    kind: Literal["input", "approval", "checkpoint", "dag_changed", "node_reset", "duplicated_from"]
    typed: dict[str, Any] | None = None
    reset: NodeResetDetail | None = None
    stage_id: str | None = None
    node_id: str | None = None
    checkpoint_id: str | None = None
    label: str | None = None
    fields: list[StageInputField] = Field(default_factory=list)
    questions: list[CheckpointQuestionState] = Field(default_factory=list)
    answer: Any = None
    source: str | None = None
    input_sources: dict[str, InputSource] = Field(default_factory=dict)
    created_at: float
    decided_at: float | None = None
    outcome: Literal["open", "answered", "canceled", "superseded", "applied"] = "open"
    historical_detail: Literal["recorded", "partial"] = "recorded"


class RecordedPort(BaseModel):
    """A submitted, materialized or produced port in the selected run."""

    node_id: str
    port: str
    direction: Literal["input", "output"]
    status: Literal[
        "submitted", "consumed", "produced", "never_produced", "cleaned_up", "unavailable"
    ]
    value: Any = None


class RunState(BaseModel):
    """Full state of a run returned by ``GET /runs/{id}``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    title: str | None = None
    parent_run_id: str | None = None
    workflow_path: str
    workflow_sha256: str
    status: RunStatus
    input_review_mode: InputReviewMode = "missing"
    input_sources: dict[str, InputSource] = Field(default_factory=dict)
    run_inputs: dict[str, Any] = Field(default_factory=dict)
    owner_pid: int | None = None
    cancel_requested: bool = False
    pinned: bool = False
    created_at: float
    started_at: float | None = None
    finished_at: float | None = None
    error: str | None = None
    nodes: dict[str, NodeRunState] = Field(default_factory=dict)
    checkpoints: list[CheckpointState] = Field(default_factory=list)
    decisions: list[DecisionOccurrence] = Field(default_factory=list)
    recorded_ports: list[RecordedPort] = Field(default_factory=list)
    event_seq: int | None = None
    stage_gates: dict[str, StageGateState] = Field(default_factory=dict)
    workflow_snapshot: Workflow | None = None
    layout_snapshot: WorkflowLayout | None = None


# ---------------------------------------------------------------------------
# Eight event types as a tagged union (PROTOCOL.md section 9)
# ---------------------------------------------------------------------------


class RunStatusData(BaseModel):
    """Payload for ``run_status`` events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: RunStatus
    title: str | None = None
    error: str | None = None


class NodeStatusData(BaseModel):
    """Payload for ``node_status`` events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    node_id: str
    status: NodeStatus
    cache_hit: bool = False
    attempt: int = 0
    exit_code: int | None = None
    error: str | None = None
    warnings: list[str] = Field(default_factory=list)


class NodeCheckpointData(BaseModel):
    """Payload for ``node_checkpoint`` events."""

    model_config = ConfigDict(extra="forbid")
    occurrence_id: str | None = None

    run_id: str
    node_id: str
    checkpoint_id: str
    question: str
    options: list[str] | None = None
    allow_freeform: bool = False
    questions: list[CheckpointQuestionState] = Field(default_factory=list)
    typed: dict[str, Any] | None = None
    graph_patch: GraphPatchModel | None = None


class CheckpointResolvedData(BaseModel):
    """Payload for ``checkpoint_resolved`` events."""

    model_config = ConfigDict(extra="forbid")
    occurrence_id: str | None = None

    run_id: str
    node_id: str
    checkpoint_id: str


class StageApprovalData(BaseModel):
    """Payload for ``stage_approval`` events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    stage_id: str
    title: str
    occurrence_id: str | None = None
    fields: list[StageInputField] = Field(default_factory=list)
    kind: StageGateKind = StageGateKind.APPROVAL


class StageResolvedData(BaseModel):
    """Payload for ``stage_resolved`` events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    stage_id: str
    occurrence_id: str | None = None
    kind: StageGateKind = StageGateKind.APPROVAL


class NodeLogData(BaseModel):
    """Payload for ``node_log`` SSE events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    node_id: str
    stream: NodeLogStream
    offset: int = Field(ge=0)
    lines: list[str]


class NodeProgressData(BaseModel):
    """Payload for ``node_progress`` SSE events."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    node_id: str
    progress: NodeProgress


class CombinedLogEntry(BaseModel):
    """Single ordered entry in ``logs/<node_id>.combined.jsonl`` and ``GET .../logs/all``."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    source: CombinedLogSource
    text: str
    turn_index: int | None = None
    provider: str | None = None
    status: AgentTurnStatus | None = None
    attempt: int | None = None


class CombinedLogsResponse(BaseModel):
    """Response body for ``GET /runs/{run_id}/nodes/{node_id}/logs/all``."""

    model_config = ConfigDict(extra="forbid")

    entries: list[CombinedLogEntry] = Field(default_factory=list)
    next_seq: int = Field(default=0, ge=0)
    ordered: bool = True


class RunStatusEvent(BaseModel):
    """Event emitted when the overall run status changes."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    type: Literal["run_status"] = "run_status"
    data: RunStatusData


class NodeStatusEvent(BaseModel):
    """Event emitted when a node's status changes."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    type: Literal["node_status"] = "node_status"
    data: NodeStatusData


class NodeCheckpointEvent(BaseModel):
    """Event emitted when a node pauses at a checkpoint."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    type: Literal["node_checkpoint"] = "node_checkpoint"
    data: NodeCheckpointData


class CheckpointResolvedEvent(BaseModel):
    """Event emitted when an open checkpoint receives an answer."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    type: Literal["checkpoint_resolved"] = "checkpoint_resolved"
    data: CheckpointResolvedData


class StageApprovalEvent(BaseModel):
    """Event emitted when a stage with ``require_approval: true`` awaits approval."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    type: Literal["stage_approval"] = "stage_approval"
    data: StageApprovalData


class StageResolvedEvent(BaseModel):
    """Event emitted when a stage approval gate is approved."""

    model_config = ConfigDict(extra="forbid")

    seq: int = Field(ge=1)
    ts: float
    type: Literal["stage_resolved"] = "stage_resolved"
    data: StageResolvedData


class NodeLogEvent(BaseModel):
    """SSE-only log batch event (not stored in ``events.jsonl``; ``seq`` is omitted)."""

    model_config = ConfigDict(extra="forbid")

    seq: int | None = None
    ts: float
    type: Literal["node_log"] = "node_log"
    data: NodeLogData


class NodeProgressEvent(BaseModel):
    """SSE-only progress event (not stored in ``events.jsonl``; ``seq`` is omitted)."""

    model_config = ConfigDict(extra="forbid")

    seq: int | None = None
    ts: float
    type: Literal["node_progress"] = "node_progress"
    data: NodeProgressData


RunEvent = Annotated[
    RunStatusEvent
    | NodeStatusEvent
    | NodeCheckpointEvent
    | CheckpointResolvedEvent
    | StageApprovalEvent
    | StageResolvedEvent
    | NodeLogEvent
    | NodeProgressEvent,
    Field(discriminator="type"),
]


# ---------------------------------------------------------------------------
# Registry and REST API request/response models (PROTOCOL.md sections 2, 3, 10)

# ---------------------------------------------------------------------------


class ValueTypeSpec(BaseModel):
    """Named JSON record schema with a version, validator reference, and example."""

    id: str
    version: int
    json_schema: dict[str, Any]
    validator: str
    example: Any


WidgetViewName = Literal["mini", "full"]


class WidgetViewSpec(BaseModel):
    """Package-relative view assets and the view's edit capability."""

    model_config = ConfigDict(extra="forbid", strict=True)

    html: str
    css: str | None = None
    js: str | None = None
    editable: bool
    confirm_edits: bool = False


class WidgetSpec(BaseModel):
    """Port-specific renderer binding with compatible schema versions and static context."""

    id: str
    value_id: str
    versions: list[int]
    views: dict[WidgetViewName, WidgetViewSpec]
    context: dict[str, Any] = Field(default_factory=dict)


class WidgetAssetBundle(BaseModel):
    """Loaded HTML/CSS/JS for a compatible view. Runtime state arrives over the bridge."""

    model_config = ConfigDict(extra="forbid")

    widget_id: str
    value_id: str
    version: int
    view: WidgetViewName
    editable: bool
    html: str
    css: str | None = None
    js: str | None = None


class InputPortSpec(BaseModel):
    """Input port schema in a registry entry."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type: PortType
    value_type: ValueTypeSpec | None = None
    widget: WidgetSpec | None = None
    media: str | None = None
    uri_kind: Literal["file", "directory"] | None = None
    options: list[str | int] | None = None
    suggestions: list[str] | None = None
    min: int | float | None = None
    max: int | float | None = None
    step: int | float | None = None
    nullable: bool = False
    required: bool = True
    default: Any = None
    description: str | None = None


class OutputPortSpec(BaseModel):
    """Output port schema in a registry entry."""

    model_config = ConfigDict(extra="forbid")

    name: str
    type: PortType
    value_type: ValueTypeSpec | None = None
    widget: WidgetSpec | None = None
    media: str | None = None
    description: str | None = None


class OpEntry(BaseModel):
    """Operation registry entry returned by ``GET /ops``."""

    model_config = ConfigDict(extra="forbid")

    id: str
    pack: str
    module: str
    name: str
    kind: Literal["class", "function"]
    agent_role: Literal["agent", "validator"] | None = None
    allow_graph_edits: GraphEditPolicy | None = None
    title: str
    category: str = "Uncategorized"
    cacheable: bool = True
    side_effects: SideEffect = SideEffect.NONE
    description: str = ""
    inputs: list[InputPortSpec] = Field(default_factory=list)
    outputs: list[OutputPortSpec] = Field(default_factory=list)
    allow_extra_inputs: bool = False
    extra_inputs_type: InputPortSpec | None = None
    source: str
    valid: bool = True
    error: str | None = None


class HealthResponse(BaseModel):
    """Response body for ``GET /health``."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    version: str = __version__


class WorkflowListItem(BaseModel):
    """Item in the response of ``GET /workflows``."""

    model_config = ConfigDict(extra="forbid")

    path: str
    name: str
    stage_count: int


class WorkflowDocument(BaseModel):
    """Request and response body for ``GET /workflows/{path}`` and ``PUT /workflows/{path}``."""

    model_config = ConfigDict(extra="forbid")

    workflow: Workflow
    layout: WorkflowLayout | None = None


class ValidationIssue(BaseModel):
    """Single validation error or warning returned by ``POST /workflows/validate``."""

    model_config = ConfigDict(extra="forbid")

    severity: Literal["error", "warning"]
    node_id: str | None = None
    stage_id: str | None = None
    message: str


class ValidateWorkflowRequest(BaseModel):
    """Request body for ``POST /workflows/validate``."""

    model_config = ConfigDict(extra="forbid")

    workflow: Workflow


class ValidateWorkflowResponse(BaseModel):
    """Response body for ``POST /workflows/validate``."""

    model_config = ConfigDict(extra="forbid")

    issues: list[ValidationIssue] = Field(default_factory=list)


class WorkflowInputSpec(InputPortSpec):
    """Unbound run input returned by ``GET /workflows/{path}/inputs``."""

    node_id: str
    required: bool = Field()
    stage_id: str


class StageInputField(InputPortSpec):
    """An editable stage input and its registry schema."""

    ref: str
    node_id: str
    label: str
    source: Literal["declared", "required"]
    has_preset: bool = False
    preset: Any = None


class StageOutputField(OutputPortSpec):
    """A featured stage output and its registry schema."""

    ref: str
    node_id: str
    label: str
    source: Literal["declared"] = "declared"


class StageFields(BaseModel):
    """Ordered stage fields returned by ``GET /workflows/{path}/stage-fields``."""

    model_config = ConfigDict(extra="forbid")

    stage_id: str
    inputs: list[StageInputField]
    outputs: list[StageOutputField]


class FilesystemEntry(BaseModel):
    name: str
    directory: bool


class FilesystemListing(BaseModel):
    path: str
    parent: str
    value: str
    entries: list[FilesystemEntry]


class UploadResponse(BaseModel):
    """Response body for ``POST /uploads``."""

    model_config = ConfigDict(extra="forbid")

    path: str


class DirectoryUploadResponse(BaseModel):
    """Published URI of a complete managed directory upload."""

    uri: str


class CreateRunRequest(BaseModel):
    """Request body for ``POST /runs``."""

    model_config = ConfigDict(extra="forbid")

    workflow_path: str
    title: _UserRunTitle = None
    input_review_mode: InputReviewMode = "missing"
    reviewed_stage: str | None = None
    occurrence_id: str | None = Field(default=None, min_length=1, max_length=128)
    inputs: dict[str, Any] = Field(default_factory=dict)
    no_cache: bool = False
    agent_provider: AgentProvider | None = None
    agent_model: str | None = None
    max_injected_nodes: int | None = Field(default=None, ge=0)
    workflow: Workflow | None = None
    layout: WorkflowLayout | None = None


class UpdateRunRequest(BaseModel):
    """Request body for ``PATCH /runs/{id}``."""

    model_config = ConfigDict(extra="forbid")

    title: _UserRunTitle = None


class CreateRunResponse(BaseModel):
    """Response body for ``POST /runs``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str


class DuplicateRunResponse(BaseModel):
    """Child and source IDs returned by ``POST /runs/{run_id}/duplicate``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    parent_run_id: str


class BaselineDriftAlert(BaseModel):
    """Recurring dynamic splice detected across recent runs of a workflow."""

    model_config = ConfigDict(extra="forbid")

    workflow_path: str
    injected_op: str
    upstream_op: str | None = None
    downstream_op: str | None = None
    occurrences: int
    window_runs: int
    message: str


class NodeExecutionStat(BaseModel):
    """Aggregated execution telemetry for a node across historical runs."""

    model_config = ConfigDict(extra="forbid")

    workflow_path: str
    node_id: str
    op: str = ""
    executions: int = 0
    cache_hits: int = 0
    cache_hit_rate: float = 0.0
    avg_duration_seconds: float | None = None
    failures: int = 0
    dynamic_injections: int = 0


class RunStatsResponse(BaseModel):
    """Response body for ``GET /runs/stats``."""

    model_config = ConfigDict(extra="forbid")

    total_runs: int = 0
    nodes: list[NodeExecutionStat] = Field(default_factory=list)
    drift_alerts: list[BaselineDriftAlert] = Field(default_factory=list)


class RunListResponse(BaseModel):
    """Response body for ``GET /runs``."""

    model_config = ConfigDict(extra="forbid")

    runs: list[RunSummary] = Field(default_factory=list)
    next_cursor: str | None = None
    drift_alerts: list[BaselineDriftAlert] | None = None


class ResetPlan(BaseModel):
    """Impact of a node reset and the identifier for the observed preview."""

    run_id: str
    roots: list[str]
    pending_edits: list[str] = Field(default_factory=list, json_schema_extra=_RESET_EDIT_FIELD)
    downstream_nodes: list[str]
    editable_inputs: dict[str, InputPortSpec] = Field(
        default_factory=dict, json_schema_extra=_RESET_EDIT_FIELD
    )
    prefill: dict[str, Any] = Field(default_factory=dict, json_schema_extra=_RESET_EDIT_FIELD)
    overrides: dict[str, Any] = Field(default_factory=dict, json_schema_extra=_RESET_EDIT_FIELD)
    validators: list[str]
    stage_input_fields: dict[str, list[StageInputField]]
    stage_approvals: list[str]
    external_writes: list[ResetWrite]
    plan_id: str = ""


class ResetPreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roots: list[str] = Field(default_factory=list)
    overrides: dict[str, Any] = Field(default_factory=dict)


class ResetApplyRequest(ResetPreviewRequest):
    plan_id: str
    acknowledged_writes: list[ResetWrite] = Field(default_factory=list)


class ResetApplyResponse(BaseModel):
    receipt: DecisionOccurrence
    run: RunState


class AnswerCheckpointRequest(BaseModel):
    """Request body for ``POST /runs/{id}/checkpoints/{node_id}/{checkpoint_id}/answer``."""

    model_config = ConfigDict(extra="forbid")
    occurrence_id: str | None = None

    typed: dict[str, Any] | None = None
    answer: str | None = None
    answers: dict[str, str | list[str]] | None = None


class CreateArtifactGrantsRequest(BaseModel):
    """Optional request body for ``POST /runs/{id}/reviews/{occurrence_id}/grants``."""

    model_config = ConfigDict(extra="forbid")

    ports: list[str] | None = None


class GrantedDirectoryEntry(BaseModel):
    """A directory entry resolved inside a scoped review artifact grant."""

    model_config = ConfigDict(extra="forbid")

    path: str
    sha256: str
    size_bytes: int
    media: str
    url: str


class ArtifactGrantHandle(BaseModel):
    """Renewable, read-only media access handle for one declared review artifact."""

    model_config = ConfigDict(extra="forbid")

    port: str
    kind: Literal["file", "directory"]
    filename: str | None = None
    sha256: str | None = None
    tree_sha256: str | None = None
    size_bytes: int | None = None
    media: str | None = None
    url: str | None = None
    entry_url_prefix: str | None = None
    expires_at: float
    entries: list[GrantedDirectoryEntry] | None = None


class ArtifactGrantsResponse(BaseModel):
    """Response body for ``POST /runs/{id}/reviews/{occurrence_id}/grants``."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    occurrence_id: str
    expires_at: float
    grants: dict[str, ArtifactGrantHandle] = Field(default_factory=dict)


class StageApproveRequest(BaseModel):
    """Request body for ``POST /runs/{id}/stages/{stage_id}/approve``."""

    model_config = ConfigDict(extra="forbid")

    occurrence_id: str


class StageInputsRequest(BaseModel):
    """Request body for ``POST /runs/{id}/stages/{stage_id}/inputs``."""

    model_config = ConfigDict(extra="forbid")

    occurrence_id: str
    inputs: dict[str, Any] = Field(default_factory=dict)


class CleanRequest(BaseModel):
    """Request body for ``POST /clean``."""

    model_config = ConfigDict(extra="forbid")

    days: int = Field(default=14, ge=0)
    dry_run: bool = False


class CleanResponse(BaseModel):
    """Response body for ``POST /clean``."""

    model_config = ConfigDict(extra="forbid")

    deleted_runs: int = 0
    deleted_blobs: int = 0
    deleted_item_folders: int = 0
    reclaimed_bytes: int = 0


class AgentTurnModel(BaseModel):
    """Single recorded coding-agent turn from ``agent_turns.json``."""

    model_config = ConfigDict(extra="forbid")

    turn_index: int
    provider: AgentProvider
    model: str = ""
    session_id: str | None = None
    status: AgentTurnStatus
    prompt_summary: str = ""
    outputs: dict[str, Any] | None = None
    questions: list[CheckpointQuestionState] = Field(default_factory=list)
    user_answers: dict[str, str | list[str]] | None = None
    graph_patch: GraphPatchModel | None = None
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    fingerprint: str | None = None
    started_at: float
    finished_at: float


class AgentTurnsResponse(BaseModel):
    """Response body for ``GET /runs/{id}/nodes/{node_id}/agent-turns``."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    schema_version: Literal[1] = Field(default=1, alias="schema")
    turns: list[AgentTurnModel] = Field(default_factory=list)


class ApiErrorDetail(BaseModel):
    """Error payload inside ``ApiErrorResponse``."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    fields: dict[str, str] | None = None
    issues: list[ValidationIssue] | None = None
    stage_fields: list[StageFields] | None = None


class ApiErrorResponse(BaseModel):
    """Standard REST error response body."""

    model_config = ConfigDict(extra="forbid")

    error: ApiErrorDetail
