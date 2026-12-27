import { useEffect, useState } from "react";
import type {
  GraphEditPolicy,
  NodeSpec,
  OpEntry,
  OutputPortSpec,
  RecordedPort,
  RunState,
  Stage,
  ValueTypeSpec,
  WidgetSpec,
  Workflow,
} from "../api/types.gen";
import {
  FeatherIcon,
  getPortIconColor,
  getPortIconName,
} from "../components/FeatherIcon";
import { ResetReceipts } from "../components/OperationReset";
import { ResetDraftBadges, ResetParameters } from "../components/ResetParameters";
import { PropertiesBarAside } from "../components/PropertiesBarAside";
import { checkpointOccurrence, getOpenNodeCheckpoints } from "../components/runStages";
import { CheckpointCard } from "../stepper/CheckpointCard";
import {
  MAX_TEXT_PREVIEW_BYTES,
  canPreviewArtifact,
  detectPreviewKind,
  unwrapScalarOutput,
} from "../previewers/ArtifactPreviewDialog";
import { ArtifactViewerLink } from "../previewers/ArtifactViewerLink";
import { canOpenArtifactInViewer } from "../previewers/artifactTypes";
import { CsvPreviewer } from "../previewers/CsvPreviewer";
import {
  MAX_DIRECTORY_ZIP_BYTES,
  formatDirectorySummary,
  summarizeDirectoryValue,
} from "../previewers/DirectoryPreviewer";
import { ImagePreviewer } from "../previewers/ImagePreviewer";
import { JsonPreviewer } from "../previewers/JsonPreviewer";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { TextPreviewer } from "../previewers/TextPreviewer";
import {
  DEFAULT_STAGE_ID,
  DEFAULT_STAGE_TITLE,
  getOrderedStageIds,
  resolveNodePorts,
} from "./layout";
import {
  describeRecordedPort,
  extractRecordedScalarValue,
  includeRecordedPorts,
  recordedInputSource,
} from "./recordedPorts";
import { TypedValueHost } from "../widgets";
import { LiteralWidget } from "./LiteralWidget";
import { toSnakeCaseId } from "./mutations";
import type { NodeDiff } from "./runDiff";
import { StageFieldLabel, StagePinButton, type StageFieldActions } from "./StageFieldControls";
import { StageInspectorPanel } from "./StageInspectorPanel";
import {
  extractNodeRef,
  extractValidatorStageId,
  getCacheHint,
  getStatusHint,
  isStageValidatorNodeId,
} from "./types";
import { getCompatibleUpstreamOutputs, validateStageChange } from "./validation";

export interface ArtifactPreviewTarget {
  title: string;
  url: string;
  filename?: string;
  mediaType?: string;
  sizeBytes?: number;
  outputKind?: string;
  valueType?: ValueTypeSpec | null;
  widget?: WidgetSpec | null;
  scalarValue?: unknown;
  hasScalarValue?: boolean;
}

export type OperationTab = "Inputs" | "Outputs";

export interface NodeInspectorProps extends StageFieldActions {
  inline?: boolean;
  operationTab?: OperationTab;
  onChangeTab?: (tab: OperationTab) => void;
  onClose?: () => void;
  nodeId: string | undefined;
  selectedStageId?: string | undefined;
  onSelectStage?: (stageId: string | undefined) => void;
  workflow: Workflow;
  opsMap: Record<string, OpEntry>;
  runState?: RunState | null;
  nodeDiff?: NodeDiff;
  readOnly?: boolean;
  onUpdateNodeSpec?: (
    nodeId: string,
    updater: (spec: NodeSpec) => NodeSpec,
  ) => void;
  onBindReference?: (
    targetNodeId: string,
    targetPort: string,
    sourceNodeId: string,
    sourcePort: string,
  ) => void;
  onUnbindInput?: (targetNodeId: string, targetPort: string) => void;
  onPreviewArtifact?: (target: ArtifactPreviewTarget) => void;
  onCheckpointAnswered?: () => void;
  onAddStage?: (
    stageId: string,
    title?: string,
    options?: { requireApproval?: boolean },
  ) => void;
  onUpdateStage?: (
    stageId: string,
    updates: Stage,
  ) => void;
  onDeleteStage?: (
    stageId: string,
    options?: { reassignToStageId?: string; deleteNodes?: boolean },
  ) => void;
  onReorderStages?: (
    newOrder: string[],
  ) => { success: boolean; reason?: string };
}

export function buildOutputPreviewTarget(
  runId: string,
  nodeId: string,
  output: OutputPortSpec,
  recorded?: RecordedPort,
): ArtifactPreviewTarget {
  const url = `/api/v1/runs/${encodeURIComponent(runId)}/nodes/${encodeURIComponent(
    nodeId,
  )}/outputs/${encodeURIComponent(output.name)}`;
  const manifest =
    recorded?.value && typeof recorded.value === "object"
      ? (recorded.value as Record<string, unknown>)
      : undefined;
  const outputKind =
    typeof manifest?.kind === "string" ? manifest.kind : undefined;
  const manifestMedia =
    typeof manifest?.media === "string" ? manifest.media : undefined;
  const manifestFilename =
    typeof manifest?.filename === "string" ? manifest.filename : undefined;
  const sizeBytes =
    typeof manifest?.size_bytes === "number"
      ? manifest.size_bytes
      : undefined;

  const isDirectory = output.type === "directory" || outputKind === "directory";
  const dirSummary = isDirectory ? summarizeDirectoryValue(manifest) : null;

  const target: ArtifactPreviewTarget = isDirectory
    ? {
        title: `${nodeId}.${output.name}`,
        url,
        filename: `${output.name}.zip`,
        outputKind: "directory",
        ...(dirSummary ? { sizeBytes: dirSummary.totalBytes } : {}),
      }
    : output.type === "file" || outputKind === "file"
      ? {
          title: `${nodeId}.${output.name}`,
          url,
          mediaType: manifestMedia ?? output.media ?? undefined,
          filename: manifestFilename ?? `${nodeId}-${output.name}`,
        }
      : {
          title: `${nodeId}.${output.name}`,
          url,
          mediaType: manifestMedia ?? "application/json",
          filename: manifestFilename ?? `${nodeId}-${output.name}.json`,
        };
  if (!isDirectory && sizeBytes !== undefined) target.sizeBytes = sizeBytes;
  if (!isDirectory) target.outputKind = outputKind ?? (output.type === "file" ? "file" : "scalar");
  if (!isDirectory && output.value_type) {
    target.valueType = output.value_type;
    target.widget = output.widget ?? null;
    if (manifest && manifest.kind === "scalar" && Object.hasOwn(manifest, "value")) {
      target.scalarValue = manifest.value;
      target.hasScalarValue = true;
    }
  }
  return target;
}

export const INLINE_PREVIEW_MAX_BYTES = 2048;
export const INLINE_PREVIEW_MAX_CHARS = 400;
export const INLINE_PREVIEW_MAX_LINES = 8;

function isPartialContentRange(contentRange: string | null | undefined): boolean {
  if (!contentRange) return true;
  const match = /bytes\s+\d+-(\d+)\/(\d+|\*)/i.exec(contentRange);
  if (!match) return true;
  if (match[2] === "*") return true;
  const end = Number(match[1]);
  const total = Number(match[2]);
  return Number.isFinite(end) && Number.isFinite(total) ? end + 1 < total : true;
}

function capInlinePreviewText(text: string): { text: string; truncated: boolean } {
  let capped = text;
  let truncated = false;
  const lines = capped.split(/\r?\n/);
  if (lines.length > INLINE_PREVIEW_MAX_LINES) {
    capped = lines.slice(0, INLINE_PREVIEW_MAX_LINES).join("\n");
    truncated = true;
  }
  if (capped.length > INLINE_PREVIEW_MAX_CHARS) {
    capped = capped.slice(0, INLINE_PREVIEW_MAX_CHARS);
    truncated = true;
  }
  return { text: capped, truncated };
}

interface LoadedInlinePreview {
  text: string;
  isScalarPrimitive: boolean;
  byteTruncated: boolean;
}

function InlineOutputPreview({
  target,
  onPreviewArtifact,
}: {
  target: ArtifactPreviewTarget;
  onPreviewArtifact?: (target: ArtifactPreviewTarget) => void;
}) {
  const [loaded, setLoaded] = useState<LoadedInlinePreview | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);

  const kind = detectPreviewKind(target.mediaType, target.filename);
  const isDirectUrl = kind === "pdf" || kind === "image" || kind === "audio";

  useEffect(() => {
    if (isDirectUrl) {
      setLoaded(null);
      setLoading(false);
      return;
    }
    if (typeof fetch !== "function") {
      setLoaded(null);
      setLoading(false);
      return;
    }

    const controller = new AbortController();
    let active = true;
    setLoading(true);
    setError(null);

    fetch(target.url, {
      headers: { Range: `bytes=0-${INLINE_PREVIEW_MAX_BYTES - 1}` },
      signal: controller.signal,
    })
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const rawLength = res.headers?.get?.("Content-Length");
        const parsedLength =
          rawLength !== null && rawLength !== undefined && rawLength !== ""
            ? Number(rawLength)
            : NaN;
        if (
          res.status !== 206 &&
          Number.isFinite(parsedLength) &&
          parsedLength > MAX_TEXT_PREVIEW_BYTES
        ) {
          controller.abort();
          if (active) {
            setError("File exceeds 2 MiB preview limit.");
            setLoading(false);
          }
          return null;
        }
        const contentType = res.headers?.get?.("Content-Type");
        if (detectPreviewKind(contentType || target.mediaType, target.filename) === "binary") {
          controller.abort();
          if (active) {
            setError("Binary file cannot be previewed.");
            setLoading(false);
          }
          return null;
        }
        const partial =
          res.status === 206 &&
          isPartialContentRange(res.headers?.get?.("Content-Range"));
        return res.text().then((text) => ({ text, partial }));
      })
      .then((payload) => {
        if (payload === null) return;
        if (active) {
          const { text, partial } = payload;
          if (!partial && kind === "json") {
            const unwrapped = target.outputKind === "scalar"
              ? unwrapScalarOutput(text)
              : { text, isScalarPrimitive: false };
            if (unwrapped.isScalarPrimitive) {
              setLoaded({
                text: unwrapped.text.slice(0, INLINE_PREVIEW_MAX_BYTES),
                isScalarPrimitive: true,
                byteTruncated:
                  text.length > INLINE_PREVIEW_MAX_BYTES ||
                  unwrapped.text.length > INLINE_PREVIEW_MAX_BYTES,
              });
            } else {
              let formatted = unwrapped.text;
              if (formatted === text) {
                try {
                  formatted = JSON.stringify(JSON.parse(text), null, 2);
                } catch {
                  // Leave unformatted if invalid JSON
                }
              }
              setLoaded({
                text: formatted.slice(0, INLINE_PREVIEW_MAX_BYTES),
                isScalarPrimitive: false,
                byteTruncated:
                  text.length > INLINE_PREVIEW_MAX_BYTES ||
                  formatted.length > INLINE_PREVIEW_MAX_BYTES,
              });
            }
          } else {
            const unwrapped =
              target.outputKind === "scalar" && !partial
                ? unwrapScalarOutput(text)
                : { text, isScalarPrimitive: false };
            setLoaded({
              text: unwrapped.text.slice(0, INLINE_PREVIEW_MAX_BYTES),
              isScalarPrimitive: unwrapped.isScalarPrimitive && !partial,
              byteTruncated: partial || text.length > INLINE_PREVIEW_MAX_BYTES,
            });
          }
          setLoading(false);
        }
      })
      .catch((err: unknown) => {
        if (!active || controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : String(err));
        setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [target.url, target.mediaType, target.filename, target.outputKind, isDirectUrl, kind]);

  if (loading) {
    return (
      <div
        className="mt-1 rounded p-1.5 text-[11px] font-mono"
        style={{
          backgroundColor: "var(--bg-canvas)",
          color: "var(--text-tertiary)",
        }}
      >
        Loading preview...
      </div>
    );
  }

  if (error) {
    return null;
  }

  if (!isDirectUrl && loaded === null) {
    return null;
  }

  const effectiveKind =
    kind === "json" && loaded?.isScalarPrimitive ? "text" : kind;
  const rawDisplay = loaded?.text ?? "";
  const capped = isDirectUrl
    ? { text: "", truncated: false }
    : capInlinePreviewText(rawDisplay);
  const displayContent = capped.text;
  const isTruncated =
    !isDirectUrl &&
    Boolean(
      loaded?.byteTruncated ||
        (target.sizeBytes ?? 0) > INLINE_PREVIEW_MAX_BYTES ||
        capped.truncated,
    );

  if (
    !isDirectUrl &&
    !isTruncated &&
    loaded?.isScalarPrimitive &&
    !displayContent.includes("\n") &&
    displayContent.length <= 100
  ) {
    return (
      <div
        data-testid={`inline-output-preview-${target.title}`}
        className="mt-1 truncate rounded px-2 py-1 font-mono text-xs"
        style={{
          backgroundColor: "var(--bg-panel-secondary)",
          border: "1px solid var(--border-subtle)",
          color: "var(--text-primary)",
        }}
        title={displayContent}
      >
        {displayContent === "" ? (
          <span style={{ color: "var(--text-tertiary)" }}>Empty text</span>
        ) : (
          displayContent
        )}
      </div>
    );
  }

  return (
    <div
      data-testid={`inline-output-preview-${target.title}`}
      className="mt-1 overflow-hidden rounded text-xs"
      style={{
        backgroundColor: "var(--bg-panel-secondary)",
        border: "1px solid var(--border-subtle)",
      }}
    >
      <div className={isDirectUrl ? "p-2" : "max-h-28 overflow-hidden p-2"}>
        {effectiveKind === "image" && (
          <ImagePreviewer url={target.url} alt={target.title} />
        )}
        {effectiveKind === "audio" && (
          <audio controls src={target.url} className="my-1 w-full" />
        )}
        {effectiveKind === "csv" && loaded !== null && (
          <CsvPreviewer
            content={displayContent}
            delimiter=","
            maxRows={INLINE_PREVIEW_MAX_LINES}
          />
        )}
        {effectiveKind === "tsv" && loaded !== null && (
          <CsvPreviewer
            content={displayContent}
            delimiter="\t"
            maxRows={INLINE_PREVIEW_MAX_LINES}
          />
        )}
        {effectiveKind === "json" && loaded !== null && (
          <JsonPreviewer content={displayContent} />
        )}
        {effectiveKind === "markdown" && loaded !== null && (
          <MarkdownPreviewer content={displayContent} />
        )}
        {effectiveKind === "text" && loaded !== null && (
          <TextPreviewer content={displayContent} />
        )}
        {effectiveKind === "pdf" && (
          <p className="font-mono text-[11px] text-[var(--text-secondary)]">
            {target.filename ?? "PDF document"}
          </p>
        )}
      </div>
      {isTruncated && onPreviewArtifact && (
        <div
          className="flex items-center justify-between border-t px-2 py-1 text-[11px]"
          style={{
            borderColor: "var(--border-subtle)",
            backgroundColor: "var(--bg-canvas)",
          }}
        >
          <span style={{ color: "var(--text-tertiary)" }}>Truncated</span>
          <button
            type="button"
            data-testid={`inline-preview-expand-${target.title}`}
            onClick={(event) => {
              event.currentTarget.focus();
              onPreviewArtifact(target);
            }}
            className="inline-flex items-center gap-1 font-semibold hover:underline"
            style={{ color: "var(--color-primary)" }}
          >
            <FeatherIcon name="maximize-2" size={10} />
            <span>Preview full output</span>
          </button>
        </div>
      )}
    </div>
  );
}

export function NodeInspector({
  inline = false,
  operationTab, onChangeTab, onClose,
  nodeId,
  selectedStageId,
  onSelectStage,
  workflow,
  opsMap,
  runState,
  nodeDiff,
  readOnly = false,
  onToggleStagePort,
  onUpdateStageFieldLabel,
  onUpdateNodeSpec,
  onBindReference,
  onUnbindInput,
  onPreviewArtifact,
  onCheckpointAnswered,
  onAddStage,
  onUpdateStage,
  onDeleteStage,
  onReorderStages,
}: NodeInspectorProps) {
  const [stageError, setStageError] = useState<string | null>(null);
  const [isAddingStage, setIsAddingStage] = useState<boolean>(false);
  const [newStageTitle, setNewStageTitle] = useState<string>("");
  const [newStageRequireApproval, setNewStageRequireApproval] = useState<boolean>(false);
  const [isCreatingStageForNode, setIsCreatingStageForNode] = useState<boolean>(false);
  const [newNodeStageTitle, setNewNodeStageTitle] = useState<string>("");
  const [isAddingExtraInput, setIsAddingExtraInput] = useState<boolean>(false);
  const [newExtraPortName, setNewExtraPortName] = useState<string>("");
  const [extraPortError, setExtraPortError] = useState<string | null>(null);

  const stageIds = getOrderedStageIds(workflow);
  const validatorStageId = nodeId ? extractValidatorStageId(nodeId) : null;
  const stageValidatorSpec = validatorStageId
    ? (workflow.stages?.[validatorStageId]?.validator ??
      runState?.workflow_snapshot?.stages?.[validatorStageId]?.validator)
    : undefined;
  const synthesizedValidatorNodeSpec: NodeSpec | undefined =
    validatorStageId && stageValidatorSpec
      ? {
          op: stageValidatorSpec.op,
          title: `Stage Validator (${validatorStageId})`,
          stage: validatorStageId,
          allow_graph_edits: stageValidatorSpec.allow_graph_edits ?? "confirm",
          inputs: stageValidatorSpec.inputs ?? {},
        }
      : validatorStageId && nodeId && runState?.nodes?.[nodeId]
        ? {
            op: "standard_io/agent:StageSupervisor",
            title: `Stage Validator (${validatorStageId})`,
            stage: validatorStageId,
            inputs: {},
          }
        : undefined;

  const spec =
    synthesizedValidatorNodeSpec ??
    (nodeId ? workflow.nodes?.[nodeId] : undefined) ??
    (nodeId && runState?.workflow_snapshot?.nodes
      ? runState.workflow_snapshot.nodes[nodeId]
      : undefined) ??
    (nodeId && runState?.nodes?.[nodeId]
      ? {
          op: nodeDiff?.runOp || "unknown",
          stage: DEFAULT_STAGE_ID,
          inputs: {},
        }
      : undefined);

  if (selectedStageId && (!nodeId || !spec)) {
    return (
      <StageInspectorPanel
        inline={inline}
        selectedStageId={selectedStageId}
        workflow={workflow}
        opsMap={opsMap}
        readOnly={readOnly}
        onSelectStage={onSelectStage}
        onToggleStagePort={onToggleStagePort}
        onUpdateStageFieldLabel={onUpdateStageFieldLabel}
        onUpdateStage={onUpdateStage}
        onDeleteStage={onDeleteStage}
        onReorderStages={onReorderStages}
      />
    );
  }

  if (!nodeId || !spec) {
    const totalNodes = Object.keys(workflow.nodes ?? {}).length;
    return (
      <PropertiesBarAside
        inline={inline}
        data-testid="node-inspector"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="PropertiesHeader">
          <span className="truncate">
            Properties of {workflow.name || "Workflow"}
          </span>
        </div>

        <div className="PropertiesBoxRoot">
          <div className="PropertiesBox">
            <div className="PropertiesBoxHeader">Workflow</div>
            <div className="PropertiesBoxContent">
              <div className="ParameterItem">
                <div className="ParameterNameCell">Name</div>
                <div className="ParameterValueCell font-semibold truncate">
                  {workflow.name}
                </div>
              </div>
              {workflow.description && (
                <div className="mt-2 pt-2 border-t border-[var(--border-subtle)] text-xs">
                  <MarkdownPreviewer content={workflow.description} />
                </div>
              )}
              <div className="ParameterItem">
                <div className="ParameterNameCell">Nodes</div>
                <div className="ParameterValueCell font-mono">{totalNodes}</div>
              </div>
              {workflow.concurrency && (
                <div className="ParameterItem">
                  <div className="ParameterNameCell">Concurrency</div>
                  <div className="ParameterValueCell font-mono">
                    {workflow.concurrency}
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Interactive Stages Management in Workflow Properties */}
          <div className="PropertiesBox">
            <div className="PropertiesBoxHeader flex items-center justify-between">
              <span>Stages ({stageIds.length})</span>
              {!readOnly && onAddStage && (
                <button
                  type="button"
                  data-testid="btn-add-stage-workflow"
                  onClick={() => setIsAddingStage(true)}
                  className="control-button !h-5 !min-h-5 !px-1.5 !text-[10px]"
                >
                  <FeatherIcon name="plus" size={11} />
                  <span>Add Stage</span>
                </button>
              )}
            </div>
            <div className="PropertiesBoxContent space-y-1.5">
              {isAddingStage && (
                <div
                  data-testid="inline-add-stage-form"
                  className="p-2 rounded bg-[var(--bg-panel-secondary)] border border-[var(--border-default)] space-y-2 mb-2"
                >
                  <div className="text-xs font-semibold">New Stage</div>
                  <div>
                    <label className="text-[11px] block text-[var(--text-secondary)] mb-0.5">
                      Title
                    </label>
                    <input
                      type="text"
                      data-testid="input-new-stage-title"
                      placeholder="e.g. Data Preparation"
                      value={newStageTitle}
                      onChange={(e) => setNewStageTitle(e.target.value)}
                      className="w-full px-1.5 py-1 text-xs"
                      autoFocus
                    />
                  </div>
                  <label className="flex items-center gap-1.5 text-xs cursor-pointer">
                    <input
                      type="checkbox"
                      data-testid="checkbox-new-stage-gate"
                      checked={newStageRequireApproval}
                      onChange={(e) =>
                        setNewStageRequireApproval(e.target.checked)
                      }
                      className="rounded"
                    />
                    <span>Approval Gate</span>
                  </label>
                  <div className="flex items-center justify-end gap-1.5 pt-1">
                    <button
                      type="button"
                      onClick={() => {
                        setIsAddingStage(false);
                        setNewStageTitle("");
                        setNewStageRequireApproval(false);
                      }}
                      className="control-button !h-6 !min-h-6 !px-2 !text-[11px]"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      data-testid="btn-submit-add-stage"
                      disabled={!newStageTitle.trim()}
                      onClick={() => {
                        const title = newStageTitle.trim();
                        const slug = toSnakeCaseId(title);
                        onAddStage?.(slug, title, {
                          requireApproval: newStageRequireApproval,
                        });
                        setIsAddingStage(false);
                        setNewStageTitle("");
                        setNewStageRequireApproval(false);
                      }}
                      className="control-button primary !h-6 !min-h-6 !px-2 !text-[11px]"
                    >
                      Add Stage
                    </button>
                  </div>
                </div>
              )}

              <div className="space-y-1">
                {stageIds.map((sid, idx) => {
                  const sDef = workflow.stages?.[sid];
                  const sTitle =
                    sDef?.title ||
                    (sid === DEFAULT_STAGE_ID ? DEFAULT_STAGE_TITLE : sid);
                  const isDef = sid === DEFAULT_STAGE_ID;
                  const nodeCount = Object.values(workflow.nodes ?? {}).filter(
                    (n) => (n.stage || DEFAULT_STAGE_ID) === sid,
                  ).length;

                  return (
                    <div
                      key={sid}
                      data-testid={`workflow-stage-row-${sid}`}
                      className="flex items-center justify-between p-1.5 rounded bg-[var(--bg-panel-secondary)] border border-[var(--border-subtle)] hover:border-[var(--border-strong)] text-xs transition-colors"
                    >
                      <div
                        role="button"
                        tabIndex={0}
                        onClick={() => onSelectStage?.(sid)}
                        className="flex items-center gap-1.5 min-w-0 cursor-pointer flex-1"
                        title="Click to inspect and edit stage"
                      >
                        <span className="font-mono text-[10px] text-[var(--text-tertiary)] w-4">
                          #{idx + 1}
                        </span>
                        <FeatherIcon
                          name="layers"
                          size={11}
                          style={{ color: "var(--text-secondary)" }}
                        />
                        <span className="truncate font-semibold">{sTitle}</span>
                        {isDef && (
                          <span className="status-badge CREATED !text-[9px]">
                            Default
                          </span>
                        )}
                        {sDef?.require_approval && (
                          <span className="status-badge WAITING !text-[9px]">
                            Gate
                          </span>
                        )}
                        {sDef?.validator && (
                          <span
                            className="status-badge !text-[9px]"
                            style={{
                              borderColor: "var(--border-validator)",
                              color: "var(--text-validator)",
                            }}
                          >
                            Validator
                          </span>
                        )}
                        <span className="font-mono text-[10px] text-[var(--text-tertiary)] ml-auto pr-1">
                          {nodeCount} {nodeCount === 1 ? "op" : "ops"}
                        </span>
                      </div>

                      {!readOnly && (
                        <div className="flex items-center gap-0.5 shrink-0">
                          {onReorderStages && (
                            <>
                              <button
                                type="button"
                                data-testid={`btn-workflow-stage-move-up-${sid}`}
                                disabled={idx === 0}
                                title="Move stage earlier"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  const next = [...stageIds];
                                  const temp = next[idx];
                                  next[idx] = next[idx - 1];
                                  next[idx - 1] = temp;
                                  const res = onReorderStages(next);
                                  if (!res.success && res.reason) {
                                    setStageError(res.reason);
                                  } else {
                                    setStageError(null);
                                  }
                                }}
                                className="p-1 rounded hover:bg-[var(--bg-button-hover)] text-[var(--text-secondary)] disabled:opacity-20 disabled:hover:bg-transparent"
                              >
                                <FeatherIcon name="chevron-up" size={11} />
                              </button>
                              <button
                                type="button"
                                data-testid={`btn-workflow-stage-move-down-${sid}`}
                                disabled={idx === stageIds.length - 1}
                                title="Move stage later"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  const next = [...stageIds];
                                  const temp = next[idx];
                                  next[idx] = next[idx + 1];
                                  next[idx + 1] = temp;
                                  const res = onReorderStages(next);
                                  if (!res.success && res.reason) {
                                    setStageError(res.reason);
                                  } else {
                                    setStageError(null);
                                  }
                                }}
                                className="p-1 rounded hover:bg-[var(--bg-button-hover)] text-[var(--text-secondary)] disabled:opacity-20 disabled:hover:bg-transparent"
                              >
                                <FeatherIcon name="chevron-down" size={11} />
                              </button>
                            </>
                          )}
                          <button
                            type="button"
                            title="Edit stage"
                            onClick={() => onSelectStage?.(sid)}
                            className="p-1 rounded hover:bg-[var(--bg-button-hover)] text-[var(--text-secondary)]"
                          >
                            <FeatherIcon name="edit-2" size={11} />
                          </button>
                          {stageIds.length > 1 && onDeleteStage && (
                            <button
                              type="button"
                              title="Delete stage"
                              onClick={() => onDeleteStage(sid)}
                              className="p-1 rounded hover:bg-[var(--bg-button-hover)] text-[var(--text-secondary)] hover:text-[var(--color-error)]"
                            >
                              <FeatherIcon name="trash-2" size={11} />
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>

              {stageError && (
                <p
                  role="alert"
                  data-testid="workflow-stage-reorder-error"
                  className="mt-1.5 text-[11px]"
                  style={{ color: "var(--color-error)" }}
                >
                  {stageError}
                </p>
              )}
            </div>
          </div>

          {runState && (
            <div className="PropertiesBox">
              <div className="PropertiesBoxHeader">Active / Latest Run</div>
              <div className="PropertiesBoxContent">
                <div className="ParameterItem">
                  <div className="ParameterNameCell">Run ID</div>
                  <div className="ParameterValueCell font-mono text-xs truncate">
                    {runState.id}
                  </div>
                </div>
                <div className="ParameterItem">
                  <div className="ParameterNameCell">Status</div>
                  <div className="ParameterValueCell">
                    <span className={`status-badge ${runState.status}`}>
                      {runState.status}
                    </span>
                  </div>
                </div>
              </div>
            </div>
          )}

          <p
            className="px-1 pt-2 text-xs"
            style={{ color: "var(--text-tertiary)" }}
          >
            Select a node on the canvas to edit inputs, bind or unbind port
            references, and preview outputs.
          </p>
        </div>
      </PropertiesBarAside>
    );
  }

  const isValidatorNode = Boolean(nodeId && isStageValidatorNodeId(nodeId));
  const isSnapshotOnly = Boolean(
    nodeId && (!workflow.nodes?.[nodeId] || isValidatorNode),
  );
  const effectiveReadOnly = readOnly || isSnapshotOnly;

  const opEntry = opsMap[spec.op];
  const ports = resolveNodePorts(nodeId, spec, workflow, opEntry);
  const records = effectiveReadOnly && runState ? runState.recorded_ports?.filter(p => p.node_id === nodeId) ?? [] : undefined;
  if (records) includeRecordedPorts(ports, records);
  const currentStage = spec.stage || DEFAULT_STAGE_ID;
  const stage = workflow.stages?.[currentStage];
  const inputRows = ports.inputs.map(port => {
    const rawVal = spec.inputs?.[port.name];
    const ref = extractNodeRef(rawVal);
    const starred = stage?.inputs?.find(field => field.ref === `$${nodeId}.${port.name}`);
    const isDynamicExtra = Boolean(opEntry?.allow_extra_inputs && !opEntry.inputs.some(p => p.name === port.name));
    const primary = effectiveReadOnly || Boolean(starred) || rawVal !== undefined ||
      isDynamicExtra || (port.required && port.default == null);
    return { port, rawVal, ref, starred, isDynamicExtra, primary };
  });
  const primaryRows = inputRows.filter(row => row.primary);
  const defaultRows = inputRows.filter(row => !row.primary);
  const nodeRunState = runState?.nodes?.[nodeId];
  const displayTitle = spec.title || opEntry?.title || nodeId;

  const handleLiteralChange = (portName: string, nextVal: unknown) => {
    if (!onUpdateNodeSpec || effectiveReadOnly) return;
    onUpdateNodeSpec(nodeId, (prev) => {
      const nextInputs = { ...(prev.inputs ?? {}) };
      if (nextVal === undefined) {
        delete nextInputs[portName];
      } else {
        nextInputs[portName] = nextVal;
      }
      return { ...prev, inputs: nextInputs };
    });
  };

  const handleStageSelect = (nextStage: string) => {
    if (effectiveReadOnly) return;
    const check = validateStageChange(workflow, nodeId, nextStage);
    if (!check.valid) {
      setStageError(check.reason);
      return;
    }
    setStageError(null);
    onUpdateNodeSpec?.(nodeId, (prev) => ({
      ...prev,
      stage: nextStage,
    }));
  };

  const openCheckpoints =
    runState && !inline && !operationTab
      ? getOpenNodeCheckpoints(runState, nodeId)
      : [];
  const Definition = operationTab ? "details" : "div";
  return (
    <PropertiesBarAside
      inline={inline}
      data-testid="node-inspector"
      aria-label={`Properties of ${displayTitle} (${nodeId})`}
      onClick={(e) => e.stopPropagation()}
    >
      <div className="PropertiesHeader">
        <span className="truncate" title={`Properties of ${displayTitle}`}>
          Properties of {displayTitle}
          {operationTab && displayTitle !== nodeId && <small className="block truncate font-mono font-normal">{nodeId}</small>}
        </span>
        {nodeRunState && (
          <div className="flex items-center gap-1.5 shrink-0">
            {nodeRunState.cache_hit && (
              <span
                className="status-badge READY !text-[10px] cursor-help"
                title={getCacheHint(nodeRunState)}
              >
                <FeatherIcon name="zap" size={10} className="inline mr-1" />
                cached
              </span>
            )}
            {nodeRunState.warnings && nodeRunState.warnings.length > 0 && (
              <span
                data-testid="inspector-warnings-badge"
                className="status-badge !text-[10px] inline-flex items-center gap-1 cursor-help"
                style={{
                  borderColor: "var(--color-warning)",
                  color: "var(--color-warning)",
                }}
                title={nodeRunState.warnings.join("\n")}
              >
                <FeatherIcon name="alert-triangle" size={10} />
                <span>{nodeRunState.warnings.length}</span>
              </span>
            )}
            <span
              className={`status-badge ${nodeRunState.status} !text-[10px] cursor-help`}
              title={getStatusHint(nodeRunState.status, false, nodeRunState.error)}
            >
              {nodeRunState.status}
            </span>
          </div>
        )}
        {onClose && <button type="button" aria-label="Close operation inspector" className="control-button" onClick={onClose}><FeatherIcon name="x" size={14} /></button>}
      </div>

      {runState && nodeRunState && <>
        <div className="flex flex-wrap gap-1 empty:hidden"><ResetDraftBadges nodeId={nodeId} /></div>
        <ResetReceipts run={runState} nodeId={nodeId} />
      </>}
      {operationTab && (
        <div role="group" aria-label="Operation properties" className="flex gap-1 py-2">
          {(["Inputs", "Outputs"] as const).map(tab => (
            <button type="button" key={tab} aria-pressed={operationTab === tab} onClick={() => onChangeTab?.(tab)}
              className={`control-button ${operationTab === tab ? "primary" : ""}`}>{tab}</button>
          ))}
        </div>
      )}
      <div className="PropertiesBoxRoot">
        {runState && (!operationTab || operationTab === "Inputs") &&
          <ResetParameters key={nodeId} run={runState} nodeId={nodeId} />}
        {openCheckpoints.length > 0 && runState && (
          <section
            aria-label="Needs your attention"
            data-testid="inspector-node-checkpoints"
            className="PropertiesBox space-y-2"
          >
            <div className="PropertiesBoxHeader">Needs your attention</div>
            <div className="space-y-2">
              {openCheckpoints.map((cp) => (
                <CheckpointCard
                  key={checkpointOccurrence(cp)}
                  runId={runState.id}
                  checkpoint={cp}
                  onAnswered={onCheckpointAnswered}
                />
              ))}
            </div>
          </section>
        )}
        {(!operationTab || operationTab === "Inputs") && <Definition>
        {operationTab && <summary className="cursor-pointer text-xs font-semibold">Operation definition</summary>}
        {/* Agent Provenance Box (Dynamically Injected or Superseded Node) */}
        {(spec.meta?.injected_by || spec.meta?.superseded_by) && (
          <div
            data-testid="inspector-injected-meta"
            className="PropertiesBox"
            style={{ borderLeft: "3px solid var(--text-validator)" }}
          >
            <div
              className="PropertiesBoxHeader flex items-center gap-1.5"
              style={{ color: "var(--text-validator)" }}
            >
              <FeatherIcon name="cpu" size={12} />
              <span>
                {spec.meta?.injected_by ? "Added by Agent" : "Agent Repair"}
              </span>
            </div>
            <div className="PropertiesBoxContent space-y-1 text-xs">
              {spec.meta?.injected_by && (
                <div className="ParameterItem">
                  <div className="ParameterNameCell">Injected by</div>
                  <div className="ParameterValueCell font-mono text-[11px] truncate">
                    {spec.meta.injected_by}
                  </div>
                </div>
              )}
              {spec.meta?.reason && (
                <div
                  className="rounded p-1.5 [overflow-wrap:anywhere]"
                  style={{
                    backgroundColor: "var(--bg-validator-subtle)",
                    border: "1px solid var(--border-validator)",
                    color: "var(--text-primary)",
                  }}
                >
                  <MarkdownPreviewer
                    content={spec.meta.reason}
                    allowLinks={false}
                  />
                </div>
              )}
              {spec.meta?.superseded_by && (
                <div className="ParameterItem">
                  <div className="ParameterNameCell">Superseded by</div>
                  <div className="ParameterValueCell font-mono text-[11px] truncate">
                    {spec.meta.superseded_by}
                  </div>
                </div>
              )}
            </div>
          </div>
        )}

        {/* Per-Node Warnings */}
        {nodeRunState?.warnings && nodeRunState.warnings.length > 0 && (
          <div
            data-testid="inspector-node-warnings"
            className="PropertiesBox"
            style={{ borderLeft: "3px solid var(--color-warning)" }}
          >
            <div
              className="PropertiesBoxHeader flex items-center gap-1.5"
              style={{ color: "var(--color-warning)" }}
            >
              <FeatherIcon name="alert-triangle" size={12} />
              <span>Warnings ({nodeRunState.warnings.length})</span>
            </div>
            <div className="PropertiesBoxContent space-y-1.5">
              {nodeRunState.warnings.map((msg, idx) => (
                <div
                  key={idx}
                  className="rounded p-1.5 text-xs font-mono whitespace-pre-wrap [overflow-wrap:anywhere]"
                  style={{
                    backgroundColor: "var(--bg-warning-subtle)",
                    border: "1px solid var(--border-warning)",
                    color: "var(--text-primary)",
                  }}
                >
                  {msg}
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Node Metadata Box */}
        <div className="PropertiesBox">
          <div className="PropertiesBoxHeader">Node</div>
          <div className="PropertiesBoxContent">
            <div className="ParameterItem">
              <div className="ParameterNameCell">ID</div>
              <div className="ParameterValueCell font-mono text-xs truncate">
                {nodeId}
              </div>
            </div>
            <div className="ParameterItem">
              <div className="ParameterNameCell">Op</div>
              <div
                className="ParameterValueCell font-mono text-[11px] truncate"
                title={spec.op}
                style={{ color: "var(--text-secondary)" }}
              >
                {spec.op}
              </div>
            </div>
            {opEntry && opEntry.side_effects && opEntry.side_effects !== "none" && (
              <div className="ParameterItem">
                <div className="ParameterNameCell">Side Effects</div>
                <div
                  data-testid="inspector-side-effects"
                  className="ParameterValueCell flex items-center gap-1.5 text-xs"
                >
                  {opEntry.side_effects === "write" ? (
                    <span
                      className="status-badge !text-[10px] inline-flex items-center gap-1"
                      style={{
                        borderColor: "var(--color-warning)",
                        color: "var(--color-warning)",
                      }}
                      title="Mutates external state; place after a require_approval stage gate"
                    >
                      <FeatherIcon name="upload-cloud" size={10} />
                      <span>write (external)</span>
                    </span>
                  ) : (
                    <span
                      className="font-mono text-[11px]"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      {opEntry.side_effects}
                    </span>
                  )}
                </div>
              </div>
            )}
            <div className="ParameterItem">
              <label
                htmlFor="inspector-node-title"
                className="ParameterNameCell"
              >
                Title
              </label>
              <div className="ParameterValueCell">
                <input
                  id="inspector-node-title"
                  data-testid="inspector-node-title"
                  type="text"
                  disabled={effectiveReadOnly}
                  value={spec.title ?? ""}
                  placeholder={opEntry?.title || nodeId}
                  onChange={(e) =>
                    onUpdateNodeSpec?.(nodeId, (prev) => ({
                      ...prev,
                      title:
                        e.target.value.trim() === "" ? null : e.target.value,
                    }))
                  }
                  className="w-full px-1.5 py-1 text-xs"
                />
              </div>
            </div>
            <div className="ParameterItem">
              <label
                htmlFor="inspector-node-stage"
                className="ParameterNameCell"
              >
                Stage
              </label>
              <div className="ParameterValueCell">
                <select
                  id="inspector-node-stage"
                  data-testid="inspector-node-stage"
                  disabled={effectiveReadOnly}
                  value={currentStage}
                  onChange={(e) => {
                    if (e.target.value === "__NEW_STAGE__") {
                      setIsCreatingStageForNode(true);
                      setNewNodeStageTitle("");
                    } else {
                      handleStageSelect(e.target.value);
                    }
                  }}
                  className="w-full px-1.5 py-1 text-xs"
                >
                  {stageIds.map((sid) => (
                    <option key={sid} value={sid}>
                      {sid === DEFAULT_STAGE_ID
                        ? "Workflow (main - Default)"
                        : workflow.stages?.[sid]?.title
                        ? `${workflow.stages[sid].title} (${sid})`
                        : sid}
                    </option>
                  ))}
                  {!effectiveReadOnly && onAddStage && (
                    <option value="__NEW_STAGE__">+ Create new stage...</option>
                  )}
                </select>
              </div>
            </div>
            {opEntry?.agent_role === "agent" && !isValidatorNode && (
              <div className="ParameterItem">
                <label
                  htmlFor="inspector-node-allow-graph-edits"
                  className="ParameterNameCell"
                >
                  Graph Edits
                </label>
                <div className="ParameterValueCell">
                  <select
                    id="inspector-node-allow-graph-edits"
                    data-testid="inspector-node-allow-graph-edits"
                    disabled={effectiveReadOnly}
                    value={spec.allow_graph_edits ?? ""}
                    onChange={(e) => {
                      const val = e.target.value;
                      onUpdateNodeSpec?.(nodeId, (prev) => {
                        const next: NodeSpec = { ...prev };
                        if (!val) {
                          delete next.allow_graph_edits;
                        } else {
                          next.allow_graph_edits = val as GraphEditPolicy;
                        }
                        return next;
                      });
                    }}
                    className="w-full px-1.5 py-1 text-xs"
                  >
                    <option value="">
                      Default ({opEntry.allow_graph_edits ?? "forbidden"})
                    </option>
                    <option value="forbidden">
                      Forbidden (no graph edits)
                    </option>
                    <option value="confirm">
                      Confirm (pause for user approval)
                    </option>
                    <option value="auto">
                      Auto (apply valid patches immediately)
                    </option>
                  </select>
                </div>
              </div>
            )}
            {isCreatingStageForNode && (
              <div
                data-testid="inline-create-stage-for-node"
                className="mt-2 p-2 rounded bg-[var(--bg-panel-secondary)] border border-[var(--border-default)] space-y-1.5"
              >
                <div className="text-[11px] font-semibold text-[var(--text-secondary)]">
                  Create New Stage
                </div>
                <input
                  type="text"
                  data-testid="input-node-new-stage-title"
                  placeholder="e.g. Evaluation"
                  value={newNodeStageTitle}
                  onChange={(e) => setNewNodeStageTitle(e.target.value)}
                  className="w-full px-1.5 py-1 text-xs"
                  autoFocus
                />
                <div className="flex items-center justify-end gap-1.5 pt-1">
                  <button
                    type="button"
                    onClick={() => {
                      setIsCreatingStageForNode(false);
                      setNewNodeStageTitle("");
                    }}
                    className="control-button !h-5 !min-h-5 !px-2 !text-[10px]"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    data-testid="btn-node-submit-new-stage"
                    disabled={!newNodeStageTitle.trim()}
                    onClick={() => {
                      const title = newNodeStageTitle.trim();
                      const baseSlug = toSnakeCaseId(title);
                      const existingStages = workflow.stages ?? {};
                      let uniqueSlug = baseSlug;
                      let suffix = 2;
                      while (uniqueSlug in existingStages) {
                        uniqueSlug = `${baseSlug}_${suffix}`;
                        suffix += 1;
                      }
                      onAddStage?.(uniqueSlug, title);
                      setStageError(null);
                      onUpdateNodeSpec?.(nodeId, (prev) => ({
                        ...prev,
                        stage: uniqueSlug,
                      }));
                      setIsCreatingStageForNode(false);
                      setNewNodeStageTitle("");
                    }}
                    className="control-button primary !h-5 !min-h-5 !px-2 !text-[10px]"
                  >
                    Create & Move
                  </button>
                </div>
              </div>
            )}
            {stageError && (
              <p
                role="alert"
                data-testid="inspector-stage-error"
                className="mt-1 text-[11px]"
                style={{ color: "var(--color-error)" }}
              >
                {stageError}
              </p>
            )}
          </div>
        </div>

        {/* Diff Box when inspecting a Run that differs from Current Editor Node */}
        {nodeDiff && nodeDiff.status !== "unchanged" && (
          <div data-testid="inspector-node-diff" className="PropertiesBox">
            <div
              className="PropertiesBoxHeader flex items-center gap-1.5"
              style={{
                color:
                  nodeDiff.status === "not_in_run"
                    ? "var(--color-diff-removed)"
                    : nodeDiff.status === "new_in_run"
                      ? "var(--color-diff-added)"
                      : "var(--color-diff-changed)",
              }}
            >
              <FeatherIcon
                name={
                  nodeDiff.status === "not_in_run"
                    ? "slash"
                    : nodeDiff.status === "new_in_run"
                      ? "plus"
                      : "git-commit"
                }
                size={12}
              />
              <span>
                {nodeDiff.status === "not_in_run"
                  ? "Not in Selected Run"
                  : nodeDiff.status === "new_in_run"
                    ? "Removed in Editor"
                    : "Editor Changes vs. Run"}
              </span>
            </div>
            <div className="PropertiesBoxContent space-y-1.5 text-xs">
              {nodeDiff.status === "not_in_run" ? (
                <div style={{ color: "var(--color-diff-removed)" }}>
                  This operation is in the current workflow, but was not executed in this run.
                </div>
              ) : nodeDiff.status === "new_in_run" ? (
                <div style={{ color: "var(--color-diff-added)" }}>
                  This operation was executed in this run, but is not present in the current workflow.
                </div>
              ) : (
                <>
                  {nodeDiff.opChanged && (
                    <div className="font-mono text-[11px]">
                      <div style={{ color: "var(--color-diff-removed)" }}>
                        - Run op: {nodeDiff.runOp}
                      </div>
                      <div style={{ color: "var(--text-code)" }}>
                        + Editor op: {nodeDiff.editorOp}
                      </div>
                    </div>
                  )}
                  {Object.values(nodeDiff.changedInputs).map((entry) => (
                    <div
                      key={entry.portName}
                      className="rounded p-1.5 font-mono text-[11px]"
                      style={{
                        backgroundColor: "var(--bg-canvas)",
                        border: "1px solid var(--border-warning)",
                      }}
                    >
                      <div
                        className="font-semibold mb-0.5"
                        style={{ color: "var(--text-primary)" }}
                      >
                        {entry.portName}
                      </div>
                      <div
                        className="truncate"
                        style={{ color: "var(--color-diff-removed)" }}
                        title={JSON.stringify(entry.runValue ?? null)}
                      >
                        - Run: {JSON.stringify(entry.runValue ?? null)}
                      </div>
                      <div
                        className="truncate"
                        style={{ color: "var(--text-code)" }}
                        title={JSON.stringify(entry.editorValue ?? null)}
                      >
                        + Editor: {JSON.stringify(entry.editorValue ?? null)}
                      </div>
                    </div>
                  ))}
                </>
              )}
            </div>
          </div>
        )}

        {/* Multiline / Markdown Description Box */}
        {opEntry?.description && (
          <div className="PropertiesBox">
            <div className="PropertiesBoxHeader">Description</div>
            <div
              data-testid="inspector-markdown-description"
              className="PropertiesBoxContent text-xs"
            >
              <MarkdownPreviewer content={opEntry.description} />
            </div>
          </div>
        )}

        </Definition>}
        {/* Parameters / Inputs Box */}
        {(!operationTab || operationTab === "Inputs") && <div className="PropertiesBox">
          <div className="PropertiesBoxHeader flex items-center justify-between">
            <span>{operationTab ? "Inputs" : "Parameters"} ({ports.inputs.length})</span>
            {!effectiveReadOnly && opEntry?.allow_extra_inputs && (
              <button
                type="button"
                data-testid="btn-add-extra-input"
                onClick={() => {
                  setIsAddingExtraInput(true);
                  setNewExtraPortName("");
                  setExtraPortError(null);
                }}
                className="control-button !h-5 !min-h-5 !px-1.5 !text-[10px]"
              >
                <FeatherIcon name="plus" size={11} />
                <span>Add input</span>
              </button>
            )}
          </div>
          <div className="PropertiesBoxContent">
            {isAddingExtraInput && (
              <div
                data-testid="inline-add-extra-input-form"
                className="p-2 rounded bg-[var(--bg-panel-secondary)] border border-[var(--border-default)] space-y-2 mb-2"
              >
                <div className="text-xs font-semibold">New Dynamic Input</div>
                <div>
                  <label className="text-[11px] block text-[var(--text-secondary)] mb-0.5">
                    Port Name (snake_case)
                  </label>
                  <input
                    type="text"
                    data-testid="input-new-extra-port-name"
                    placeholder="e.g. track_1, track_2"
                    value={newExtraPortName}
                    onChange={(e) => {
                      setNewExtraPortName(e.target.value);
                      setExtraPortError(null);
                    }}
                    className="w-full px-1.5 py-1 text-xs"
                    autoFocus
                  />
                </div>
                {extraPortError && (
                  <p
                    className="text-[10px]"
                    style={{ color: "var(--color-error)" }}
                  >
                    {extraPortError}
                  </p>
                )}
                <div className="flex items-center justify-end gap-1.5 pt-1">
                  <button
                    type="button"
                    onClick={() => {
                      setIsAddingExtraInput(false);
                      setNewExtraPortName("");
                      setExtraPortError(null);
                    }}
                    className="control-button !h-6 !min-h-6 !px-2 !text-[11px]"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    data-testid="btn-submit-add-extra-input"
                    disabled={!newExtraPortName.trim()}
                    onClick={() => {
                      const name = newExtraPortName.trim();
                      if (!/^[a-z][a-z0-9_]*$/.test(name)) {
                        setExtraPortError(
                          "Port name must be snake_case (e.g. track_1)",
                        );
                        return;
                      }
                      if (spec.inputs && name in spec.inputs) {
                        setExtraPortError(
                          `Port '${name}' already exists on node`,
                        );
                        return;
                      }
                      if (opEntry?.inputs.some((p) => p.name === name)) {
                        setExtraPortError(
                          `Port '${name}' is already a declared input port`,
                        );
                        return;
                      }
                      handleLiteralChange(name, "");
                      setIsAddingExtraInput(false);
                      setNewExtraPortName("");
                      setExtraPortError(null);
                    }}
                    className="control-button primary !h-6 !min-h-6 !px-2 !text-[11px]"
                  >
                    Add
                  </button>
                </div>
              </div>
            )}
            {ports.inputs.length === 0 ? (
              <p
                className="text-xs py-1"
                style={{ color: "var(--text-tertiary)" }}
              >
                No input parameters.
              </p>
            ) : (
              <div className="divide-y divide-[var(--border-subtle)]">
                {[...primaryRows, ...defaultRows].map(({ port, rawVal, ref, starred, isDynamicExtra, primary }, index) => {
                  const record = records?.find(p => p.direction === "input" && p.port === port.name);
                  const agentConfig = Boolean(opEntry?.agent_role || isValidatorNode) && ["provider", "model"].includes(port.name);
                  const source = runState && record ? recordedInputSource(runState, record, rawVal, agentConfig) : undefined;
                  const compatibleOutputs = effectiveReadOnly
                    ? []
                    : getCompatibleUpstreamOutputs(
                        workflow,
                        nodeId,
                        port,
                        opsMap,
                      );

                  return (
                    <div key={port.name} data-testid={`inspector-port-${port.name}`} className="py-1.5">
                      {index === primaryRows.length && (
                        <div className="mb-1 text-xs text-[var(--text-tertiary)]">
                          Optional defaults ({defaultRows.length})
                        </div>
                      )}
                      <div className="ParameterItem">
                        <div
                          className="ParameterNameCell"
                          title={`${port.name} (${port.type}${
                            port.media ? `: ${port.media}` : ""
                          })${port.description ? `\n\n${port.description}` : ""}`}
                        >
                          <FeatherIcon
                            name={getPortIconName(port.type, port.media)}
                            size={12}
                            style={{ color: getPortIconColor(port.type, port.media) }}
                          />
                          {!effectiveReadOnly && onToggleStagePort && (
                            <StagePinButton port={port.name} direction="input" pinned={Boolean(starred)}
                              disabledReason={ref ? "Unbind this input before exposing it"
                                : isDynamicExtra || !opEntry?.valid ? "Only declared operation ports can be exposed"
                                : undefined}
                              onClick={() => onToggleStagePort(nodeId, port.name, "input")} />
                          )}
                          <span className={`truncate font-semibold ${primary ? "text-[var(--text-primary)]" : "text-[var(--text-tertiary)]"}`}>
                            {port.name}
                          </span>
                          {port.required && (
                            <span style={{ color: "var(--color-error)" }}>
                              *
                            </span>
                          )}
                          {isDynamicExtra && (
                            <span
                              className="text-[9px] px-1 py-0.2 rounded font-mono"
                              style={{
                                backgroundColor: "var(--bg-info-subtle)",
                                color: "var(--color-info)",
                              }}
                            >
                              extra
                            </span>
                          )}
                          {port.description && (
                            <span
                              data-testid={`inspector-port-help-${port.name}`}
                              title={port.description}
                              className="inline-flex items-center text-[var(--text-tertiary)] hover:text-[var(--text-secondary)] cursor-help ml-1"
                            >
                              <FeatherIcon name="help-circle" size={11} />
                            </span>
                          )}
                        </div>

                        <div className="ParameterValueCell">
                          {records ? (
                            port.value_type && extractRecordedScalarValue(record).present ? (
                              <div className="space-y-1 w-full">
                                <TypedValueHost
                                  label={`${nodeId}.${port.name}`}
                                  bindingId={`inspector-run-in:${runState?.id ?? "run"}:${nodeId}.${port.name}`}
                                  valueType={port.value_type}
                                  widget={port.widget}
                                  resolvedValue={{
                                    value: extractRecordedScalarValue(record).value,
                                    hasValue: true,
                                    defaultValue: null,
                                    hasDefault: false,
                                  }}
                                  hostEditable={false}
                                  testId={`inspector-input-${port.name}`}
                                />
                                {source && (
                                  <small className="block font-mono text-xs">
                                    Source · {source}
                                  </small>
                                )}
                              </div>
                            ) : (
                              <span className="break-all font-mono text-xs whitespace-pre-wrap">
                                {describeRecordedPort(record)}
                                {source && <small className="block">Source · {source}</small>}
                              </span>
                            )
                          ) : ref ? (
                            <div className="flex items-center justify-between gap-1">
                              <span
                                data-testid={`inspector-ref-${port.name}`}
                                className="reference truncate font-mono text-xs italic font-semibold"
                                style={{ color: "var(--color-info)" }}
                              >
                                ${ref.from_node}.{ref.output}
                              </span>
                              {!effectiveReadOnly && (
                                <div className="flex items-center gap-1">
                                  <button
                                    type="button"
                                    data-testid={`inspector-unbind-${port.name}`}
                                    title="Unbind reference"
                                    onClick={() =>
                                      onUnbindInput?.(nodeId, port.name)
                                    }
                                    className="control-button !h-6 !min-h-6 !px-1.5 !text-[10px]"
                                  >
                                    <FeatherIcon name="x" size={11} />
                                    <span>Unbind</span>
                                  </button>
                                  {isDynamicExtra && (
                                    <button
                                      type="button"
                                      data-testid={`inspector-remove-extra-${port.name}`}
                                      title="Remove dynamic input"
                                      onClick={() => {
                                        onUnbindInput?.(nodeId, port.name);
                                        handleLiteralChange(port.name, undefined);
                                      }}
                                      className="control-button !h-6 !min-h-6 !px-1.5 !text-[10px] text-[var(--color-error)]"
                                    >
                                      <FeatherIcon name="trash-2" size={11} />
                                      <span>Remove</span>
                                    </button>
                                  )}
                                </div>
                              )}
                            </div>
                          ) : (
                            <LiteralWidget
                              key={`${nodeId}-${port.name}`}
                              port={port}
                              value={rawVal}
                              hasValue={Boolean(
                                spec.inputs &&
                                  Object.hasOwn(spec.inputs, port.name) &&
                                  spec.inputs[port.name] !== undefined,
                              )}
                              bindingId={`inspector:${nodeId}.${port.name}`}
                              readOnly={effectiveReadOnly}
                              onChange={(nextVal) =>
                                handleLiteralChange(port.name, nextVal)
                              }
                            />
                          )}
                        </div>
                      </div>

                      {starred && !effectiveReadOnly && !ref && (
                        <div className="mt-1 flex flex-wrap items-center gap-1">
                          <small className="rounded bg-[var(--bg-panel-secondary)] px-1 text-[var(--text-secondary)]">Stage input</small>
                          <StageFieldLabel key={starred.ref} field={starred} stageId={currentStage} direction="input"
                            onUpdateStageFieldLabel={onUpdateStageFieldLabel} />
                        </div>
                      )}

                      {!ref && (
                        <div className="flex items-center justify-end gap-1.5 mt-1">
                          {!records && !starred && rawVal === undefined &&
                            port.required &&
                            port.default === null && (
                              <span
                                className="text-[10px] mr-auto"
                                style={{ color: "var(--color-warning)" }}
                              >
                                Unbound run input
                              </span>
                            )}

                          {!effectiveReadOnly && compatibleOutputs.length > 0 && (
                            <select
                              aria-label={`Bind ${port.name} to upstream output`}
                              data-testid={`inspector-bind-${port.name}`}
                              value=""
                              onChange={(e) => {
                                const encoded = e.target.value;
                                if (!encoded) return;
                                const sepIdx = encoded.indexOf(".");
                                if (sepIdx === -1) return;
                                const srcNode = encoded.slice(0, sepIdx);
                                const srcOut = encoded.slice(sepIdx + 1);
                                onBindReference?.(
                                  nodeId,
                                  port.name,
                                  srcNode,
                                  srcOut,
                                );
                              }}
                              className="px-1.5 py-0.5 text-[11px]"
                            >
                              <option value="">Bind reference...</option>
                              {compatibleOutputs.map(
                                ({ nodeId: srcId, output }) => (
                                  <option
                                    key={`${srcId}.${output.name}`}
                                    value={`${srcId}.${output.name}`}
                                  >
                                    ${srcId}.{output.name} ({output.type})
                                  </option>
                                ),
                              )}
                            </select>
                          )}

                          {!readOnly && rawVal !== undefined && (
                            <button
                              type="button"
                              data-testid={`inspector-clear-${port.name}`}
                              onClick={() =>
                                handleLiteralChange(port.name, undefined)
                              }
                              className="control-button !h-5 !min-h-5 !px-1.5 !text-[10px]"
                            >
                              Clear
                            </button>
                          )}

                          {isDynamicExtra && !effectiveReadOnly && (
                            <button
                              type="button"
                              data-testid={`inspector-remove-extra-${port.name}`}
                              title="Remove dynamic input"
                              onClick={() =>
                                handleLiteralChange(port.name, undefined)
                              }
                              className="control-button !h-5 !min-h-5 !px-1.5 !text-[10px] text-[var(--color-error)]"
                            >
                              <FeatherIcon name="trash-2" size={11} />
                              <span>Remove</span>
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </div>}

        {/* Outputs & Inline Previews Box */}
        {(!operationTab || operationTab === "Outputs") && <div className="PropertiesBox">
          <div className="PropertiesBoxHeader">
            <span>Outputs ({ports.outputs.length})</span>
            {runState && (
              <span
                className="font-mono text-[10px] font-normal"
                style={{ color: "var(--text-tertiary)" }}
              >
                {runState.id.slice(0, 12)}
              </span>
            )}
          </div>
          <div className="PropertiesBoxContent divide-y divide-[var(--border-subtle)]">
            {ports.outputs.length === 0 ? (
              <p
                className="text-xs py-1"
                style={{ color: "var(--text-tertiary)" }}
              >
                No outputs declared.
              </p>
            ) : (
              ports.outputs.map((out) => {
                const starred = stage?.outputs?.find(field => field.ref === `$${nodeId}.${out.name}`);
                const recorded = records?.find(p => p.direction === "output" && p.port === out.name);
                const recordedMeta =
                  recorded ??
                  runState?.recorded_ports?.find(
                    (p) =>
                      p.node_id === nodeId &&
                      p.direction === "output" &&
                      p.port === out.name,
                  );
                const isProduced = records
                  ? recorded?.status === "produced" || summarizeDirectoryValue(recorded?.value) !== null
                  : Boolean(runState) && nodeRunState?.status === "SUCCESS";
                const target =
                  isProduced && runState
                    ? buildOutputPreviewTarget(runState.id, nodeId, out, recordedMeta)
                    : null;
                const isDirectoryOutput =
                  out.type === "directory" || target?.outputKind === "directory";
                const dirSummary = isDirectoryOutput
                  ? summarizeDirectoryValue(recordedMeta?.value)
                  : null;
                const dirExceedsZipLimit =
                  isDirectoryOutput &&
                  dirSummary !== null &&
                  dirSummary.totalBytes > MAX_DIRECTORY_ZIP_BYTES;
                const previewGuard = canPreviewArtifact({
                  outputType: out.type,
                  kind: target?.outputKind,
                  mediaType: target?.mediaType,
                  filename: target?.filename,
                  sizeBytes: target?.sizeBytes,
                });

                return (
                  <div
                    key={out.name}
                    data-testid={`inspector-output-${out.name}`}
                    className="py-1"
                  >
                    <div className="OutputItem">
                      <div
                        className="OutputNameCell"
                        title={`${out.name} (${out.type}${
                          out.media ? `: ${out.media}` : ""
                        })${out.description ? `\n\n${out.description}` : ""}`}
                      >
                        <FeatherIcon
                          name={getPortIconName(out.type, out.media)}
                          size={12}
                          style={{ color: getPortIconColor(out.type, out.media) }}
                        />
                        {!effectiveReadOnly && onToggleStagePort && (
                          <StagePinButton port={out.name} direction="output" pinned={Boolean(starred)}
                            disabledReason={opEntry?.valid ? undefined : "Only declared operation ports can be featured"}
                            onClick={() => onToggleStagePort(nodeId, out.name, "output")} />
                        )}
                        <span className="truncate font-semibold">
                          {out.name}
                        </span>
                        {out.description && (
                          <span
                            data-testid={`inspector-output-help-${out.name}`}
                            title={out.description}
                            className="inline-flex items-center text-[var(--text-tertiary)] hover:text-[var(--text-secondary)] cursor-help ml-1"
                          >
                            <FeatherIcon name="help-circle" size={11} />
                          </span>
                        )}
                      </div>

                      <div className="OutputValueCell">
                        {target ? (
                          isDirectoryOutput ? (
                            <div className="inline-flex items-center gap-2">
                              <button
                                type="button"
                                data-testid={`inspector-preview-output-${out.name}`}
                                className="OutputItemPreview"
                                onClick={event => {
                                  event.currentTarget.focus();
                                  onPreviewArtifact?.(target);
                                }}
                              >
                                <FeatherIcon name="maximize-2" size={11} />
                                <span>Preview</span>
                              </button>
                              {dirExceedsZipLimit ? (
                                <button
                                  type="button"
                                  disabled
                                  data-testid={`inspector-download-output-${out.name}`}
                                  title="Directory exceeds 200 MiB .zip download limit"
                                  className="OutputItemPreview opacity-50 cursor-not-allowed"
                                >
                                  <FeatherIcon name="download" size={11} />
                                  <span>Download .zip</span>
                                </button>
                              ) : (
                                <a
                                  data-testid={`inspector-download-output-${out.name}`}
                                  href={`${target.url}?download=1`}
                                  download={target.filename}
                                  className="OutputItemPreview"
                                >
                                  <FeatherIcon name="download" size={11} />
                                  <span>Download .zip</span>
                                </a>
                              )}
                            </div>
                          ) : previewGuard.previewable ? (
                            <button
                              type="button"
                              data-testid={`inspector-preview-output-${out.name}`}
                              className="OutputItemPreview"
                              onClick={event => {
                                event.currentTarget.focus();
                                onPreviewArtifact?.(target);
                              }}
                            >
                              <FeatherIcon name="maximize-2" size={11} />
                              <span>Preview</span>
                            </button>
                          ) : (
                            <div className="flex flex-wrap justify-end gap-2">
                              <a
                                data-testid={`inspector-download-output-${out.name}`}
                                href={`${target.url}?download=1`}
                                download={target.filename}
                                className="OutputItemPreview"
                              >
                                <FeatherIcon name="download" size={11} />
                                <span>Download</span>
                              </a>
                              {target.outputKind === "file" && canOpenArtifactInViewer(target.mediaType, target.filename) && (
                                <ArtifactViewerLink outputUrl={target.url} label={out.name} className="OutputItemPreview" raw />
                              )}
                            </div>
                          )
                        ) : (
                          <span
                            className="text-[11px] whitespace-pre-wrap [overflow-wrap:anywhere]"
                            style={{ color: "var(--text-tertiary)" }}
                          >
                            {records ? describeRecordedPort(recorded) : runState
                              ? nodeRunState?.status ?? "PENDING"
                              : out.type}
                          </span>
                        )}
                      </div>
                    </div>

                    {starred && !effectiveReadOnly && (
                      <StageFieldLabel key={starred.ref} field={starred} stageId={currentStage} direction="output"
                        onUpdateStageFieldLabel={onUpdateStageFieldLabel} />
                    )}
                    {target &&
                      (isDirectoryOutput ? (
                        <p
                          data-testid={`inspector-directory-summary-${out.name}`}
                          className="mt-1 text-[11px] font-mono"
                          style={{ color: "var(--text-secondary)" }}
                        >
                          {dirSummary
                            ? formatDirectorySummary(dirSummary.entryCount, dirSummary.totalBytes)
                            : "Directory output"}
                          {dirExceedsZipLimit && (
                            <span
                              className="ml-1.5 font-sans"
                              style={{ color: "var(--text-tertiary)" }}
                            >
                              · Exceeds 200 MiB .zip download limit
                            </span>
                          )}
                        </p>
                      ) : out.value_type && target.hasScalarValue ? (
                        <div className="mt-1">
                          <TypedValueHost
                            label={`${nodeId}.${out.name}`}
                            bindingId={`inspector-out:${runState?.id ?? "run"}:${nodeId}.${out.name}`}
                            valueType={out.value_type}
                            widget={out.widget}
                            resolvedValue={{
                              value: target.scalarValue,
                              hasValue: true,
                              defaultValue: null,
                              hasDefault: false,
                            }}
                            hostEditable={false}
                            testId={`inline-output-preview-${target.title}`}
                          />
                        </div>
                      ) : previewGuard.previewable && detectPreviewKind(target.mediaType, target.filename) !== "html" ? (
                        <InlineOutputPreview
                          target={target}
                          onPreviewArtifact={onPreviewArtifact}
                        />
                      ) : (
                        previewGuard.reason && (
                          <p
                            className="mt-1 text-[11px]"
                            style={{ color: "var(--text-tertiary)" }}
                          >
                            {previewGuard.reason}
                          </p>
                        )
                      ))}
                  </div>
                );
              })
            )}
          </div>
        </div>}
      </div>
    </PropertiesBarAside>
  );
}
