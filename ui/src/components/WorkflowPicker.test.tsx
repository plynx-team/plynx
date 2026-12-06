import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import "@testing-library/jest-dom/vitest";
import { render, screen, waitFor, cleanup, fireEvent } from "@testing-library/react";
import { WorkflowPicker } from "./WorkflowPicker";
import { RouterProvider } from "../router/Router";
import * as client from "../api/client";
import type { WorkflowListItem } from "../api/types.gen";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const mockWorkflows: Array<WorkflowListItem> = [
  {
    path: "examples/workflows/foo_or_woo.yaml",
    name: "Foo or Woo Demo",
    stage_count: 2,
  },
  {
    path: "workflows/data_pipeline.yaml",
    name: "Data Pipeline",
    stage_count: 3,
  },
];

describe("WorkflowPicker component", () => {
  beforeEach(() => {
    vi.spyOn(client, "fetchWorkflows").mockResolvedValue(mockWorkflows);
  });

  it("renders workflows list with names and stage counts", async () => {
    render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    expect(screen.getByText("Loading workflows...")).toBeDefined();

    await waitFor(() => {
      expect(screen.getByText("Foo or Woo Demo")).toBeDefined();
      expect(screen.getByText("Data Pipeline")).toBeDefined();
    });

    expect(screen.getByText("2 stages")).toBeDefined();
    expect(screen.getByText("3 stages")).toBeDefined();
  });

  it("handles empty workflows state", async () => {
    vi.spyOn(client, "fetchWorkflows").mockResolvedValue([]);
    render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("No workflows found")).toBeDefined();
    });
  });

  it("displays error alert when fetch fails", async () => {
    vi.spyOn(client, "fetchWorkflows").mockRejectedValue(new Error("Disk error"));
    render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByRole("alert").textContent).toContain("Disk error");
    });
  });

  it("links row to stepper view by default and Graph button to graph view", async () => {
    render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Foo or Woo Demo")).toBeDefined();
    });

    const card = screen.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml");
    expect(card).toHaveAttribute("href", "#/editor/examples/workflows/foo_or_woo.yaml?view=stepper");

    const graphBtn = screen.getByTestId("edit-workflow-examples/workflows/foo_or_woo.yaml");
    fireEvent.click(graphBtn);
    expect(window.location.hash).toBe("#/editor/examples/workflows/foo_or_woo.yaml?view=graph");
  });

  it("renders rows with multi-column grid layout for title, path, stages, and actions (BUG-UI-1)", async () => {
    const { container } = render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Foo or Woo Demo")).toBeDefined();
    });

    const header = container.querySelector(".list-header");
    expect(header).toBeInTheDocument();
    expect(header).toHaveClass("workflow-list-grid");
    expect(header?.children.length).toBe(4);
    expect(header?.children[0].textContent).toBe("Title");
    expect(header?.children[1].textContent).toBe("Path");
    expect(header?.children[2].textContent).toBe("Stages");
    expect(header?.children[3].textContent).toBe("Actions");

    const row = screen.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml");
    expect(row).toBeInTheDocument();
    expect(row).toHaveClass("list-row");
    expect(row).toHaveClass("workflow-list-grid");
    expect(row.children.length).toBe(4);
    expect(row.children[0].textContent).toContain("Foo or Woo Demo");
    expect(row.children[1].textContent).toBe("examples/workflows/foo_or_woo.yaml");
    expect(row.children[2].textContent).toContain("2 stages");
  });

  it("opens New Workflow modal and creates a workflow navigating to editor", async () => {
    const saveSpy = vi.spyOn(client, "saveWorkflow").mockResolvedValue({
      workflow: {
        version: 1,
        name: "My New Workflow",
        stages: { main: { title: "Main", require_approval: false } },
        nodes: {},
      },
      layout: null,
    });

    render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Foo or Woo Demo")).toBeDefined();
    });

    const newBtn = screen.getByTestId("btn-new-workflow");
    fireEvent.click(newBtn);

    expect(screen.getByTestId("modal-new-workflow")).toBeDefined();

    const nameInput = screen.getByTestId("input-new-workflow-name");
    const pathInput = screen.getByTestId("input-new-workflow-path");
    const submitBtn = screen.getByTestId("btn-submit-new-workflow");

    // Initially submit is disabled
    expect(submitBtn).toBeDisabled();

    // Type name: automatically generates slug path
    fireEvent.change(nameInput, { target: { value: "My New Workflow" } });
    expect(pathInput).toHaveValue("workflows/my_new_workflow.yaml");
    expect(submitBtn).not.toBeDisabled();

    // Test duplicate path validation
    fireEvent.change(pathInput, {
      target: { value: "workflows/data_pipeline.yaml" },
    });
    expect(
      screen.getByText(/already exists/i),
    ).toBeDefined();
    expect(submitBtn).toBeDisabled();

    // Change back to new path
    fireEvent.change(pathInput, {
      target: { value: "workflows/my_new_workflow.yaml" },
    });
    expect(submitBtn).not.toBeDisabled();

    // Submit form
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(saveSpy).toHaveBeenCalledWith(
        "workflows/my_new_workflow.yaml",
        expect.objectContaining({
          workflow: expect.objectContaining({
            name: "My New Workflow",
            version: 1,
          }),
        }),
      );
    });
  });

  it("dismisses NewWorkflowModal on Escape/backdrop only when untouched, blocking dismissal when dirty (FEAT-UI-10)", async () => {
    render(
      <RouterProvider>
        <WorkflowPicker />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Foo or Woo Demo")).toBeDefined();
    });

    // Open clean modal -> Escape closes
    fireEvent.click(screen.getByTestId("btn-new-workflow"));
    expect(screen.getByTestId("modal-new-workflow")).toBeInTheDocument();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("modal-new-workflow")).not.toBeInTheDocument();

    // Open clean modal -> pointerdown-verified backdrop click closes
    fireEvent.click(screen.getByTestId("btn-new-workflow"));
    const backdrop = screen.getByTestId("modal-new-workflow");
    fireEvent.pointerDown(screen.getByTestId("input-new-workflow-name"));
    fireEvent.click(backdrop);
    expect(screen.getByTestId("modal-new-workflow")).toBeInTheDocument();

    fireEvent.pointerDown(backdrop);
    fireEvent.click(backdrop);
    expect(screen.queryByTestId("modal-new-workflow")).not.toBeInTheDocument();

    // Open modal and type name -> dirty guard blocks Escape & backdrop click, explicit Cancel closes
    fireEvent.click(screen.getByTestId("btn-new-workflow"));
    fireEvent.change(screen.getByTestId("input-new-workflow-name"), {
      target: { value: "Draft Pipeline" },
    });
    const dirtyBackdrop = screen.getByTestId("modal-new-workflow");
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.pointerDown(dirtyBackdrop);
    fireEvent.click(dirtyBackdrop);
    expect(screen.getByTestId("modal-new-workflow")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("btn-cancel-new-workflow"));
    expect(screen.queryByTestId("modal-new-workflow")).not.toBeInTheDocument();
  });
});
