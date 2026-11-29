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
          fields:[{ref:"$processor.text", node_id:"processor", name:"text", label:"Message", type:"str", source:"required", nullable:false, required:true, default:null}]}}
        onApproved={onApproved}
      />,
    );

    expect(screen.getByText("Stage inputs")).toBeDefined();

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
});
