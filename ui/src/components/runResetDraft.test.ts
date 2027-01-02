import { describe, expect, it } from "vitest";
import type { ResetPlan, RunState, StageGateState } from "../api/types.gen";
import { previewRunState } from "./runResetDraft";

const gate = (stage_id: string, status: StageGateState["status"]): StageGateState => ({
  stage_id, status, kind: "input", occurrence_id: stage_id, fields: [], created_at: 1,
});

describe("previewRunState", () => {
  it("hides an answered input form only when the plan lists fields for it", () => {
    const run = {
      nodes: {},
      checkpoints: [],
      stage_gates: {
        kept: gate("kept", "APPROVED"),
        reopened: gate("reopened", "APPROVED"),
        open: gate("open", "WAITING"),
      },
    } as unknown as RunState;
    const plan = {
      stage_approvals: [],
      stage_input_fields: { reopened: [], open: [] },
    } as unknown as ResetPlan;

    const preview = previewRunState(run, new Set(["node"]), plan);

    expect(Object.keys(preview.stage_gates ?? {})).toEqual(["kept", "open"]);
  });
});
