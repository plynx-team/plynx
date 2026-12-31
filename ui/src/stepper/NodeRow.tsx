import type {
  NodeRunState,
  NodeSpec,
  NodeStatus,
  OpEntry,
} from "../api/types.gen";
import type { NodeDiff } from "../graph/runDiff";
import { RowActionMenu, type MenuAction } from "../components/ActionMenu";
import { ResetDraftBadges } from "../components/ResetParameters";
import { FeatherIcon } from "../components/FeatherIcon";
import { OperationProgress } from "../components/OperationProgress";
import { getCacheHint, getStatusHint } from "../graph/types";

export function nodeStatusBadgeClasses(status: NodeStatus): string {
  return `status-badge ${status}`;
}

export interface NodeRowProps {
  nodeId: string;
  nodeState?: NodeRunState;
  spec?: NodeSpec;
  opEntry?: OpEntry;
  nodeDiff?: NodeDiff;
  isSelected?: boolean;
  validatorStageId?: string;
  menuActions?: MenuAction[];
  onSelect?: (nodeId: string) => void;
}

export function NodeRow({
  nodeId,
  nodeState,
  spec,
  opEntry,
  nodeDiff,
  isSelected = false,
  validatorStageId,
  onSelect,
  menuActions,
}: NodeRowProps) {
  const isNotInRun = nodeDiff?.status === "not_in_run";
  const isNewInRun = nodeDiff?.status === "new_in_run";
  const isAddedByAgent = nodeState && Boolean(spec?.meta?.injected_by);
  const isSuperseded = nodeState && Boolean(spec?.meta?.superseded_by);
  const status = nodeState?.status;
  const title = spec?.title || opEntry?.title || spec?.op || nodeId;


  const Row = onSelect ? "button" : "div";
  const row = (
    <Row
      type={onSelect ? "button" : undefined}
      onClick={onSelect ? () => onSelect(nodeId) : undefined}
      data-testid={validatorStageId ? `stage-validator-row-${validatorStageId}` : undefined}
      className={`list-row !block w-full text-left ${validatorStageId && ["RUNNING", "BUILDING_ENVIRONMENT"].some(value => value === status) ? "stage-validator-running" : ""} ${isSelected ? "selected" : ""} ${
        isNotInRun ? "opacity-60" : ""
      }`}
    >
      <span className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex items-center gap-2">
          <FeatherIcon
            name={validatorStageId ? "shield" : isNotInRun ? "slash" : "cpu"}
            size={13}
            style={{
              color: isNotInRun
                ? "var(--color-status-failed)"
                : "var(--color-primary)",
            }}
          />
          <span
            className={`font-mono text-xs font-bold ${
              isNotInRun ? "line-through text-[var(--text-tertiary)]" : ""
            }`}
          >
            {nodeId}
          </span>
          {title !== nodeId && (
            <span
              className={`text-xs font-medium ${
                isNotInRun ? "line-through" : ""
              }`}
              style={{ color: "var(--text-secondary)" }}
            >
              &bull; {title}
            </span>
          )}
          {isAddedByAgent ? (
            <span
              data-testid={`badge-added-by-agent-${nodeId}`}
              className="status-badge !border-[var(--color-diff-added)] !text-[var(--color-diff-added)] !text-[10px] !px-1.5 !py-0"
              title={`Injected by ${spec?.meta?.injected_by}`}
            >
              ADDED BY AGENT
            </span>
          ) : (
            isNewInRun && (
              <span className="status-badge !border-[var(--color-diff-added)] !text-[var(--color-diff-added)] !text-[10px] !px-1.5 !py-0">
                NEW
              </span>
            )
          )}
          {isSuperseded && (
            <span
              data-testid={`badge-superseded-${nodeId}`}
              className="status-badge CREATED !text-[10px] !px-1.5 !py-0"
            >
              SUPERSEDED
            </span>
          )}
          {opEntry?.side_effects === "write" && (
            <span
              data-testid={`stepper-badge-write-${nodeId}`}
              className="status-badge !text-[10px] !px-1.5 !py-0 inline-flex items-center gap-1 cursor-help"
              style={{
                borderColor: "var(--color-warning)",
                color: "var(--color-warning)",
              }}
              title="External write side effects (side_effects='write')"
            >
              <FeatherIcon name="upload-cloud" size={10} />
              <span>EXTERNAL WRITE</span>
            </span>
          )}
          {nodeState?.cache_hit && (
            <span
              data-testid="cache-hit-badge"
              className="status-badge READY !text-[10px] !px-1.5 !py-0 cursor-help"
              title={getCacheHint(nodeState)}
            >
              cache hit
            </span>
          )}
          {nodeState?.warnings && nodeState.warnings.length > 0 && (
            <span
              data-testid={`node-warnings-badge-${nodeId}`}
              className="status-badge !text-[10px] !px-1.5 !py-0 inline-flex items-center gap-1 cursor-help"
              style={{
                borderColor: "var(--color-warning)",
                color: "var(--color-warning)",
              }}
              title={nodeState.warnings.join("\n")}
            >
              <FeatherIcon name="alert-triangle" size={10} />
              <span>
                {nodeState.warnings.length}{" "}
                {nodeState.warnings.length === 1 ? "warning" : "warnings"}
              </span>
            </span>
          )}
          {nodeState && <ResetDraftBadges nodeId={nodeId} />}
        </span>

        {(nodeState || isNotInRun) && <span className="flex items-center gap-3">
          {isNotInRun ? (
            <span
              className="status-badge NOT_IN_RUN cursor-help"
              title={getStatusHint(status, true, nodeState?.error)}
            >
              NOT IN RUN
            </span>
          ) : (
            <span
              className={`${nodeStatusBadgeClasses(status ?? "PENDING")} cursor-help`}
              title={getStatusHint(status, false, nodeState?.error)}
            >
              {status ?? "PENDING"}
            </span>
          )}
        </span>}
      </span>
      <OperationProgress nodeState={nodeState} variant="stepper" />
    </Row>
  );
  return menuActions?.length ? (
    <RowActionMenu label={`Operation ${nodeId}`} buttonLabel={`Actions for operation ${nodeId}`}
      actions={menuActions} className="flex min-w-0 items-center gap-1">
      {row}
    </RowActionMenu>
  ) : row;
}
