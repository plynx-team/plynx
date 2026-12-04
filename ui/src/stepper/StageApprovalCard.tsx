import { approveStage, submitStageInputs } from "../api/client";
import type { StageGateState } from "../api/types.gen";
import { StageInputForm } from "../components/StageInputForm";

export function StageApprovalCard({ runId, stageId, stageTitle, gateState, runInputs, onApproved }: {
  runId: string;
  stageId: string;
  stageTitle?: string;
  gateState: StageGateState;
  runInputs?: Record<string, unknown>;
  onApproved?: (stageId: string) => void;
}) {
  if (gateState.status === "APPROVED") return null;
  const inputGate = gateState.kind === "input";
  return <section aria-label={inputGate ? "Inputs" : "Stage approval"} data-testid={`stage-approval-card-${stageId}`}
    className={inputGate ? "space-y-2" : "PropertiesBox space-y-3 p-3"}>
    <h3 className="text-[length:var(--font-size-sm)] font-semibold">{inputGate ? "Inputs" : "Stage Gate: Approval Required"}</h3>
    {!inputGate && <p>Review results for {stageTitle || stageId}.</p>}
    <StageInputForm key={gateState.occurrence_id} occurrenceId={gateState.occurrence_id} fields={gateState.fields} existing={runInputs}
      action={inputGate ? "Start stage" : "Approve & Continue"}
      onSubmit={async inputs => {
        if (inputGate) await submitStageInputs(runId, stageId, gateState.occurrence_id, inputs);
        else await approveStage(runId, stageId, gateState.occurrence_id);
        onApproved?.(stageId);
      }} />
  </section>;
}
