import { GraphMenuButton } from "./GraphMenuTarget";
import { describeRecordedPort, extractRecordedScalarValue } from "./recordedPorts";
import { useState } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import type { InputPortSpec, NodeStatus } from "../api/types.gen";
import {
  FeatherIcon,
  getPortIconColor,
  getPortIconName,
  type FeatherIconName,
} from "../components/FeatherIcon";
import { ResetDraftBadges } from "../components/ResetParameters";
import { PortInput } from "../components/PortInput";
import { OperationProgress } from "../components/OperationProgress";
import { canPreviewArtifact } from "../previewers/ArtifactPreviewDialog";
import { MarkdownPreviewer } from "../previewers/MarkdownPreviewer";
import { TypedValueHost } from "../widgets";
import {
  extractNodeRef,
  getCacheHint,
  getStatusHint,
  inputHandleId,
  outputHandleId,
  type WorkflowGraphNode,
} from "./types";

function stagePortLabel(labels: Record<string, string> | undefined, port: string) {
  return labels && Object.hasOwn(labels, port) ? labels[port] || port : undefined;
}

function getStatusIcon(status?: NodeStatus): {
  icon: FeatherIconName;
  color: string;
  spin?: boolean;
} {
  switch (status) {
    case "SUCCESS":
      return { icon: "check-circle", color: "var(--color-status-success)" };
    case "RUNNING":
    case "BUILDING_ENVIRONMENT":
      return {
        icon: "loader",
        color: "var(--color-status-running)",
        spin: true,
      };
    case "WAITING_FOR_USER":
      return { icon: "help-circle", color: "var(--color-status-in-queue)" };
    case "FAILED":
      return { icon: "alert-circle", color: "var(--color-status-failed)" };
    case "CANCELED":
    case "BLOCKED":
      return { icon: "slash", color: "var(--color-status-canceled)" };
    case "PENDING":
      return { icon: "clock", color: "var(--color-status-pending)" };
    default:
      return { icon: "cpu", color: "var(--color-primary)" };
  }
}

export function WorkflowNode({ data, selected }: NodeProps<WorkflowGraphNode>) {
  const {
    nodeId,
    spec,
    opEntry,
    nodeState,
    records,
    nodeDiff,
    inputs,
    outputs,
    stageInputs,
    stageOutputs,
    isSelected,
    readOnly,
    onLiteralChange,
    onPreviewOutput,
  } = data;
  const [showDefaults, setShowDefaults] = useState(false);
  const [descExpanded, setDescExpanded] = useState<boolean>(false);
  const [expandedPorts, setExpandedPorts] = useState<Record<string, boolean>>(
    {},
  );

  const isNotInRun = nodeDiff?.status === "not_in_run";
  const isNewInRun = nodeDiff?.status === "new_in_run";
  const isAddedByAgent = Boolean(spec.meta?.injected_by);
  const isSuperseded = Boolean(spec.meta?.superseded_by);
  const status = nodeState?.status;
  const statusLower = isNotInRun ? "not_in_run" : (status || "ready").toLowerCase();
  const activeSelected = Boolean(selected || isSelected);
  const displayTitle = spec.title || opEntry?.title || nodeId;
  const description = opEntry?.description?.trim() || "";
  const statusIcon = isNotInRun
    ? { icon: "slash" as const, color: "var(--color-status-failed)" }
    : getStatusIcon(status);

  const togglePortExpanded = (portName: string) => {
    setExpandedPorts((prev) => ({
      ...prev,
      [portName]: !prev[portName],
    }));
  };

  // Unwired inputs render in the ComfyUI bottom widget stack
  const unwiredInputs: Array<InputPortSpec> = inputs.filter(
    (port) => extractNodeRef(spec.inputs?.[port.name]) === null,
  );

  const primaryWidgets: InputPortSpec[] = [];
  const defaultWidgets: InputPortSpec[] = [];
  for (const port of unwiredInputs) {
    const primary = stagePortLabel(stageInputs, port.name) || (port.required && port.default == null)
      || spec.inputs?.[port.name] !== undefined || nodeDiff?.changedInputs?.[port.name]
      || (records && !data.defaultRunInputs?.includes(port.name));
    if (primary) primaryWidgets.push(port);
    else defaultWidgets.push(port);
  }
  const visibleWidgets = showDefaults ? [...primaryWidgets, ...defaultWidgets] : primaryWidgets;

  const hasDiff = Boolean(nodeDiff && nodeDiff.status !== "unchanged");

  return (
    <div
      data-testid={`graph-node-${nodeId}`}
      data-graph-menu-node={nodeId}
      data-node-status={isNotInRun ? "NOT_IN_RUN" : (status ?? "IDLE")}
      className={`flow-node node-running-status-${statusLower} ${
        activeSelected ? "selected" : ""
      } ${isNotInRun ? "is-not-in-run" : ""} ${isNewInRun ? "is-new-in-run" : ""}`}
    >
      {/* Blender / ComfyUI Status-Colored Header */}
      <div className="flow-node-header">
        <div className="flex items-center justify-between gap-1.5">
          <div className="flex items-center gap-1.5 min-w-0">
            <span
              title={getStatusHint(status, isNotInRun, nodeState?.error)}
              className="inline-flex items-center shrink-0 cursor-help"
            >
              <FeatherIcon
                name={statusIcon.icon}
                size={13}
                className={statusIcon.spin ? "animate-spin" : ""}
                style={{ color: statusIcon.color }}
              />
            </span>
            <div className={`flow-title-text${readOnly ? "" : " nodrag select-text cursor-text"}`} title={displayTitle}>
              {displayTitle}
            </div>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            {(!readOnly || nodeState) && <GraphMenuButton label={`Actions for operation ${nodeId}`}
              scope={readOnly ? "run" : "draft"} />}
            {isAddedByAgent && (
              <span
                data-testid={`badge-added-by-agent-${nodeId}`}
                className="node-diff-badge new-in-run"
                title={`Injected by ${spec.meta?.injected_by}`}
              >
                <FeatherIcon name="cpu" size={9} />
                <span>ADDED BY AGENT</span>
              </span>
            )}
            {isSuperseded && (
              <span
                data-testid={`badge-superseded-${nodeId}`}
                className="node-diff-badge"
                title={`Superseded by ${spec.meta?.superseded_by}`}
              >
                <span>SUPERSEDED</span>
              </span>
            )}
            {opEntry?.side_effects === "write" && (
              <span
                data-testid={`badge-side-effects-write-${nodeId}`}
                className="node-diff-badge"
                style={{
                  borderColor: "var(--color-warning)",
                  color: "var(--color-warning)",
                }}
                title="External write side effects (side_effects='write')"
              >
                <FeatherIcon name="upload-cloud" size={9} />
                <span>WRITE</span>
              </span>
            )}
            {hasDiff && nodeDiff && !isAddedByAgent && (
              <span
                data-testid={`graph-node-diff-${nodeId}`}
                className={`node-diff-badge ${
                  isNotInRun ? "not-in-run" : isNewInRun ? "new-in-run" : ""
                }`}
                title={
                  isNotInRun
                    ? "This operation did not exist in this run"
                    : isNewInRun
                      ? "This operation was present in this run, but is not in the current workflow"
                      : "This node's inputs or operation differ from the selected run"
                }
              >
                <FeatherIcon
                  name={isNotInRun ? "slash" : isNewInRun ? "plus" : "git-commit"}
                  size={9}
                />
                <span>
                  {isNotInRun ? "NOT IN RUN" : isNewInRun ? "NEW" : "DIFF"}
                </span>
              </span>
            )}
            {nodeState?.cache_hit && (
              <span
                data-testid={`graph-node-cache-${nodeId}`}
                title={getCacheHint(nodeState)}
                className="inline-flex items-center cursor-help"
                style={{ color: "var(--color-status-ready)" }}
              >
                <FeatherIcon name="zap" size={12} />
                <span className="sr-only">cache hit</span>
              </span>
            )}
            {nodeState?.warnings && nodeState.warnings.length > 0 && (
              <span
                data-testid={`graph-node-warnings-${nodeId}`}
                title={nodeState.warnings.join("\n")}
                className="inline-flex items-center gap-0.5 cursor-help text-[10px] font-mono"
                style={{ color: "var(--color-warning)" }}
              >
                <FeatherIcon name="alert-triangle" size={12} />
                <span>{nodeState.warnings.length}</span>
              </span>
            )}
            {description && (
              <button
                type="button"
                data-testid={`node-desc-toggle-${nodeId}`}
                title={
                  descExpanded ? "Hide description" : "Show description"
                }
                onClick={(e) => {
                  e.stopPropagation();
                  setDescExpanded((v) => !v);
                }}
                className="nodrag p-0.5 rounded hover:bg-[var(--bg-button-hover)]"
                style={{ color: "var(--text-secondary)" }}
              >
                <FeatherIcon
                  name={descExpanded ? "chevron-up" : "file-text"}
                  size={12}
                />
              </button>
            )}
          </div>
        </div>

        <div className="mt-0.5 flex items-center justify-between gap-1 text-[10px] font-normal normal-case tracking-normal">
          <span
            className="truncate font-mono"
            style={{ color: "var(--text-secondary)" }}
          >
            {nodeId}
          </span>
          {status && <span data-testid={`graph-node-status-${nodeId}`}>{status}</span>}
        </div>
        {nodeState && <div className="flex flex-wrap gap-1 empty:hidden"><ResetDraftBadges nodeId={nodeId} /></div>}
        <OperationProgress nodeState={nodeState} variant="graph" />
      </div>

      {/* Expandable Multiline / Markdown Description Section */}
      {description && descExpanded && (
        <div
          data-testid={`node-description-${nodeId}`}
          className="flow-node-description nodrag"
          onClick={(e) => e.stopPropagation()}
        >
          <MarkdownPreviewer content={description} />
        </div>
      )}

      {/* Body: ComfyUI Top Two-Column Socket Zone + Bottom Pill Widget Stack */}
      <div className="flow-node-body">
        {(inputs.length > 0 || outputs.length > 0) && (
          <div className="flow-node-sockets">
            {/* Left Column: Input Sockets */}
            <div className="flow-node-sockets-col">
              {inputs.map((port) => {
                const rawVal = spec.inputs?.[port.name];
                const ref = extractNodeRef(rawVal);
                const dotColor = getPortIconColor(port.type, port.media);
                const stageLabel = stagePortLabel(stageInputs, port.name) ??
                  (!records && port.required && rawVal === undefined ? port.name : undefined);
                return (
                  <div key={port.name} className="flow-node-socket-row input">
                    <Handle
                      type="target"
                      position={Position.Left}
                      id={inputHandleId(port.name)}
                      data-testid={`handle-in-${nodeId}-${port.name}`}
                      style={{
                        backgroundColor: dotColor,
                        left: "-6px",
                        top: "50%",
                        transform: "translateY(-50%)",
                      }}
                    />
                    <span
                      className="truncate"
                      style={{
                        color: ref
                          ? "var(--text-primary)"
                          : "var(--text-secondary)",
                      }}
                      title={
                        stageLabel ? `Stage input: ${stageLabel} (${port.name})` : ref
                          ? `${port.name} <- $${ref.from_node}.${ref.output}`
                          : `${port.name} (${port.type})`
                      }
                    >
                      {stageLabel && <FeatherIcon name="edit-3" size={10} className="inline mr-1" />}
                      {stageLabel ?? port.name}
                    </span>
                  </div>
                );
              })}
            </div>

            {/* Right Column: Output Sockets */}
            <div className="flow-node-sockets-col">
              {outputs.map((port) => {
                const recorded = records?.find(
                  (p) => p.direction === "output" && p.port === port.name,
                );
                const manifest =
                  recorded?.value && typeof recorded.value === "object"
                    ? (recorded.value as Record<string, unknown>)
                    : undefined;
                const isProduced = records
                  ? recorded?.status === "produced" || manifest?.kind === "directory" && Array.isArray(manifest.entries)
                  : nodeState?.status === "SUCCESS";
                const canPreview =
                  isProduced &&
                  canPreviewArtifact({
                    outputType: port.type,
                    kind:
                      typeof manifest?.kind === "string"
                        ? manifest.kind
                        : undefined,
                    mediaType:
                      (typeof manifest?.media === "string"
                        ? manifest.media
                        : undefined) ?? port.media,
                    filename:
                      typeof manifest?.filename === "string"
                        ? manifest.filename
                        : undefined,
                    sizeBytes:
                      typeof manifest?.size_bytes === "number"
                        ? manifest.size_bytes
                        : undefined,
                  }).previewable;
                const dotColor = getPortIconColor(port.type, port.media);
                const stageLabel = stagePortLabel(stageOutputs, port.name);
                return (
                  <div key={port.name} className="flow-node-socket-row output" data-graph-menu-output={port.name}>
                    <GraphMenuButton label={`Actions for output ${nodeId}.${port.name}`} />
                    {canPreview && onPreviewOutput && (
                      <button
                        type="button"
                        data-testid={`node-output-preview-${nodeId}-${port.name}`}
                        title={`Preview ${nodeId}.${port.name}`}
                        className="flow-node-output-eye nodrag"
                        onClick={(e) => {
                          e.stopPropagation();
                          onPreviewOutput(nodeId, port);
                        }}
                      >
                        <FeatherIcon name="eye" size={11} />
                      </button>
                    )}
                    <span
                      className="truncate font-semibold"
                      title={stageLabel ? `Featured result: ${stageLabel} (${port.name})` : `${port.name} (${port.type})`}
                    >
                      {stageLabel && <FeatherIcon name="star" size={10} className="inline mr-1" />}
                      {stageLabel ?? port.name}
                    </span>
                    <Handle
                      type="source"
                      position={Position.Right}
                      id={outputHandleId(port.name)}
                      data-testid={`handle-out-${nodeId}-${port.name}`}
                      style={{
                        backgroundColor: dotColor,
                        right: "-6px",
                        top: "50%",
                        transform: "translateY(-50%)",
                      }}
                    />
                  </div>
                );
              })}
            </div>
          </div>
        )}

        {/* Bottom Zone: ComfyUI Pill Widgets for Unwired Inputs */}
        {unwiredInputs.length > 0 && (
          <div
            className="flow-node-widgets nodrag"
            onClick={(e) => e.stopPropagation()}
          >
            {visibleWidgets.map((port) => {
              if (records) {
                const matchedRecord = records.find(
                  (p) => p.direction === "input" && p.port === port.name,
                );
                if (port.value_type) {
                  const recScalar = extractRecordedScalarValue(matchedRecord);
                  if (recScalar.present) {
                    return (
                      <div key={port.name} className="comfy-widget-multiline">
                        <span className="comfy-widget-label">
                          <FeatherIcon
                            name={getPortIconName(port.type, port.media)}
                            size={10}
                            style={{ color: getPortIconColor(port.type, port.media) }}
                          />
                          <span>{port.name}</span>
                        </span>
                        <TypedValueHost
                          label={`${nodeId}.${port.name}`}
                          bindingId={`graph-run:${nodeId}.${port.name}`}
                          valueType={port.value_type}
                          widget={port.widget}
                          resolvedValue={{
                            value: recScalar.value,
                            hasValue: true,
                            defaultValue: null,
                            hasDefault: false,
                          }}
                          hostEditable={false}
                          compact={true}
                          testId={`node-input-${nodeId}-${port.name}`}
                        />
                      </div>
                    );
                  }
                }
                const text = describeRecordedPort(matchedRecord);
                return <div key={port.name} className="comfy-widget-pill" title={text}>
                  <span className="comfy-widget-label">{port.name}</span>
                  <span className="truncate">{text}</span>
                </div>;
              }
              const pinnedLabel = stagePortLabel(stageInputs, port.name);
              if (pinnedLabel) {
                return <div key={port.name} className="comfy-widget-pill" title={`Stage input: ${port.name}`}>
                  <span className="comfy-widget-label"><FeatherIcon name="star" size={10} />Stage input</span>
                  <span className="truncate">{pinnedLabel}</span>
                </div>;
              }
              const inputDiff = nodeDiff?.changedInputs?.[port.name];
              const diffTitle = inputDiff
                ? `Modified in editor (Run: ${JSON.stringify(
                    inputDiff.runValue ?? null,
                  )} → Editor: ${JSON.stringify(inputDiff.editorValue ?? null)})`
                : undefined;
              const hasSaved = Boolean(
                spec.inputs &&
                  Object.hasOwn(spec.inputs, port.name) &&
                  spec.inputs[port.name] !== undefined,
              );
              const rawVal = hasSaved ? spec.inputs?.[port.name] : undefined;

              if (port.value_type) {
                return (
                  <div
                    key={port.name}
                    title={diffTitle}
                    className={`comfy-widget-multiline ${
                      inputDiff ? "is-diff" : ""
                    }`}
                  >
                    <span className="comfy-widget-label">
                      <FeatherIcon
                        name={getPortIconName(port.type, port.media)}
                        size={10}
                        style={{ color: getPortIconColor(port.type, port.media) }}
                      />
                      <span>{port.name}</span>
                    </span>
                    <PortInput
                      port={port}
                      value={rawVal}
                      hasValue={hasSaved}
                      bindingId={`node:${nodeId}.${port.name}`}
                      readOnly={readOnly}
                      compact={true}
                      showPresets={false}
                      allowListEditor={false}
                      testId={`node-input-${nodeId}-${port.name}`}
                      onChange={(nextVal) =>
                        onLiteralChange?.(nodeId, port.name, nextVal)
                      }
                    />
                  </div>
                );
              }
              const effectiveVal =
                rawVal !== undefined
                  ? rawVal
                  : port.default !== undefined && port.default !== null
                  ? port.default
                  : "";
              const rawString =
                rawVal !== undefined && rawVal !== null
                  ? typeof rawVal === "object"
                    ? JSON.stringify(rawVal, null, 2)
                    : String(rawVal)
                  : "";
              const isMultilineCapable =
                port.type === "str" || port.type === "json";
              const isExpanded =
                Boolean(expandedPorts[port.name]) ||
                port.type === "json" ||
                rawString.includes("\n");

              if (
                isMultilineCapable &&
                !(port.options && port.options.length > 0) &&
                isExpanded
              ) {
                return (
                  <div
                    key={port.name}
                    title={diffTitle}
                    className={`comfy-widget-multiline ${
                      inputDiff ? "is-diff" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between">
                      <span className="comfy-widget-label">
                        <FeatherIcon
                          name={getPortIconName(port.type, port.media)}
                          size={10}
                          style={{ color: getPortIconColor(port.type, port.media) }}
                        />
                        <span>{port.name}</span>
                      </span>
                      <button
                        type="button"
                        data-testid={`node-input-expand-${nodeId}-${port.name}`}
                        title="Collapse to single-line pill"
                        onClick={() => togglePortExpanded(port.name)}
                        className="p-0.5 rounded hover:bg-[var(--bg-button-hover)]"
                        style={{ color: "var(--text-tertiary)" }}
                      >
                        <FeatherIcon name="minimize-2" size={10} />
                      </button>
                    </div>
                    <textarea
                      data-testid={`node-input-${nodeId}-${port.name}`}
                      rows={3}
                      disabled={readOnly}
                      placeholder={
                        port.default !== null && port.default !== undefined
                          ? typeof port.default === "object"
                            ? JSON.stringify(port.default)
                            : String(port.default)
                          : port.name
                      }
                      value={rawString}
                      onChange={(e) => {
                        const raw = e.target.value;
                        if (raw === "") {
                          onLiteralChange?.(nodeId, port.name, undefined);
                          return;
                        }
                        if (port.type === "json") {
                          try {
                            onLiteralChange?.(
                              nodeId,
                              port.name,
                              JSON.parse(raw),
                            );
                          } catch {
                            onLiteralChange?.(nodeId, port.name, raw);
                          }
                        } else {
                          onLiteralChange?.(nodeId, port.name, raw);
                        }
                      }}
                    />
                  </div>
                );
              }

              return (
                <div
                  key={port.name}
                  title={diffTitle}
                  className={`comfy-widget-pill ${inputDiff ? "is-diff" : ""}`}
                >
                  <span className="comfy-widget-label">
                    <FeatherIcon
                      name={getPortIconName(port.type, port.media)}
                      size={10}
                      style={{ color: getPortIconColor(port.type, port.media) }}
                    />
                    <span>{port.name}</span>
                  </span>

                  <div className="flex items-center justify-end gap-1 flex-1 min-w-0">
                    <PortInput
                      port={port}
                      value={rawVal !== undefined ? rawVal : effectiveVal === "" ? undefined : effectiveVal}
                      readOnly={readOnly}
                      compact={true}
                      showPresets={false}
                      allowListEditor={false}
                      testId={`node-input-${nodeId}-${port.name}`}
                      onChange={(nextVal) =>
                        onLiteralChange?.(nodeId, port.name, nextVal)
                      }
                    />

                    {isMultilineCapable &&
                      !(port.options && port.options.length > 0) && (
                        <button
                          type="button"
                          data-testid={`node-input-expand-${nodeId}-${port.name}`}
                          title="Expand multiline editor"
                          onClick={() => togglePortExpanded(port.name)}
                          className="p-0.5 rounded hover:bg-[var(--bg-button-hover)] shrink-0"
                          style={{ color: "var(--text-tertiary)" }}
                        >
                          <FeatherIcon name="maximize-2" size={10} />
                        </button>
                      )}
                  </div>
                </div>
              );
            })}
            {defaultWidgets.length > 0 && (
              <button type="button" data-testid={`node-toggle-defaults-${nodeId}`}
                className="nodrag self-start text-[10px] text-[var(--text-tertiary)]"
                aria-expanded={showDefaults} onClick={() => setShowDefaults(open => !open)}>
                {showDefaults ? "Hide defaults" : `+ ${defaultWidgets.length} default${defaultWidgets.length === 1 ? "" : "s"}`}
              </button>
            )}
          </div>
        )}
      </div>

      {/* Error footer if failed */}
      {nodeState?.error && (
        <div
          className="px-2.5 py-1.5 font-mono text-[10px] truncate rounded-b-lg"
          style={{
            borderTop: "1px solid color-mix(in srgb, var(--color-error) 50%, transparent)",
            backgroundColor: "color-mix(in srgb, var(--color-error) 12%, var(--bg-card))",
            color: "var(--color-status-failed)",
          }}
        >
          {nodeState.error}
        </div>
      )}
    </div>
  );
}
