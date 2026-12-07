import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, fireEvent, waitFor, cleanup } from "@testing-library/react";
import { StageApprovalCard } from "./StageApprovalCard";
import * as client from "../api/client";
import type { StageGateState } from "../api/types.gen";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mockWaitingGate: StageGateState = {
  stage_id: "s1_ingest",
  occurrence_id: "approval-id",
  fields: [],
  kind: "approval",
  status: "WAITING",
  created_at: 1700000000,
};

describe("StageApprovalCard component (Task 6.6)", () => {
  beforeEach(() => {
    vi.spyOn(client, "approveStage").mockResolvedValue(undefined);
  });

  it("renders stage title, info, and Approve & Continue button", () => {
    render(
      <StageApprovalCard
        runId="run-777"
        stageId="s1_ingest"
        stageTitle="1. Ingest"
        gateState={mockWaitingGate}
      />,
    );

    expect(screen.getByText("Stage Gate: Approval Required")).toBeDefined();
    expect(screen.getByText(/1. Ingest/)).toBeDefined();
    expect(
      screen.getByRole("button", { name: "Approve & Continue" }),
    ).toBeDefined();
  });

  it("submits approval when Approve & Continue button is clicked", async () => {
    const onApproved = vi.fn();
    render(
      <StageApprovalCard
        runId="run-777"
        stageId="s1_ingest"
        stageTitle="1. Ingest"
        gateState={mockWaitingGate}
        onApproved={onApproved}
      />,
    );

    const btn = screen.getByRole("button", { name: "Approve & Continue" });
    fireEvent.click(btn);

    await waitFor(() => {
      expect(client.approveStage).toHaveBeenCalledWith("run-777", "s1_ingest", "approval-id");
      expect(onApproved).toHaveBeenCalledWith("s1_ingest");
    });
  });

  it("disappears (renders null) when gate is already APPROVED", () => {
    const approvedGate: StageGateState = {
      ...mockWaitingGate,
      status: "APPROVED",
      decided_at: 1700000010,
    };

    const { container } = render(
      <StageApprovalCard
        runId="run-777"
        stageId="s1_ingest"
        gateState={approvedGate}
      />,
    );

    expect(container.firstChild).toBeNull();
  });

  it("displays error banner if approveStage fails", async () => {
    vi.spyOn(client, "approveStage").mockRejectedValue(
      new Error("Gate already decided"),
    );

    render(
      <StageApprovalCard
        runId="run-777"
        stageId="s1_ingest"
        gateState={mockWaitingGate}
      />,
    );

    const btn = screen.getByRole("button", { name: "Approve & Continue" });
    fireEvent.click(btn);

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain(
        "Gate already decided",
      );
    });
  });

  it("renders stage inputs form when missing required inputs exist and submits them", async () => {
    vi.spyOn(client, "submitStageInputs").mockResolvedValue(undefined);
    const onApproved = vi.fn();

    render(
      <StageApprovalCard
        runId="run-999"
        stageId="stage2"
        stageTitle="2. Transform"
        gateState={{stage_id:"stage2", occurrence_id:"input-id", kind:"input", status:"WAITING", created_at:100,
          fields:[{ref:"$processor.text", node_id:"processor", name:"text", label:"Message", type:"str", source:"required", nullable:false, required:true, default:null, has_preset:false, preset:null}]}}
        onApproved={onApproved}
      />,
    );

    expect(screen.getByText("Inputs")).toBeDefined();

    const submitBtn = screen.getByRole("button", { name: "Start stage" });

    // Clicking submit with empty required input shows validation error
    fireEvent.click(submitBtn);
    expect(screen.getByText("Message is required")).toBeDefined();
    expect(client.approveStage).not.toHaveBeenCalled();

    // Fill in the input
    const inputEl = screen.getByPlaceholderText("Enter value...");
    fireEvent.change(inputEl, { target: { value: "hello world" } });

    // Submit now
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.submitStageInputs).toHaveBeenCalledWith("run-999", "stage2", "input-id", {
        "processor.text": "hello world",
      });
      expect(onApproved).toHaveBeenCalledWith("stage2");
    });
  });

  it("applies existing > preset > default precedence at later stage input gates", async () => {
    vi.spyOn(client, "submitStageInputs").mockResolvedValue(undefined);
    const onApproved = vi.fn();

    render(
      <StageApprovalCard
        runId="run-preset-gate"
        stageId="stage2"
        stageTitle="2. Arrange"
        runInputs={{ "midi.tempo_bpm": 96 }}
        gateState={{
          stage_id: "stage2",
          occurrence_id: "gate-2",
          kind: "input",
          status: "WAITING",
          created_at: 200,
          fields: [
            {
              ref: "$midi.midi",
              node_id: "midi",
              name: "midi",
              label: "MIDI File",
              type: "file",
              source: "declared",
              nullable: false,
              required: true,
              default: null,
              has_preset: true,
              preset: "examples/samples/bwv_846_prelude_c_major.mid",
            },
            {
              ref: "$midi.tempo_bpm",
              node_id: "midi",
              name: "tempo_bpm",
              label: "Tempo",
              type: "float",
              source: "declared",
              nullable: false,
              required: false,
              default: 120,
              has_preset: true,
              preset: 84,
            },
            {
              ref: "$midi.gain_db",
              node_id: "midi",
              name: "gain_db",
              label: "Gain",
              type: "float",
              source: "declared",
              nullable: false,
              required: false,
              default: -3,
              has_preset: true,
              preset: 0,
            },
          ],
        }}
        onApproved={onApproved}
      />,
    );

    expect((screen.getByTestId("port-input-midi") as HTMLInputElement).value).toBe(
      "examples/samples/bwv_846_prelude_c_major.mid",
    );
    // existing launch override (96) wins over preset (84) and default (120)
    expect((screen.getByTestId("port-input-tempo_bpm") as HTMLInputElement).value).toBe("96");
    // falsy preset (0) wins over default (-3)
    expect((screen.getByTestId("port-input-gain_db") as HTMLInputElement).value).toBe("0");

    fireEvent.click(screen.getByRole("button", { name: "Start stage" }));
    await waitFor(() => {
      expect(client.submitStageInputs).toHaveBeenCalledWith(
        "run-preset-gate",
        "stage2",
        "gate-2",
        {},
      );
      expect(onApproved).toHaveBeenCalledWith("stage2");
    });
  });
});
