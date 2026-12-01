import { useId } from "react";
import type { RecordedPort, RunState } from "../api/types.gen";
import { buildOutputPreviewTarget, type ArtifactPreviewTarget } from "../graph/NodeInspector";
import { describeRecordedPort } from "../graph/recordedPorts";
import { detectPreviewKind } from "../previewers/ArtifactPreviewDialog";
import { StageTextExcerpt, excerpt } from "./StageTextExcerpt";
import { SubmittedStageInputs, displayValue } from "./SubmittedStageInputs";
import { stageActionId } from "./runStages";
import { CheckpointCard } from "../stepper/CheckpointCard";
import { StageApprovalCard } from "../stepper/StageApprovalCard";
import type { RunStage } from "./runStages";

interface StageRunContentProps {
  run: RunState;
  stage: RunStage;
  onApproved?: (stageId: string) => void;
  onCheckpointAnswered?: () => void;
  onPreviewArtifact?: (target: ArtifactPreviewTarget) => void;
}

const portRef = (record: RecordedPort) => `$${record.node_id}.${record.port}`;
function recordedValue(record?: RecordedPort) {
  const value = record?.value;
  if (record?.status !== "submitted" && value && typeof value === "object" && "kind" in value) {
    if (value.kind === "scalar" && "value" in value) return value.value;
    if (value.kind === "file" && "path" in value) return value.path;
    if (value.kind === "file" && "filename" in value) return value.filename;
    if (value.kind === "directory" && "path" in value) return value.path;
  }
  return value;
}

function Result({ runId, label, refName, record, onPreviewArtifact }: {
  runId: string;
  label: string;
  refName: string;
  record?: RecordedPort;
  onPreviewArtifact?: StageRunContentProps["onPreviewArtifact"];
}) {
  const value = record?.value;
  const manifest = value && typeof value === "object" ? value : {};
  const kind = "kind" in manifest ? manifest.kind : undefined;
  const media = "media" in manifest && typeof manifest.media === "string" ? manifest.media : undefined;
  const filename = "filename" in manifest && typeof manifest.filename === "string" ? manifest.filename : undefined;
  const target = record?.status === "produced" ? {
    ...buildOutputPreviewTarget(runId, record.node_id, { name: record.port, type: kind === "file" ? "file" : "json", media }),
    title: label,
  } : undefined;
  if (target && filename) target.filename = filename;
  const preview = kind === "file" ? detectPreviewKind(media, filename) : undefined;
  const textFile = media?.startsWith("text/") || preview === "json" || /\.(txt|md|csv|tsv|log)$/i.test(filename ?? "");
  return (
    <li className="space-y-1 [overflow-wrap:anywhere]">
      <div className="flex flex-wrap items-baseline gap-x-2">
        <strong>{label}</strong>
        {label !== refName && <code className="text-[var(--text-secondary)]">{refName}</code>}
      </div>
      {target ? (
        <>
          {(kind === "scalar" || filename) && (
            <p className="whitespace-pre-wrap font-mono">{filename ?? excerpt(displayValue(recordedValue(record)))}</p>
          )}
          {preview === "image" && <img loading="lazy" className="max-h-40 max-w-full object-contain" src={target.url} alt={label} />}
          {preview === "audio" && <audio controls preload="none" className="h-9 max-w-full" src={target.url} aria-label={label} />}
          {kind === "file" && textFile && ("size_bytes" in manifest && manifest.size_bytes === 0 ? <p>Empty text</p> : <StageTextExcerpt key={target.url} url={target.url} />)}
          <div className="flex flex-wrap gap-2">
            {onPreviewArtifact && <button className="control-button" type="button" onClick={() => onPreviewArtifact(target)} aria-label={`Preview ${label}`}>Preview</button>}
            <a className="control-button" href={target.url} download={target.filename} aria-label={`Download ${label}`}>
              {kind === "directory" ? "Download manifest" : "Download"}
            </a>
          </div>
        </>
      ) : <p className="text-[var(--text-secondary)]">{describeRecordedPort(record)}</p>}
    </li>
  );
}

export function StageRunContent({ run, stage, onApproved, onCheckpointAnswered, onPreviewArtifact }: StageRunContentProps) {
  const id = useId();
  const stageNodeIds = new Set(stage.nodes.map(node => node.id));
  const stageRecords = (run.recorded_ports ?? []).filter(record => stageNodeIds.has(record.node_id) || record.node_id === stage.validator?.id);
  const outputs = new Map(stageRecords.filter(record => record.direction === "output").map(record => [portRef(record), record]));
  const featured = stage.definition?.outputs ?? [];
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
    <div className="space-y-4 text-xs" data-testid={`stage-run-content-${stage.id}`}>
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
      ) : <SubmittedStageInputs run={run} stage={stage} />}
      {(visible.length > 0 || remaining.length > 0) && (
        <section aria-labelledby={`${id}-results`} className="space-y-2">
          <h3 id={`${id}-results`} className="text-sm font-semibold">Outputs</h3>
          {visible.length > 0 && (
            <ul className="space-y-3">
              {visible.map(({ ref, label }) => (
                <Result key={ref} runId={run.id} refName={ref.slice(1)} label={label ?? ref.split(".")[1]}
                  record={outputs.get(ref)} onPreviewArtifact={onPreviewArtifact} />
              ))}
            </ul>
          )}
          {remaining.length > 0 && (
            <details>
              <summary className="cursor-pointer font-semibold">View all outputs</summary>
              <ul className="mt-2 space-y-3">
                {remaining.map(record => (
                  <Result key={portRef(record)} runId={run.id} refName={portRef(record).slice(1)} label={`${record.node_id}.${record.port}`}
                    record={record} onPreviewArtifact={onPreviewArtifact} />
                ))}
              </ul>
            </details>
          )}
        </section>
      )}
    </div>
  );
}
