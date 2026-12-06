import { useState } from "react";
import type { RecordedPort, StagePortRef } from "../api/types.gen";
import { FeatherIcon } from "../components/FeatherIcon";

type Direction = RecordedPort["direction"];

export interface StageFieldActions {
  onToggleStagePort?: (nodeId: string, portName: string, direction: Direction, defaultLabel?: string) => void;
  onUpdateStageFieldLabel?: (stageId: string, direction: Direction, ref: string, label: string) => void;
}

export function StagePinButton({ port, direction, pinned, disabledReason, onClick }: {
  port: string;
  direction: Direction;
  pinned: boolean;
  disabledReason?: string;
  onClick: () => void;
}) {
  const action = direction === "input" ? "Expose" : "Feature";
  const label = pinned ? `Remove ${port} from stage ${direction}s` : `${action} ${port} in stage ${direction}s`;
  return (
    <button type="button" className="stage-pin" title={disabledReason ?? label}
      data-testid={`inspector-star-${direction}-${port}`} aria-label={label}
      aria-pressed={pinned} disabled={Boolean(disabledReason)} onClick={onClick}>
      <FeatherIcon name="star" size={13} fill={pinned ? "currentColor" : "none"} />
    </button>
  );
}

export function StageFieldLabel({ field, direction, stageId, onUpdateStageFieldLabel }: {
  field: StagePortRef;
  direction: Direction;
  stageId: string;
} & Pick<StageFieldActions, "onUpdateStageFieldLabel">) {
  const [draft, setDraft] = useState<string | null>(null);
  const port = field.ref.slice(field.ref.indexOf(".") + 1);
  return (
    <input type="text" className="min-w-0 w-full px-1.5 py-1 text-xs"
      data-testid={`inspector-stage-${direction}-label-${port}`}
      aria-label={`Stage ${direction} label for ${field.ref}`} placeholder={port}
      value={draft ?? field.label ?? ""} readOnly={!onUpdateStageFieldLabel}
      onChange={event => {
        setDraft(event.target.value);
        onUpdateStageFieldLabel?.(stageId, direction, field.ref, event.target.value);
      }}
      onBlur={() => setDraft(null)}
    />
  );
}
