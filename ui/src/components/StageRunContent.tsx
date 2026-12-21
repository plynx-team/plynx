import { useId } from "react";
import type { OpEntry, OutputPortSpec, RecordedPort, RunState } from "../api/types.gen";
import { buildOutputPreviewTarget, type ArtifactPreviewTarget } from "../graph/NodeInspector";
import { describeRecordedPort } from "../graph/recordedPorts";
import { canPreviewArtifact, detectPreviewKind } from "../previewers/ArtifactPreviewDialog";
import { ArtifactViewerLink } from "../previewers/ArtifactViewerLink";
import { canOpenArtifactInViewer } from "../previewers/artifactTypes";
import {
  MAX_DIRECTORY_ZIP_BYTES,
  formatDirectorySummary,
  summarizeDirectoryValue,
} from "../previewers/DirectoryPreviewer";
import { displayValue } from "../utils/displayValue";
import { extractSafeHttpUrl } from "../utils/url";
import { TypedValueHost } from "../widgets";
import { StageTextExcerpt, excerpt } from "./StageTextExcerpt";
import { SubmittedStageInputs } from "./SubmittedStageInputs";
import { stageActionId } from "./runStages";
import { CheckpointCard } from "../stepper/CheckpointCard";
import { StageApprovalCard } from "../stepper/StageApprovalCard";
import { FeatherIcon } from "./FeatherIcon";
import type { RunStage } from "./runStages";

interface StageRunContentProps {
  run: RunState;
  stage: RunStage;
  opsMap?: Record<string, OpEntry>;
  onApproved?: (stageId: string) => void;
  onCheckpointAnswered?: () => void;
  onPreviewArtifact?: (target: ArtifactPreviewTarget) => void;
}

const portRef = (record: RecordedPort) => `$${record.node_id}.${record.port}`;

function Result({ runId, label, refName, record, outputSpec, onPreviewArtifact }: {
  runId: string;
  label: string;
  refName: string;
  record?: RecordedPort;
  outputSpec?: OutputPortSpec;
  onPreviewArtifact?: StageRunContentProps["onPreviewArtifact"];
}) {
  const value = record?.value;
  const manifest = value && typeof value === "object" ? value : {};
  const kind = "kind" in manifest ? manifest.kind : undefined;
  const scalarValue = kind === "scalar" && "value" in manifest ? manifest.value : undefined;
  const safeHref = extractSafeHttpUrl(scalarValue);
  const media = "media" in manifest && typeof manifest.media === "string" ? manifest.media : undefined;
  const filename = "filename" in manifest && typeof manifest.filename === "string" ? manifest.filename : undefined;
  const sizeBytes = "size_bytes" in manifest && typeof manifest.size_bytes === "number" ? manifest.size_bytes : undefined;
  const isDirectory = kind === "directory";
  const dirSummary = isDirectory ? summarizeDirectoryValue(manifest) : null;
  const dirExceedsZipLimit =
    isDirectory && dirSummary !== null && dirSummary.totalBytes > MAX_DIRECTORY_ZIP_BYTES;
  const target = record && (record.status === "produced" || dirSummary !== null) ? {
    ...buildOutputPreviewTarget(
      runId,
      record.node_id,
      outputSpec ?? { name: record.port, type: kind === "file" ? "file" : isDirectory ? "directory" : "json", media },
      record,
    ),
    title: label,
  } : undefined;
  const previewGuard = canPreviewArtifact({
    kind: typeof kind === "string" ? kind : undefined,
    mediaType: media,
    filename,
    sizeBytes: isDirectory ? dirSummary?.totalBytes : sizeBytes,
  });
  const preview = kind === "file" && previewGuard.previewable ? detectPreviewKind(media, filename) : undefined;
  const textFile =
    previewGuard.previewable &&
    preview !== "html" &&
    (media?.startsWith("text/") ||
      preview === "csv" ||
      preview === "tsv" ||
      preview === "json" ||
      preview === "markdown" ||
      preview === "text" ||
      /\.(txt|md|csv|tsv|log)$/i.test(filename ?? ""));
  const downloadHref = target
    ? (kind === "file" || isDirectory || !previewGuard.previewable ? `${target.url}?download=1` : target.url)
    : undefined;
  const renderedScalar = kind === "scalar" && "value" in manifest ? displayValue(scalarValue) : "";
  const isInlineScalar =
    kind === "scalar" &&
    "value" in manifest &&
    (Boolean(safeHref) ||
      (!String(scalarValue).includes("\n") &&
        !renderedScalar.includes("\n") &&
        String(scalarValue).length <= 120 &&
        renderedScalar.length <= 120));
  const actions = target ? (
    <div className="flex shrink-0 flex-wrap items-center gap-1">
      {previewGuard.previewable && onPreviewArtifact && (
        <button
          className="control-button m-0 h-[22px] min-h-[22px] gap-1 px-2 py-0 text-[11px]"
          type="button"
          onClick={event => {
            event.currentTarget.focus();
            onPreviewArtifact(target);
          }}
          aria-label={`Preview ${label}`}
        >
          <FeatherIcon name="eye" size={11} /> Preview
        </button>
      )}
      {isDirectory && dirExceedsZipLimit ? (
        <button
          type="button"
          disabled
          title="Directory exceeds 200 MiB .zip download limit"
          aria-label={`Download ${label}`}
          className="control-button m-0 h-[22px] min-h-[22px] gap-1 px-2 py-0 text-[11px] opacity-50 cursor-not-allowed"
        >
          <FeatherIcon name="download" size={11} />
          Download .zip
        </button>
      ) : (
        <a
          className="control-button m-0 h-[22px] min-h-[22px] gap-1 px-2 py-0 text-[11px]"
          href={downloadHref}
          download={target.filename}
          aria-label={`Download ${label}`}
        >
          <FeatherIcon name="download" size={11} />
          {isDirectory ? "Download .zip" : "Download"}
        </a>
      )}
      {kind === "file" && !previewGuard.previewable && canOpenArtifactInViewer(media, filename) && (
        <ArtifactViewerLink outputUrl={target.url} label={label} raw
          className="control-button m-0 h-[22px] min-h-[22px] gap-1 px-2 py-0 text-[11px]" />
      )}
    </div>
  ) : null;

  return (
    <li className="stage-field">
      <div className="stage-field-label" title={refName}>
        {label === refName ? <code>{label}</code> : label}
      </div>
      <div className="min-w-0">
        {target ? (
          kind === "scalar" && "value" in manifest && outputSpec?.value_type ? (
            <div className="space-y-1.5">
              <TypedValueHost
                label={label}
                bindingId={`stage-out:${runId}:${refName}`}
                valueType={outputSpec.value_type}
                widget={outputSpec.widget}
                resolvedValue={{
                  value: scalarValue,
                  hasValue: true,
                  defaultValue: null,
                  hasDefault: false,
                }}
                hostEditable={false}
                testId={`stage-output-typed-${refName}`}
              />
              {actions && <div className="flex justify-end">{actions}</div>}
            </div>
          ) : previewGuard.previewable && isInlineScalar ? (
            <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1">
              {safeHref ? (
                <a
                  href={safeHref}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid={`stage-output-link-${refName}`}
                  className="inline-flex min-w-0 items-center gap-1 break-all underline text-[var(--color-primary)]"
                >
                  <span>{String(scalarValue).trim()}</span>
                  <FeatherIcon name="external-link" size={12} />
                </a>
              ) : (
                <span
                  className={`min-w-0 whitespace-pre-wrap text-[var(--text-primary)]${
                    typeof scalarValue === "number" || typeof scalarValue === "boolean"
                      ? " font-mono"
                      : ""
                  }`}
                >
                  {renderedScalar}
                </span>
              )}
              {actions}
            </div>
          ) : previewGuard.previewable && (preview === "image" || preview === "audio") ? (
            <div className="space-y-1.5">
              {preview === "image" && <img loading="lazy" className="stage-output-image" src={target.url} alt={label} />}
              {preview === "audio" && <audio controls preload="none" className="h-9 max-w-full" src={target.url} aria-label={label} />}
              {actions}
            </div>
          ) : previewGuard.previewable && (kind === "scalar" || textFile) ? (
            <div className="space-y-1">
              <div
                data-testid={`stage-output-box-${refName}`}
                className="max-h-24 overflow-hidden rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
              >
                {kind === "scalar" ? (
                  <p className="whitespace-pre-wrap">{excerpt(renderedScalar)}</p>
                ) : sizeBytes === 0 ? (
                  <p>Empty text</p>
                ) : (
                  <StageTextExcerpt key={target.url} url={target.url} filename={filename} />
                )}
              </div>
              <div className="flex justify-end">{actions}</div>
            </div>
          ) : (
            <div
              data-testid={`stage-output-box-${refName}`}
              className="flex max-h-24 flex-wrap items-center justify-between gap-2 overflow-hidden rounded border border-[var(--border-subtle)] bg-[var(--bg-panel-secondary)] px-2.5 py-1.5 text-xs text-[var(--text-primary)]"
            >
              <div className="min-w-0">
                {isDirectory ? (
                  <>
                    <p className="font-mono">
                      {dirSummary
                        ? formatDirectorySummary(dirSummary.entryCount, dirSummary.totalBytes)
                        : "Directory output"}
                    </p>
                    {dirExceedsZipLimit && (
                      <p className="text-[11px] text-[var(--text-secondary)]">
                        Directory exceeds 200 MiB .zip download limit.
                      </p>
                    )}
                  </>
                ) : previewGuard.previewable ? (
                  <p><code>{filename ?? displayValue("path" in manifest ? manifest.path : undefined)}</code></p>
                ) : (
                  <>
                    {filename ? <p><code>{filename}</code></p> : previewGuard.reason && <p className="text-[var(--text-secondary)]">{previewGuard.reason}</p>}
                    {filename && previewGuard.reason && <p className="text-[11px] text-[var(--text-secondary)]">{previewGuard.reason}</p>}
                  </>
                )}
              </div>
              {actions}
            </div>
          )
        ) : <p className="whitespace-pre-wrap text-[var(--text-secondary)]">{describeRecordedPort(record)}</p>}
      </div>
    </li>
  );
}

export function StageRunContent({ run, stage, opsMap, onApproved, onCheckpointAnswered, onPreviewArtifact }: StageRunContentProps) {
  const id = useId();
  const stageNodeIds = new Set(stage.nodes.map(node => node.id));
  const stageRecords = (run.recorded_ports ?? []).filter(record => stageNodeIds.has(record.node_id) || record.node_id === stage.validator?.id);
  const outputs = new Map(stageRecords.filter(record => record.direction === "output").map(record => [portRef(record), record]));
  const featured = stage.definition?.outputs ?? [];
  const resolveOutputSpec = (ref: string): OutputPortSpec | undefined => {
    const [nodeId, portName] = ref.slice(1).split(".");
    const node = stage.nodes.find(n => n.id === nodeId);
    const opEntry = node?.spec ? opsMap?.[node.spec.op] : undefined;
    return opEntry?.outputs.find(out => out.name === portName);
  };
  const otherOutputs = stage.nodes.flatMap(node => stageRecords.filter(record =>
    record.node_id === node.id && record.direction === "output" &&
    !featured.some(field => field.ref === portRef(record))
  ));
  const fallback = !featured.length && otherOutputs.find(record => record.status === "produced");
  const visible = fallback ? [{ ref: portRef(fallback), label: `${fallback.node_id}.${fallback.port}` }] : featured;
  const remaining = [
    ...otherOutputs.filter(record => record !== fallback),
    ...stageRecords.filter(record => record.node_id === stage.validator?.id &&
      record.direction === "output" && record.port !== "summary"),
  ];
  const inputAction = stage.actions.find(action => action.kind === "input");
  const pending = stage.actions.filter(action => action.kind !== "input");
  return (
    <div className="space-y-3 text-xs empty:hidden" data-testid={`stage-run-content-${stage.id}`}>
      {pending.length > 0 && (
        <section aria-labelledby={`${id}-attention`} className="space-y-2">
          <h3 id={`${id}-attention`} className="text-sm font-semibold">Needs your attention</h3>
          {pending.map(action => (
            <div key={`${action.kind}:${action.id}`} id={stageActionId(run.id, stage.id, action)} tabIndex={-1}>
              {action.kind === "checkpoint" ? (
                <CheckpointCard runId={run.id} checkpoint={action.checkpoint} onAnswered={onCheckpointAnswered} />
              ) : (
                <StageApprovalCard runId={run.id} stageId={stage.id} stageTitle={stage.title}
                  gateState={action.gate} runInputs={run.run_inputs} onApproved={onApproved} />
              )}
            </div>
          ))}
        </section>
      )}
      {inputAction?.kind === "input" ? (
        <div id={stageActionId(run.id, stage.id, inputAction)} tabIndex={-1}>
          <StageApprovalCard runId={run.id} stageId={stage.id} stageTitle={stage.title}
            gateState={inputAction.gate} runInputs={run.run_inputs} onApproved={onApproved} />
        </div>
      ) : <SubmittedStageInputs run={run} stage={stage} opsMap={opsMap} />}
      {(visible.length > 0 || remaining.length > 0) && (
        <section aria-labelledby={`${id}-results`} className="space-y-2">
          <h3 id={`${id}-results`} className="text-[length:var(--font-size-sm)] font-semibold">Outputs</h3>
          {visible.length > 0 && (
            <ul className="stage-fields divide-y divide-[var(--border-subtle)]">
              {visible.map(({ ref, label }) => (
                <Result key={ref} runId={run.id} refName={ref.slice(1)} label={label ?? ref.split(".")[1]}
                  record={outputs.get(ref)} outputSpec={resolveOutputSpec(ref)} onPreviewArtifact={onPreviewArtifact} />
              ))}
            </ul>
          )}
          {remaining.length > 0 && (
            <details>
              <summary className="cursor-pointer font-semibold">View all outputs</summary>
              <ul className="stage-fields mt-2 divide-y divide-[var(--border-subtle)]">
                {remaining.map(record => (
                  <Result key={portRef(record)} runId={run.id} refName={portRef(record).slice(1)} label={`${record.node_id}.${record.port}`}
                    record={record} outputSpec={resolveOutputSpec(portRef(record))} onPreviewArtifact={onPreviewArtifact} />
                ))}
              </ul>
            </details>
          )}
        </section>
      )}
    </div>
  );
}
