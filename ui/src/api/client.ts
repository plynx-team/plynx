import type {
  AgentTurnsResponse,
  AnswerCheckpointRequest,
  ApiErrorDetail,
  ArtifactGrantsResponse,
  CombinedLogsResponse,
  CreateRunRequest,
  CreateRunResponse,
  DirectoryUploadResponse,
  DuplicateRunResponse,
  EventType,
  FilesystemListing,
  LogStream,
  OpEntry,
  ResetApplyRequest,
  ResetApplyResponse,
  ResetPlan,
  ResetPreviewRequest,
  RunEvent,
  RunListResponse,
  RunState,
  RunStatsResponse,
  UpdateRunRequest,
  UploadResponse,
  ValidateWorkflowRequest,
  ValidateWorkflowResponse,
  WidgetAssetBundle,
  WidgetViewName,
  Workflow,
  WorkflowDocument,
  StageFields,
  WorkflowListItem,
} from "./types.gen";

const EVENT_TYPES: ReadonlyArray<EventType> = [
  "run_status",
  "node_status",
  "node_checkpoint",
  "checkpoint_resolved",
  "stage_approval",
  "stage_resolved",
  "node_log",
];

export async function fetchOps(): Promise<Array<OpEntry>> {
  const response = await fetch("/api/v1/ops");
  if (!response.ok) {
    throw new Error(`Failed to fetch ops (${response.status})`);
  }
  return (await response.json()) as Array<OpEntry>;
}

export async function fetchWidgetBundle(
  widgetId: string,
  view: WidgetViewName,
  valueId: string,
  version: number,
  signal?: AbortSignal,
): Promise<WidgetAssetBundle> {
  const sep = widgetId.indexOf(":");
  if (sep <= 0 || sep === widgetId.length - 1) {
    throw new Error(`Invalid widget ID '${widgetId}'`);
  }
  const pack = widgetId.slice(0, sep);
  const name = widgetId.slice(sep + 1);
  const params = new URLSearchParams({
    value_id: valueId,
    version: String(version),
  });
  const response = await fetch(
    `/api/v1/widgets/${encodeURIComponent(pack)}/${encodeURIComponent(
      name,
    )}/${encodeURIComponent(view)}?${params.toString()}`,
    { signal },
  );
  if (!response.ok) throw await stageError(response);
  return (await response.json()) as WidgetAssetBundle;
}

export async function createReviewArtifactGrants(
  runId: string,
  occurrenceId: string,
  ports?: Array<string>,
  signal?: AbortSignal,
): Promise<ArtifactGrantsResponse> {
  const response = await fetch(
    `/api/v1/runs/${encodeURIComponent(runId)}/reviews/${encodeURIComponent(
      occurrenceId,
    )}/grants`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(ports ? { ports } : {}),
      signal,
    },
  );
  if (!response.ok) throw await stageError(response);
  return (await response.json()) as ArtifactGrantsResponse;
}

export interface FetchRunsOptions {
  limit?: number;
  cursor?: string;
  workflowPath?: string;
}

export async function fetchRuns(
  options?: FetchRunsOptions,
): Promise<RunListResponse> {
  const params = new URLSearchParams();
  if (options?.limit !== undefined) {
    params.set("limit", String(options.limit));
  }
  if (options?.cursor) {
    params.set("cursor", options.cursor);
  }
  if (options?.workflowPath) {
    params.set("workflow_path", options.workflowPath);
  }
  const qs = params.toString();
  const response = await fetch(`/api/v1/runs${qs ? `?${qs}` : ""}`);
  if (!response.ok) {
    throw new Error(`Failed to fetch runs (${response.status})`);
  }
  return (await response.json()) as RunListResponse;
}

export async function fetchRunStats(
  workflowPath?: string,
): Promise<RunStatsResponse> {
  const params = new URLSearchParams();
  if (workflowPath) {
    params.set("workflow_path", workflowPath);
  }
  const qs = params.toString();
  const response = await fetch(`/api/v1/runs/stats${qs ? `?${qs}` : ""}`);
  if (!response.ok) {
    throw new Error(`Failed to fetch run stats (${response.status})`);
  }
  return (await response.json()) as RunStatsResponse;
}

export async function fetchRunState(runId: string): Promise<RunState> {
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}`);
  if (!response.ok) {
    throw new Error(`Failed to fetch run ${runId} (${response.status})`);
  }
  return (await response.json()) as RunState;
}

export async function fetchWorkflows(): Promise<Array<WorkflowListItem>> {
  const response = await fetch("/api/v1/workflows");
  if (!response.ok) {
    throw new Error(`Failed to fetch workflows (${response.status})`);
  }
  return (await response.json()) as Array<WorkflowListItem>;
}

export async function fetchWorkflow(path: string): Promise<WorkflowDocument> {
  const response = await fetch(`/api/v1/workflows/${encodeURIComponent(path)}`);
  if (!response.ok) {
    throw new Error(`Failed to fetch workflow ${path} (${response.status})`);
  }
  return (await response.json()) as WorkflowDocument;
}

export async function saveWorkflow(
  path: string,
  doc: WorkflowDocument,
): Promise<WorkflowDocument> {
  const encodedPath = path
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
  const response = await fetch(`/api/v1/workflows/${encodedPath}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(doc),
  });
  if (!response.ok) {
    const errorBody = await response.json().catch(() => null);
    const msg =
      errorBody?.error?.message ||
      `Failed to save workflow ${path} (${response.status})`;
    throw new Error(msg);
  }
  return (await response.json()) as WorkflowDocument;
}

export async function validateWorkflowApi(
  workflow: Workflow,
): Promise<ValidateWorkflowResponse> {
  const payload: ValidateWorkflowRequest = { workflow };
  const response = await fetch("/api/v1/workflows/validate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw new Error(`Failed to validate workflow (${response.status})`);
  }
  return (await response.json()) as ValidateWorkflowResponse;
}

export async function fetchStageFields(path: string, draft?: Workflow | null): Promise<StageFields[]> {
  const response = draft
    ? await fetch("/api/v1/workflows/stage-fields", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({workflow: draft}) })
    : await fetch(`/api/v1/workflows/${encodeURIComponent(path)}/stage-fields`);
  if (!response.ok) throw await stageError(response);
  return response.json();
}

export class StageFormError extends Error {
  constructor(
    message: string,
    readonly fields: Record<string, string>,
    readonly issues: ApiErrorDetail["issues"] = undefined,
    readonly stageFields: ApiErrorDetail["stage_fields"] = undefined,
  ) { super(message); }
}

async function stageError(response: Response): Promise<StageFormError> {
  const body = await response.json().catch(() => null);
  const error: ApiErrorDetail | undefined = body?.error;
  return new StageFormError(
    error?.message ?? `Request failed (${response.status})`,
    error?.fields ?? {},
    error?.issues,
    error?.stage_fields,
  );
}

export async function createRun(
  req: CreateRunRequest,
): Promise<CreateRunResponse> {
  const response = await fetch("/api/v1/runs", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(req),
  });
  if (!response.ok) {
    throw await stageError(response);
  }
  return (await response.json()) as CreateRunResponse;
}

export async function updateRunTitle(runId: string, title: string | null): Promise<RunState> {
  const body: UpdateRunRequest = { title };
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await stageError(response);
  return response.json();
}

export async function cancelRun(runId: string): Promise<void> {
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}/cancel`, {
    method: "POST",
  });
  if (!response.ok) {
    throw new Error(`Failed to cancel run ${runId} (${response.status})`);
  }
}

export async function duplicateRun(runId: string): Promise<DuplicateRunResponse> {
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}/duplicate`, {
    method: "POST",
  });
  if (!response.ok) throw await stageError(response);
  return response.json();
}

export function previewReset(runId: string, body: ResetPreviewRequest): Promise<ResetPlan> {
  return postReset(runId, "preview", body);
}

export function applyReset(runId: string, body: ResetApplyRequest): Promise<ResetApplyResponse> {
  return postReset(runId, "apply", body);
}

async function postReset<T>(runId: string, action: string, body: ResetPreviewRequest): Promise<T> {
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}/reset/${action}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw await stageError(response);
  return response.json();
}

export async function resumeRun(runId: string): Promise<CreateRunResponse> {
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}/resume`, {
    method: "POST",
  });
  if (!response.ok) {
    throw new Error(`Failed to resume run ${runId} (${response.status})`);
  }
  return (await response.json()) as CreateRunResponse;
}

export async function answerCheckpoint(
  runId: string,
  nodeId: string,
  checkpointId: string,
  answer: string | Record<string, string | string[]>,
  occurrenceId?: string | null,
): Promise<void> {
  const payload: AnswerCheckpointRequest =
    typeof answer === "string" ? { answer } : { answers: answer };
  if (occurrenceId) payload.occurrence_id = occurrenceId;
  const response = await fetch(
    `/api/v1/runs/${encodeURIComponent(runId)}/checkpoints/${encodeURIComponent(
      nodeId,
    )}/${encodeURIComponent(checkpointId)}/answer`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) {
    throw new Error(
      `Failed to answer checkpoint ${checkpointId} (${response.status})`,
    );
  }
}

export async function answerTypedCheckpoint(
  runId: string,
  nodeId: string,
  checkpointId: string,
  typed: Record<string, unknown>,
  occurrenceId: string,
): Promise<void> {
  const payload: AnswerCheckpointRequest = {
    occurrence_id: occurrenceId,
    typed,
  };
  const response = await fetch(
    `/api/v1/runs/${encodeURIComponent(runId)}/checkpoints/${encodeURIComponent(
      nodeId,
    )}/${encodeURIComponent(checkpointId)}/answer`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    },
  );
  if (!response.ok) throw await stageError(response);
}

export function approveStage(runId: string, stageId: string, occurrenceId: string): Promise<void> {
  return submitGate(runId, stageId, "approve", { occurrence_id: occurrenceId });
}

export function submitStageInputs(runId: string, stageId: string, occurrenceId: string, inputs: Record<string, unknown>): Promise<void> {
  return submitGate(runId, stageId, "inputs", { occurrence_id: occurrenceId, inputs });
}

async function submitGate(runId: string, stageId: string, action: string, body: object): Promise<void> {
  const response = await fetch(`/api/v1/runs/${encodeURIComponent(runId)}/stages/${encodeURIComponent(stageId)}/${action}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!response.ok) throw await stageError(response);
}

export async function fetchNodeLogs(
  runId: string,
  nodeId: string,
  offset = 0,
  stream: LogStream = "stdout",
): Promise<{ lines: Array<string>; offset: number }> {
  const response = await fetch(
    `/api/v1/runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(
      nodeId,
    )}/logs/${encodeURIComponent(stream)}?offset=${offset}`,
  );
  if (!response.ok) {
    throw new Error(
      `Failed to fetch logs for node ${nodeId} (${response.status})`,
    );
  }
  const text = await response.text();
  const nextOffsetHeader = response.headers.get("X-Next-Offset");
  const nextOffset =
    nextOffsetHeader !== null && !Number.isNaN(Number(nextOffsetHeader))
      ? Number(nextOffsetHeader)
      : offset + text.length;
  const lines = text
    ? text.split(/\r?\n/).filter((line, idx, arr) => !(idx === arr.length - 1 && line === ""))
    : [];
  return { lines, offset: nextOffset };
}

export async function fetchNodeCombinedLogs(
  runId: string,
  nodeId: string,
  afterSeq = 0,
): Promise<CombinedLogsResponse> {
  const response = await fetch(
    `/api/v1/runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(
      nodeId,
    )}/logs/all?after_seq=${afterSeq}`,
  );
  if (!response.ok) {
    throw new Error(
      `Failed to fetch combined logs for node ${nodeId} (${response.status})`,
    );
  }
  return (await response.json()) as CombinedLogsResponse;
}

export async function fetchNodeAgentTurns(
  runId: string,
  nodeId: string,
): Promise<AgentTurnsResponse> {
  const response = await fetch(
    `/api/v1/runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(
      nodeId,
    )}/agent-turns`,
  );
  if (!response.ok) {
    throw new Error(
      `Failed to fetch agent turns for node ${nodeId} (${response.status})`,
    );
  }
  return (await response.json()) as AgentTurnsResponse;
}

export async function uploadFile(file: File, signal?: AbortSignal): Promise<UploadResponse> {
  const formData = new FormData();
  formData.append("file", file);
  const response = await fetch("/api/v1/uploads", {
    method: "POST",
    body: formData,
    signal,
  });
  if (!response.ok) throw await stageError(response);
  return (await response.json()) as UploadResponse;
}

export async function uploadDirectory(
  files: File[],
  signal: AbortSignal,
): Promise<DirectoryUploadResponse> {
  const paths = files.map((file) => file.webkitRelativePath);
  if (paths.some((path) => !path)) {
    throw new Error("This browser did not provide folder paths. Use a browser with folder selection support.");
  }
  const form = new FormData();
  form.set("paths", JSON.stringify(paths));
  for (const file of files) form.append("files", file, "entry");
  const response = await fetch("/api/v1/uploads/directory", {
    method: "POST",
    body: form,
    signal,
  });
  if (!response.ok) throw await stageError(response);
  return (await response.json()) as DirectoryUploadResponse;
}

export interface SubscribeRunEventsOptions {
  follow?: boolean;
  after?: number | null;
  logOffset?: number;
}

interface SharedSubscription {
  source: EventSource;
  listeners: Set<(event: RunEvent) => void>;
  errorListeners: Set<(err: Event) => void>;
}

const sharedSubscriptions = new Map<string, SharedSubscription>();

export function subscribeRunEvents(
  runId: string,
  onEvent: (event: RunEvent) => void,
  onError?: (err: Event) => void,
  options?: SubscribeRunEventsOptions,
): () => void {
  const params = new URLSearchParams();
  if (options?.follow) params.set("follow", "true");
  if (options?.after != null) params.set("last_event_id", String(options.after));
  if (options?.logOffset !== undefined) {
    params.set("log_offset", String(options.logOffset));
  }
  const query = params.toString();
  const url = `/api/v1/runs/${encodeURIComponent(runId)}/stream${
    query ? `?${query}` : ""
  }`;

  let sub = sharedSubscriptions.get(url);
  if (!sub) {
    const source = new EventSource(url);
    const listeners = new Set<(event: RunEvent) => void>();
    const errorListeners = new Set<(err: Event) => void>();

    const handleMessage = (ev: MessageEvent<string>) => {
      const parsed = JSON.parse(ev.data) as RunEvent;
      for (const listener of listeners) {
        listener(parsed);
      }
    };

    for (const eventName of EVENT_TYPES) {
      source.addEventListener(eventName, handleMessage as EventListener);
    }

    let disconnected = false;
    source.onopen = (event: Event) => {
      if (disconnected) {
        disconnected = false;
        for (const refresh of errorListeners) refresh(event);
      }
    };
    source.onerror = (err: Event) => {
      disconnected = true;
      for (const errorListener of errorListeners) {
        errorListener(err);
      }
    };

    sub = { source, listeners, errorListeners };
    sharedSubscriptions.set(url, sub);
  }

  sub.listeners.add(onEvent);
  if (onError) {
    sub.errorListeners.add(onError);
  }

  return () => {
    const currentSub = sharedSubscriptions.get(url);
    if (!currentSub) return;
    currentSub.listeners.delete(onEvent);
    if (onError) {
      currentSub.errorListeners.delete(onError);
    }
    if (currentSub.listeners.size === 0) {
      currentSub.source.close();
      sharedSubscriptions.delete(url);
    }
  };
}

export async function browseFilesystem(
  kind: "file" | "directory",
  path: string,
  signal: AbortSignal,
  media?: string,
): Promise<FilesystemListing> {
  const query = new URLSearchParams({ kind, path });
  if (media) query.set("media", media);
  const response = await fetch(`/api/v1/filesystem?${query}`, { signal });
  if (!response.ok) throw new Error("Cannot open this directory.");
  return response.json();
}
