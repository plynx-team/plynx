import { createContext, useContext } from "react";
import type { Edge } from "@xyflow/react";
import type { NodePosition } from "../api/types.gen";
import { FeatherIcon } from "../components/FeatherIcon";

export type GraphMenuTarget =
  | { kind: "canvas" }
  | { kind: "node"; nodeId: string }
  | { kind: "edge"; edge: Edge }
  | { kind: "output"; nodeId: string; port: string }
  | { kind: "stage"; stageId: string };

export interface GraphMenuPlacement {
  screenPos: NodePosition;
  flowPos: NodePosition;
  stageId: string;
}

export const GraphMenuContext = createContext<"draft" | "run" | null>(null);

export function GraphMenuButton({ label, scope = "draft" }: { label: string; scope?: "draft" | "run" }) {
  if (useContext(GraphMenuContext) !== scope) return null;
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-haspopup="menu"
      data-graph-menu-trigger
      className="graph-menu-button nodrag nopan"
    >
      <FeatherIcon name="more-horizontal" size={14} />
    </button>
  );
}
