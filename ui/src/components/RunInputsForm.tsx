import { useEffect, useId, useState } from "react";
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
import {
  RUN_MODAL_BOUNDS_STORAGE_KEY,
  useModalDismiss,
  useResizableModal,
} from "../utils/resizable";
import { ControlButton, ControlPanel, ControlSeparator } from "./ControlPanel";
import { FeatherIcon } from "./FeatherIcon";
import { MAX_RUN_TITLE_LENGTH } from "./RunTitle";
import { StageInputForm } from "./StageInputForm";

export interface RunInputsFormProps {
  workflowPath: string;
  asModal?: boolean;
  onClose?: () => void;
  onRunStarted?: (runId: string, title?: string | null) => void;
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
  const formId = useId();
  const [workflowDoc, setWorkflowDoc] = useState<WorkflowDocument | null>(null);
  const [stage, setStage] = useState<StageFields>();
  const [occurrenceId, setOccurrenceId] = useState("");
  const [noCache, setNoCache] = useState(false);
  const [title, setTitle] = useState("");
  const [formDirty, setFormDirty] = useState(false);
  const [formBusy, setFormBusy] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const isDirty = formDirty || noCache || title !== "";
  const isBusy = formBusy || submitting;
  const { onBackdropPointerDownCapture, onBackdropClick } = useModalDismiss({
    isOpen: asModal,
    canDismiss: asModal && Boolean(onClose) && !isDirty && !isBusy,
    onClose,
  });

  const {
    maximized,
    windowRef,
    windowStyle,
    toggleMaximized,
    startResize,
    resetBounds,
  } = useResizableModal({
    storageKey: RUN_MODAL_BOUNDS_STORAGE_KEY,
    fallbackWidth: 672,
    fallbackHeight: 520,
  });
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
    setSubmitting(true);
    try {
      const res = await createRun({
        workflow_path: workflowPath,
        title: title || undefined,
        workflow: inMemoryWorkflow ?? undefined,
        layout: inMemoryLayout ?? undefined,
        input_review_mode: "review",
        reviewed_stage: stage?.stage_id,
        occurrence_id: stage ? occurrenceId : undefined,
        inputs,
        no_cache: noCache,
      });
      if (onRunStarted) onRunStarted(res.run_id, title.trim() || null);
      else navigate(`/runs/${res.run_id}`);
    } finally {
      setSubmitting(false);
    }
  }

  const formBody = (
    <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4" data-testid="run-inputs-body">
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
                className="status-badge !text-[9px]"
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
            backgroundColor: "var(--bg-error-subtle)",
            color: "var(--color-status-failed)",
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
          <StageInputForm
            formId={formId}
            fields={stage?.inputs ?? []}
            occurrenceId={occurrenceId || undefined}
            onSubmit={startRun}
            onDirtyChange={setFormDirty}
            onBusyChange={setFormBusy}
          />
        </div>
      )}
    </div>
  );

  const formFooter = !loading && !error && (
    <footer className="shrink-0 space-y-2 border-t border-[var(--border-subtle)] bg-[var(--bg-panel)] px-4 py-3">
      <label className="flex items-center gap-2 text-xs">
        <span>Run title</span>
        <input
          form={formId}
          type="text"
          className="h-7 min-w-0 flex-1 px-2 text-xs"
          placeholder="Optional (defaults to run ID)"
          maxLength={MAX_RUN_TITLE_LENGTH}
          value={title}
          onChange={(event) => setTitle(event.target.value)}
        />
      </label>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex cursor-pointer items-center gap-2 text-xs">
          <input
            type="checkbox"
            checked={noCache}
            onChange={(event) => setNoCache(event.target.checked)}
            className="h-3.5 w-3.5 shrink-0"
          />
          <span>
            Force re-run (disable cache lookup: <code>--no-cache</code>)
          </span>
        </label>
        <div className="ml-auto flex items-center gap-2">
          <ControlButton
            icon="x"
            text="Cancel"
            onClick={onClose ?? (() => navigate("/workflows"))}
          />
          <button type="submit" form={formId} className="control-button primary" disabled={isBusy}>
            Start Run
          </button>
        </div>
      </div>
    </footer>
  );

  if (asModal) {
    return (
      <div
        role="dialog"
        aria-modal="true"
        data-testid="run-inputs-modal"
        className="fixed inset-0 z-[1001] flex items-center justify-center bg-[var(--bg-overlay)] p-4"
        onPointerDownCapture={onBackdropPointerDownCapture}
        onClick={onBackdropClick}
      >
        <div
          ref={windowRef}
          data-testid="run-inputs-modal-window"
          className="PreviewDialogWindow max-h-[90vh] w-full max-w-2xl"
          style={windowStyle}
          onClick={(e) => e.stopPropagation()}
        >
          <div
            className="flex items-center justify-between px-4 py-2.5 shrink-0"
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
            <div className="flex items-center gap-1 shrink-0">
              <button
                type="button"
                onClick={toggleMaximized}
                aria-label={maximized ? "Restore dialog size" : "Maximize dialog"}
                title={maximized ? "Restore dialog size" : "Maximize dialog"}
                data-testid="btn-toggle-maximize-modal"
                className="shrink-0 p-1"
                style={{ color: "var(--text-secondary)" }}
              >
                <FeatherIcon name={maximized ? "minimize-2" : "maximize-2"} size={14} />
              </button>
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
          </div>
          {formBody}
          {formFooter}
          {!maximized && (
            <>
              <div
                data-testid="modal-resize-handle-e"
                className="modal-resize-handle-e"
                onPointerDown={(e) => startResize("e", e)}
                onDoubleClick={resetBounds}
              />
              <div
                data-testid="modal-resize-handle-s"
                className="modal-resize-handle-s"
                onPointerDown={(e) => startResize("s", e)}
                onDoubleClick={resetBounds}
              />
              <div
                data-testid="modal-resize-handle-se"
                className="modal-resize-handle-se"
                onPointerDown={(e) => startResize("se", e)}
                onDoubleClick={resetBounds}
              />
            </>
          )}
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
      {formBody}
      {formFooter}
    </div>
  );
}
