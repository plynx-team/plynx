import { useEffect, useState } from "react";
import {
  createRun,
  fetchWorkflow,
  fetchStageFields,
} from "../api/client";
import type {
  Workflow,
  WorkflowDocument,
  StageFields,
  WorkflowLayout,
} from "../api/types.gen";

import { useRouter } from "../router/Router";
import { ControlButton, ControlPanel, ControlSeparator } from "./ControlPanel";
import { FeatherIcon } from "./FeatherIcon";
import { StageInputForm } from "./StageInputForm";

export interface RunInputsFormProps {
  workflowPath: string;
  asModal?: boolean;
  onClose?: () => void;
  onRunStarted?: (runId: string) => void;
  inMemoryWorkflow?: Workflow | null;
  inMemoryLayout?: WorkflowLayout | null;
}

export function RunInputsForm({
  workflowPath,
  asModal = false,
  onClose,
  onRunStarted,
  inMemoryWorkflow,
  inMemoryLayout,
}: RunInputsFormProps) {
  const { navigate } = useRouter();
  const [workflowDoc, setWorkflowDoc] = useState<WorkflowDocument | null>(null);
  const [stage, setStage] = useState<StageFields>();
  const [occurrenceId, setOccurrenceId] = useState("");
  const [noCache, setNoCache] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    setLoading(true);
    setError("");
    Promise.all([
      inMemoryWorkflow ? {workflow: inMemoryWorkflow, layout: inMemoryLayout} : fetchWorkflow(workflowPath),
      fetchStageFields(workflowPath, inMemoryWorkflow),
    ]).then(([doc, stages]) => {
      if (active) {
        setWorkflowDoc(doc);
        setStage(stages[0]);
        setOccurrenceId(crypto.randomUUID());
      }
    }).catch((err: Error) => { if (active) setError(err.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [workflowPath, inMemoryWorkflow, inMemoryLayout]);

  async function startRun(inputs: Record<string, unknown>) {
    const res = await createRun({
      workflow_path: workflowPath,
      workflow: inMemoryWorkflow ?? undefined,
      layout: inMemoryLayout ?? undefined,
      input_review_mode: "review",
      reviewed_stage: stage?.stage_id,
      occurrence_id: stage ? occurrenceId : undefined,
      inputs,
      no_cache: noCache,
    });
    if (onRunStarted) onRunStarted(res.run_id);
    else navigate(`/runs/${res.run_id}`);
  }

  const formBody = (
    <div className="p-4 space-y-4">
      <div
        className="PropertiesBoxContent flex items-start justify-between gap-4 p-3"
      >
        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-base font-bold">
              {workflowDoc?.workflow.name || workflowPath}
            </h1>
            {inMemoryWorkflow && (
              <span
                data-testid="badge-unsaved-draft"
                className="status-badge NOT_IN_RUN !text-[9px]"
                title="Running in-memory draft from editor"
              >
                Unsaved Draft
              </span>
            )}
          </div>
          {workflowDoc?.workflow.description && (
            <p
              className="mt-0.5 text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              {workflowDoc.workflow.description}
            </p>
          )}
          <p
            className="mt-1 font-mono text-xs"
            style={{ color: "var(--text-tertiary)" }}
          >
            Path: {workflowPath}
          </p>
        </div>
        {!asModal && (
          <ControlButton
            icon="grid"
            text="Edit Graph"
            onClick={() => navigate(`/editor/${workflowPath}`)}
          />
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="rounded p-2.5 text-xs"
          style={{
            border: "1px solid var(--color-error)",
            backgroundColor: "rgba(244, 67, 54, 0.15)",
            color: "#ff8a80",
          }}
        >
          {error}
        </div>
      )}

      {loading ? (
        <div
          className="PropertiesBoxContent p-6 text-center text-sm"
          style={{ color: "var(--text-secondary)" }}
        >
          Loading workflow inputs...
        </div>
      ) : (
        !error && <div className="PropertiesBoxContent space-y-3">
          <h2>{stage && (workflowDoc?.workflow.stages?.[stage.stage_id]?.title || stage.stage_id)}</h2>
          {!stage?.inputs.length && <p>No unbound input parameters required</p>}
          <StageInputForm fields={stage?.inputs ?? []} action="Start Run" onSubmit={startRun}>
            <label className="flex items-center gap-2 text-xs cursor-pointer">
              <input
                type="checkbox"
                checked={noCache}
                onChange={(e) => setNoCache(e.target.checked)}
                className="h-3.5 w-3.5"
              />
              <span>
                Force re-run (disable cache lookup: <code>--no-cache</code>)
              </span>
            </label>

            <div className="flex items-center gap-2">
              <ControlButton
                icon="x"
                text="Cancel"
                onClick={() => {
                  if (onClose) {
                    onClose();
                  } else {
                    navigate("/workflows");
                  }
                }}
              />
            </div>
          </StageInputForm>
        </div>
      )}
    </div>
  );

  if (asModal) {
    return (
      <div
        role="dialog"
        aria-modal="true"
        data-testid="run-inputs-modal"
        className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
      >
        <div className="PreviewDialogWindow max-h-[90vh] w-full max-w-2xl overflow-y-auto">
          <div
            className="flex items-center justify-between px-4 py-2.5"
            style={{
              backgroundColor: "var(--bg-header)",
              borderBottom: "1px solid var(--border-subtle)",
            }}
          >
            <div className="flex items-center gap-2">
              <FeatherIcon
                name="play"
                size={14}
                style={{ color: "var(--color-primary)" }}
              />
              <span className="text-sm font-bold">Run Workflow</span>
            </div>
            {onClose && (
              <button
                type="button"
                aria-label="Close run modal"
                data-testid="btn-close-run-modal"
                onClick={onClose}
                className="p-1"
                style={{ color: "var(--text-secondary)" }}
              >
                <FeatherIcon name="x" size={16} />
              </button>
            )}
          </div>
          {formBody}
        </div>
      </div>
    );
  }

  return (
    <div className="ListPage">
      <ControlPanel>
        <ControlButton
          icon="arrow-left"
          text="Workflows"
          onClick={() => navigate("/workflows")}
        />
        <ControlSeparator />
        <ControlButton
          icon="grid"
          text="Edit Graph"
          onClick={() => navigate(`/editor/${workflowPath}`)}
        />
      </ControlPanel>
      <div className="flex-1 overflow-y-auto">{formBody}</div>
    </div>
  );
}
