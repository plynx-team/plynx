import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import "@testing-library/jest-dom/vitest";
import { act, render, screen, waitFor, cleanup, fireEvent } from "@testing-library/react";
import { RunList } from "./RunList";
import { RouterProvider } from "../router/Router";
import * as client from "../api/client";
import type { RunEvent, RunSummary } from "../api/types.gen";
import { createInitialRunState } from "../api/reducer";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mockRuns: Array<RunSummary> = [
  {
    id: "run-abc-123",
    workflow_path: "examples/workflows/foo_or_woo.yaml",
    workflow_sha256: "hash1",
    status: "SUCCESS",
    cancel_requested: false,
    pinned: false,
    created_at: 1700000000,
    started_at: 1700000001,
    finished_at: 1700000010,
  },
  {
    id: "run-def-456",
    workflow_path: "workflows/test.yaml",
    workflow_sha256: "hash2",
    status: "FAILED",
    cancel_requested: false,
    pinned: false,
    created_at: 1700000100,
    started_at: 1700000101,
    finished_at: 1700000105,
    error: "Test failed",
  },
];

describe("RunList component", () => {
  beforeEach(() => {
    vi.spyOn(client, "fetchRuns").mockResolvedValue({ runs: mockRuns });
  });

  it("renders run history table with runs and statuses", async () => {
    render(
      <RouterProvider>
        <RunList />
      </RouterProvider>,
    );

    expect(screen.getByText("Loading runs...")).toBeDefined();

    await waitFor(() => {
      expect(screen.getAllByText(/run-abc-/i).length).toBeGreaterThan(0);
      expect(screen.getAllByText(/run-def-/i).length).toBeGreaterThan(0);
    });

    expect(screen.getAllByText("SUCCESS").length).toBeGreaterThan(0);
    expect(screen.getAllByText("FAILED").length).toBeGreaterThan(0);
    expect(screen.getByText("examples/workflows/foo_or_woo.yaml")).toBeDefined();
  });

  it("renders runs table with multi-column grid layout for workflow, status, run id, duration, created, and actions (BUG-UI-1)", async () => {
    const { container } = render(
      <RouterProvider>
        <RunList />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getAllByText(/run-abc-/i).length).toBeGreaterThan(0);
    });

    const header = container.querySelector(".list-header");
    expect(header).toBeInTheDocument();
    expect(header).toHaveClass("run-list-grid");
    expect(header?.children.length).toBe(6);
    expect(header?.children[0].textContent).toBe("Workflow");
    expect(header?.children[1].textContent).toBe("Status");
    expect(header?.children[2].textContent).toBe("Run");
    expect(header?.children[3].textContent).toBe("Duration");
    expect(header?.children[4].textContent).toBe("Created");
    expect(header?.children[5].textContent).toBe("Actions");

    const row = screen.getByTestId("run-card-run-abc-123");
    expect(row).toBeInTheDocument();
    expect(row.parentElement).toHaveClass("list-row", "run-list-grid");
    expect(row.children.length).toBe(5);
    expect(row.children[0].textContent).toContain("examples/workflows/foo_or_woo.yaml");
    expect(row.children[1].textContent).toContain("SUCCESS");
    expect(row.children[2].textContent).toContain("run-abc-123");
    expect(screen.getByTestId("view-run-run-abc-123")).toBeInTheDocument();
    expect(row).not.toContainElement(screen.getByRole("button", { name: "Actions for run run-abc-123" }));
  });

  it("displays live titles without a visible run ID badge and filters by title", async () => {
    const id = "20261213-120000-active";
    const initial = { ...createInitialRunState(id), title: "Initial title", event_seq: 3 };
    vi.mocked(client.fetchRuns).mockResolvedValue({ runs: [initial, ...mockRuns] });
    vi.spyOn(client, "fetchRunState").mockResolvedValue(initial);
    let onEvent: ((event: RunEvent) => void) | undefined;
    vi.spyOn(client, "subscribeRunEvents").mockImplementation((_id, callback) => {
      onEvent = callback;
      return () => {};
    });
    render(<RouterProvider><RunList /></RouterProvider>);
    expect(await screen.findByText("Initial title")).toBeVisible();
    await waitFor(() => expect(onEvent).toBeDefined());
    act(() => onEvent?.({
      type: "run_status", ts: 1, seq: 4,
      data: { run_id: id, status: "RUNNING", title: "Live report" },
    }));
    expect(screen.getByText("Live report")).toBeVisible();
    expect(screen.queryByText("#120000-active")).not.toBeInTheDocument();
    expect(screen.queryByText(id)).not.toBeInTheDocument();
    const search = screen.getByPlaceholderText("Filter by title, run ID or workflow...");
    fireEvent.change(search, { target: { value: "Live report" } });
    expect(screen.queryByTestId(`run-card-${mockRuns[0].id}`)).not.toBeInTheDocument();
    fireEvent.change(search, { target: { value: "" } });
    act(() => onEvent?.({
      type: "run_status", ts: 2, seq: 5,
      data: { run_id: id, status: "WAITING_FOR_USER", title: null },
    }));
    expect(screen.queryByText("Live report")).not.toBeInTheDocument();
    expect(screen.getByText(id)).toBeVisible();
  });

  it("handles empty runs state", async () => {
    vi.spyOn(client, "fetchRuns").mockResolvedValue({ runs: [] });
    render(
      <RouterProvider>
        <RunList />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("No runs found")).toBeDefined();
    });
  });

  it("displays error alert when fetch fails", async () => {
    vi.spyOn(client, "fetchRuns").mockRejectedValue(new Error("Network failure"));
    render(
      <RouterProvider>
        <RunList />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain("Network failure");
    });
  });
});
