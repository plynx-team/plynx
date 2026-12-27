import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as client from "../api/client";
import { createInitialRunState } from "../api/reducer";
import type { RunSummary } from "../api/types.gen";
import { RunsHistoryPane } from "./RunsHistoryPane";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const SAMPLE_RUNS: Array<RunSummary> = Array.from({ length: 8 }, (_, idx) => ({
  id: `20261120-10000${idx}-run${idx}`,
  workflow_path: "workflows/demo.yaml",
  workflow_sha256: "sha",
  status: idx === 0 ? "RUNNING" : idx % 2 === 0 ? "SUCCESS" : "FAILED",
  cancel_requested: false,
  pinned: false,
  created_at: 1700000000 + idx * 60,
  started_at: 1700000000 + idx * 60,
  finished_at: idx === 0 ? null : 1700000010 + idx * 60,
}));

describe("RunsHistoryPane component (Task 6.19)", () => {
  it("shows title without a visible run ID badge and defaults to run ID when untitled", () => {
    const run = SAMPLE_RUNS[0];
    const props = { selectedRunId: run.id, onSelectRun: vi.fn() };
    const { rerender } = render(<RunsHistoryPane {...props} runs={[{ ...run, title: "Draft report" }]} />);
    expect(screen.getByText("Draft report")).toBeVisible();
    expect(screen.queryByText(run.id)).not.toBeInTheDocument();
    expect(screen.queryByText("#100000-run0")).not.toBeInTheDocument();
    rerender(<RunsHistoryPane {...props} runs={[{ ...run, title: null }]} />);
    expect(screen.queryByText("Draft report")).not.toBeInTheDocument();
    expect(screen.getByText(run.id)).toBeVisible();
  });

  it("leaves actions unfocused after checking the selected run's status", async () => {
    const idleRun = SAMPLE_RUNS[2];
    const otherRun = SAMPLE_RUNS[1];
    const onSelectRun = vi.fn();
    const fetchRunState = vi.spyOn(client, "fetchRunState").mockResolvedValue({
      ...createInitialRunState(idleRun.id), status: "SUCCESS",
    });

    render(
      <RunsHistoryPane
        runs={[otherRun, idleRun]}
        selectedRunId={idleRun.id}
        onSelectRun={onSelectRun}
        onRunUpdated={vi.fn()}
        onRunDuplicated={vi.fn()}
      />,
    );

    const selectedItem = screen.getByTestId(`run-history-item-${idleRun.id}`);
    expect(within(selectedItem).queryByRole("button", { name: "Rename run" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Actions for run ${otherRun.id}` })).toBeVisible();

    const trigger = screen.getByRole("button", { name: `Actions for run ${idleRun.id}` });
    fireEvent.contextMenu(selectedItem);
    const menu = screen.getByRole("menu");
    expect(menu).toHaveFocus();
    const rename = screen.getByRole("menuitem", { name: "Rename run" });
    await waitFor(() => expect(rename).toBeEnabled());
    expect(menu).toHaveFocus();
    expect(fetchRunState).toHaveBeenCalledWith(idleRun.id);

    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(rename).toHaveFocus();
    fireEvent.keyDown(rename, { key: "Escape" });
    expect(trigger).toHaveFocus();
    expect(onSelectRun).not.toHaveBeenCalled();
  });

  it("renders Working Draft row and compact run preview in editor mode", () => {
    const onSelectRun = vi.fn();
    render(
      <RunsHistoryPane
        runs={SAMPLE_RUNS}
        selectedRunId={null}
        onSelectRun={onSelectRun}
        compactLimit={2}
      />,
    );

    expect(screen.getByTestId("mode-working-draft")).toHaveTextContent(
      "Working Draft",
    );
    expect(screen.getByTestId("runs-active-indicator")).toBeInTheDocument();
    // Only 2 runs shown in compact mode initially
    expect(
      screen.getByTestId(`run-history-item-${SAMPLE_RUNS[0].id}`),
    ).toBeInTheDocument();
    expect(
      screen.getByTestId(`run-history-item-${SAMPLE_RUNS[1].id}`),
    ).toBeInTheDocument();
    expect(
      screen.queryByTestId(`run-history-item-${SAMPLE_RUNS[2].id}`),
    ).not.toBeInTheDocument();

    // Clicking a run selects it
    fireEvent.click(
      screen.getByTestId(`run-history-item-${SAMPLE_RUNS[0].id}`),
    );
    expect(onSelectRun).toHaveBeenCalledWith(SAMPLE_RUNS[0].id);
  });

  it("expands with pagination when a run is selected and returns to Working Draft on click", () => {
    const onSelectRun = vi.fn();
    render(
      <RunsHistoryPane
        runs={SAMPLE_RUNS}
        selectedRunId={SAMPLE_RUNS[0].id}
        onSelectRun={onSelectRun}
        pageSize={4}
      />,
    );

    expect(screen.getByTestId("runs-paginator")).toBeInTheDocument();
    expect(screen.getByTestId("runs-page-indicator")).toHaveTextContent(
      "1 / 2",
    );

    fireEvent.click(screen.getByTestId("runs-page-next"));
    expect(screen.getByTestId("runs-page-indicator")).toHaveTextContent(
      "2 / 2",
    );
    expect(
      screen.getByTestId(`run-history-item-${SAMPLE_RUNS[4].id}`),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("mode-working-draft"));
    expect(onSelectRun).toHaveBeenCalledWith(null);
  });

  it("expands full height and shows full list of runs without compact limit when fullHeight is true", () => {
    const onSelectRun = vi.fn();
    render(
      <RunsHistoryPane
        runs={SAMPLE_RUNS}
        selectedRunId={null}
        onSelectRun={onSelectRun}
        fullHeight={true}
        pageSize={10}
      />,
    );

    const section = screen.getByTestId("runs-history-pane");
    expect(section).toHaveClass("is-expanded-full");
    expect(section).not.toHaveClass("is-compact");

    // All 8 runs should be directly rendered
    SAMPLE_RUNS.forEach((run) => {
      expect(screen.getByTestId(`run-history-item-${run.id}`)).toBeInTheDocument();
    });

    // "Show all N runs…" button should NOT be rendered
    expect(screen.queryByTestId("runs-show-all-btn")).not.toBeInTheDocument();
  });

  it("uses dedicated semantic status colors for Pending and Canceled icons", () => {
    const pending = { ...SAMPLE_RUNS[0], id: "run-pending", status: "PENDING" as const };
    const canceled = { ...SAMPLE_RUNS[1], id: "run-canceled", status: "CANCELED" as const };
    render(
      <RunsHistoryPane
        runs={[pending, canceled]}
        selectedRunId={null}
        onSelectRun={vi.fn()}
        fullHeight={true}
      />,
    );
    const pendingIcon = screen.getByTestId("run-history-item-run-pending").querySelector("svg");
    const canceledIcon = screen.getByTestId("run-history-item-run-canceled").querySelector("svg");
    expect(pendingIcon?.style.color).toBe("var(--color-status-pending)");
    expect(canceledIcon?.style.color).toBe("var(--color-status-canceled)");
  });
});
