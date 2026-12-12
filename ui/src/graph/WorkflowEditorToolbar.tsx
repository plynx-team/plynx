import type { ReactNode } from "react";
import type { Workflow } from "../api/types.gen";
import {
  ToolbarButton,
  ControlPanel,
  ControlSeparator,
} from "../components/ControlPanel";
import { FeatherIcon } from "../components/FeatherIcon";
import type { RunLayoutMode } from "./layout";
import type { EditorViewMode } from "./WorkflowEditor";

export interface WorkflowEditorToolbarProps {
  viewMode: EditorViewMode;
  onToggleViewMode: (mode: EditorViewMode) => void;
  workflow: Workflow | null;
  workflowPath: string;
  operationAction?: ReactNode;
  saving: boolean;
  isDirty: boolean;
  isInspectingRun: boolean;
  lastSavedAt: number | null;
  canUndo: boolean;
  canRedo: boolean;
  selectedNodeId?: string;
  selectedStageId?: string;
  selectedEdgeId?: string;
  stageCount: number;
  onSave: () => void;
  onUndo: () => void;
  onRedo: () => void;
  onRunClick: () => void;
  onAutoLayout: () => void;
  onOpenAddStage: () => void;
  onDuplicateNode: () => void;
  onDeleteNode: () => void;
  onDeleteStage: (stageId: string) => void;
  onDeleteEdge: () => void;
  runLayoutMode?: RunLayoutMode;
  onChangeRunLayoutMode?: (mode: RunLayoutMode) => void;
}

export function WorkflowEditorToolbar({
  viewMode,
  onToggleViewMode,
  workflow,
  workflowPath,
  operationAction,
  saving,
  isDirty,
  isInspectingRun,
  lastSavedAt,
  canUndo,
  canRedo,
  selectedNodeId,
  selectedStageId,
  selectedEdgeId,
  stageCount,
  onSave,
  onUndo,
  onRedo,
  onRunClick,
  onAutoLayout,
  onOpenAddStage,
  onDuplicateNode,
  onDeleteNode,
  onDeleteStage,
  onDeleteEdge,
  runLayoutMode = "relayout",
  onChangeRunLayoutMode,
}: WorkflowEditorToolbarProps) {
  const canEdit = Boolean(workflow) && !isInspectingRun;
  const canEditNode = canEdit && Boolean(selectedNodeId && workflow?.nodes?.[selectedNodeId]);
  return (
    <ControlPanel label="Workflow actions">
      <div className="control-toggle" role="tablist" aria-label="Workflow view mode">
        <button
          type="button"
          role="tab"
          aria-selected={viewMode === "stepper"}
          onClick={() => onToggleViewMode("stepper")}
          className={`control-button first ${
            viewMode === "stepper" ? "selected" : ""
          }`}
        >
          <FeatherIcon name="sliders" size={14} />
          <span className="control-button-text">Stepper</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={viewMode === "graph"}
          onClick={() => onToggleViewMode("graph")}
          className={`control-button last ${
            viewMode === "graph" ? "selected" : ""
          }`}
        >
          <FeatherIcon name="grid" size={14} />
          <span className="control-button-text">Graph</span>
        </button>
      </div>

      <ControlSeparator />

      <ToolbarButton
        icon="save"
        text="Save"
        data-testid="btn-save-workflow"
        variant={isDirty ? "primary" : "default"}
        available={canEdit && !saving}
        onClick={onSave}
      />

      <ToolbarButton
        icon="rotate-ccw"
        text="Undo"
        data-testid="btn-undo"
        available={canUndo}
        onClick={onUndo}
        title="Undo (Ctrl+Z / ⌘Z)"
      />

      <ToolbarButton
        icon="rotate-cw"
        text="Redo"
        data-testid="btn-redo"
        available={canRedo}
        onClick={onRedo}
        title="Redo (Ctrl+Shift+Z / ⌘⇧Z)"
      />

      <ToolbarButton
        icon="play"
        text="Run Workflow"
        data-testid="btn-run-workflow"
        variant="primary"
        available={Boolean(workflow)}
        onClick={onRunClick}
      />

      <ToolbarButton
        icon="layout"
        text="Auto Layout"
        data-testid="btn-auto-layout"
        available={canEdit}
        onClick={onAutoLayout}
      />

      <ToolbarButton
        icon="layers"
        text="+ Stage"
        data-testid="btn-add-stage"
        available={canEdit}
        onClick={onOpenAddStage}
      />

      {operationAction}

      <ToolbarButton
        icon="copy"
        text="Duplicate Node"
        data-testid="btn-duplicate-node"
        available={canEditNode}
        onClick={onDuplicateNode}
      />

      <ToolbarButton
        icon="trash-2"
        text="Delete Node"
        data-testid="btn-delete-node"
        variant="danger"
        available={canEditNode}
        onClick={onDeleteNode}
      />

      {selectedStageId && (
        <ToolbarButton
          icon="trash-2"
          text="Delete Stage"
          data-testid="btn-delete-stage-toolbar"
          variant="danger"
          available={canEdit && stageCount > 1}
          onClick={() => onDeleteStage(selectedStageId)}
        />
      )}

      {selectedEdgeId && (
        <ToolbarButton
          icon="scissors"
          text="Disconnect Edge"
          data-testid="btn-delete-edge"
          available={canEdit}
          onClick={onDeleteEdge}
        />
      )}

      {isInspectingRun && viewMode === "graph" && onChangeRunLayoutMode && (
        <>
          <ControlSeparator />
          <div
            data-testid="run-layout-mode-toggle"
            className="control-toggle"
            role="group"
            aria-label="Run DAG layout mode"
          >
            <button
              type="button"
              data-testid="layout-mode-original"
              aria-pressed={runLayoutMode === "original"}
              onClick={() => onChangeRunLayoutMode("original")}
              className={`control-button first ${
                runLayoutMode === "original" ? "selected" : ""
              }`}
              title="Original layout: lock baseline nodes to layout.snapshot.json and auto-place added nodes between upstream and downstream"
            >
              <FeatherIcon name="anchor" size={13} />
              <span className="control-button-text">Original</span>
            </button>
            <button
              type="button"
              data-testid="layout-mode-relayout"
              aria-pressed={runLayoutMode === "relayout"}
              onClick={() => onChangeRunLayoutMode("relayout")}
              className={`control-button last ${
                runLayoutMode === "relayout" ? "selected" : ""
              }`}
              title="Re-layout full run DAG with client-side Dagre auto-layout"
            >
              <FeatherIcon name="shuffle" size={13} />
              <span className="control-button-text">Re-Layout</span>
            </button>
          </div>
        </>
      )}

      <div className="ml-auto flex items-center gap-2.5 pr-2 text-xs">
        <span
          className="font-mono truncate max-w-[260px]"
          style={{ color: "var(--text-secondary)" }}
          title={workflowPath}
        >
          {workflow?.name || workflowPath}
        </span>
        {isDirty ? (
          <span
            data-testid="dirty-indicator"
            className="status-badge WAITING"
          >
            Unsaved changes
          </span>
        ) : lastSavedAt ? (
          <span data-testid="save-status" className="status-badge READY">
            Saved
          </span>
        ) : null}
      </div>
    </ControlPanel>
  );
}
