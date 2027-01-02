import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { createInitialRunState } from "../api/reducer";
import type { RunState, RunStatus } from "../api/types.gen";
import { OperationReset } from "./OperationReset";
import { useRunResetDraft } from "./runResetDraft";

// jsdom has no modal dialogs.
HTMLDialogElement.prototype.showModal ??= function () { this.setAttribute("open", ""); };
HTMLDialogElement.prototype.close ??= function () { this.removeAttribute("open"); };

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const runWith = (status: RunStatus, patch: Partial<RunState> = {}): RunState => ({
  ...createInitialRunState("run"),
  status,
  nodes: { first: { node_id: "first", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] } },
  ...patch,
});

function Toolbar({ run, onResume }: { run: RunState; onResume: () => Promise<void> }) {
  const draft = useRunResetDraft(run, () => {});
  return <OperationReset run={run} nodeId="first" draft={draft} onResume={onResume} />;
}

const button = (name: string) => screen.queryByRole("button", { name });

describe("Retry and Resume Run", () => {
  it.each([
    ["FAILED", null, "Retry"],
    ["CANCELED", null, "Retry"],
    ["PENDING", null, "Resume Run"],
    ["WAITING_FOR_USER", null, "Resume Run"],
    ["WAITING_FOR_USER", 42, null],
    ["RUNNING", 42, null],
    ["SUCCESS", null, null],
  ] as const)("shows the button for a %s run with owner %s", async (status, owner_pid, label) => {
    const onResume = vi.fn().mockResolvedValue(undefined);
    render(<Toolbar run={runWith(status, { owner_pid })} onResume={onResume} />);
    for (const name of ["Retry", "Resume Run"]) {
      expect(button(name) !== null).toBe(name === label);
    }
    if (!label) return;
    fireEvent.click(button(label)!);
    await waitFor(() => expect(onResume).toHaveBeenCalledTimes(1));
  });

  it.each([
    ["FAILED", "Retry", "Save & Retry"],
    ["CANCELED", "Retry", "Save & Retry"],
    ["PENDING", "Resume Run", "Save & Resume"],
  ] as const)("saves unsaved reset edits of a %s run before %s", async (status, label, confirm) => {
    const calls: string[] = [];
    vi.spyOn(client, "previewReset").mockResolvedValue({
      run_id: "run", roots: ["first"], downstream_nodes: [], validators: [], stage_input_fields: {},
      stage_approvals: [], external_writes: [], plan_id: "plan",
    });
    const run = runWith(status);
    vi.spyOn(client, "applyReset").mockImplementation(async () => {
      calls.push("save");
      return {
        run: { ...run, status: "PENDING" },
        receipt: {
          sequence: 1, occurrence_id: "reset", kind: "node_reset", fields: [], questions: [], answer: null,
          input_sources: {}, created_at: 1, outcome: "applied", historical_detail: "recorded",
        },
      };
    });
    render(<Toolbar run={run} onResume={async () => { calls.push("resume"); }} />);
    fireEvent.click(button("Reset Operation")!);
    await waitFor(() => expect((button("Save") as HTMLButtonElement).disabled).toBe(false));

    fireEvent.click(button(label)!);
    expect(screen.getByRole("dialog", { name: `${label} with unsaved changes?` })).toBeTruthy();
    expect(calls).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: confirm }));
    await waitFor(() => expect(calls).toEqual(["save", "resume"]));
  });
});
