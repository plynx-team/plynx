import "@testing-library/jest-dom/vitest";
import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { render, screen, waitFor, fireEvent, cleanup } from "@testing-library/react";
import { RunInputsForm } from "./RunInputsForm";
import { RouterProvider } from "../router/Router";
import * as client from "../api/client";
import type { StageFields, WorkflowDocument, WorkflowInputSpec } from "../api/types.gen";

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.restoreAllMocks();
});

const mockDoc: WorkflowDocument = {
  workflow: {
    version: 1,
    name: "File Processing Workflow",
    description: "Processes input files with scalar options",
    stages: {
      s1: { title: "Stage One" },
    },
    nodes: {
      reader: {
        op: "standard_io/demo:ReadText",
        stage: "s1",
      },
      processor: {
        op: "standard_io/text:Concat",
        stage: "s1",
      },
    },
  },
};

const mockInputs: Array<WorkflowInputSpec> = [
  {
    node_id: "reader",
    name: "path",
    type: "file",
    nullable: false,
    required: false,
    default: "data/input.txt",
    stage_id: "s1",
  },
  {
    node_id: "processor",
    name: "suffix",
    type: "str",
    nullable: false,
    required: false,
    default: "_processed",
    stage_id: "s1",
  },
  {
    node_id: "processor",
    name: "count",
    type: "int",
    nullable: false,
    required: false,
    default: 1,
    min: 0,
    max: 12,
    stage_id: "s1",
  },
];

function describeFields(inputs: WorkflowInputSpec[]): StageFields[] {
  const stages = new Map<string, StageFields>();
  for (const input of inputs) {
    const stage = stages.get(input.stage_id) ?? {stage_id:input.stage_id, inputs:[], outputs:[]};
    stage.inputs.push({
      ...input,
      label: input.name,
      ref: `$${input.node_id}.${input.name}`,
      source: "declared",
      has_preset: false,
      preset: null,
    });
    stages.set(input.stage_id,stage);
  }
  return Array.from(stages.values());
}

describe("RunInputsForm component", () => {
  beforeEach(() => {
    vi.spyOn(client, "fetchWorkflow").mockResolvedValue(mockDoc);
    vi.spyOn(client, "fetchStageFields").mockResolvedValue(describeFields(mockInputs));
    vi.spyOn(client, "createRun").mockResolvedValue({ run_id: "new-run-888" });
  });

  it("renders workflow header and unbound inputs with defaults", async () => {
    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/process.yaml" />
      </RouterProvider>,
    );

    expect(screen.getByText("Loading workflow inputs...")).toBeDefined();

    await waitFor(() => {
      expect(screen.getByText("File Processing Workflow")).toBeDefined();
      expect(screen.getByText("Stage One")).toBeDefined();
    });

    // Check fields rendered (compact single-row file picker + scalar inputs)
    expect(screen.getByTestId("port-input-path-dropzone")).toBeDefined();
    expect(screen.getByPlaceholderText("Default: data/input.txt")).toBeDefined();
    expect(screen.getByLabelText("Upload file for path")).toBeDefined();
    expect(screen.getByPlaceholderText("Default: _processed")).toBeDefined();
    expect(screen.getByPlaceholderText("Default: 1")).toBeDefined();
  });

  it("sends the optional run title with the launch request", async () => {
    vi.mocked(client.fetchStageFields).mockResolvedValue([]);
    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/process.yaml" />
      </RouterProvider>,
    );
    const input = await screen.findByRole("textbox", { name: "Run title" });
    expect(input).toHaveAttribute("maxlength", "120");
    fireEvent.change(input, { target: { value: "January report" } });
    fireEvent.click(screen.getByRole("button", { name: "Start Run" }));
    await waitFor(() => expect(client.createRun).toHaveBeenCalledWith(
      expect.objectContaining({ title: "January report" }),
    ));
  });

  it("submits an explicit null when a nullable parameter is cleared", async () => {
    vi.mocked(client.fetchStageFields).mockResolvedValue(describeFields([{
      node_id: "step1",
      name: "config",
      type: "json",
      nullable: true,
      required: false,
      default: { count: 1 },
      stage_id: "s1",
    }]));
    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/process.yaml" />
      </RouterProvider>,
    );

    fireEvent.click(await screen.findByRole("button", { name: "Clear parameter" }));
    fireEvent.click(screen.getByRole("button", { name: "Start Run" }));
    await waitFor(() => expect(client.createRun).toHaveBeenCalledWith(
      expect.objectContaining({ inputs: { "step1.config": null } }),
    ));
  });

  it("supports drag-and-drop file upload on compact single-row picker and collapses Optional inputs (N) when > 3 fields (P2.4)", async () => {
    vi.spyOn(client, "uploadFile").mockResolvedValue({
      path: ".plynx/uploads/dropped.csv",
    });
    const fourInputs: Array<WorkflowInputSpec> = [
      {
        node_id: "reader",
        name: "path",
        type: "file",
        nullable: false,
        required: true,
        default: null,
        stage_id: "s1",
      },
      {
        node_id: "processor",
        name: "suffix",
        type: "str",
        nullable: false,
        required: false,
        default: "_v1",
        stage_id: "s1",
      },
      {
        node_id: "processor",
        name: "count",
        type: "int",
        nullable: false,
        required: false,
        default: 2,
        stage_id: "s1",
      },
      {
        node_id: "processor",
        name: "trim",
        type: "bool",
        nullable: false,
        required: false,
        default: true,
        stage_id: "s1",
      },
    ];
    vi.spyOn(client, "fetchStageFields").mockResolvedValue(
      describeFields(fourInputs),
    );
    vi.mocked(client.createRun).mockRejectedValueOnce(
      new client.StageFormError("Invalid optional count", {
        "processor.count": "Must be positive",
      }),
    );

    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/process.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("port-input-path-dropzone")).toBeDefined();
    });

    // Primary required file input is visible; 3 optional inputs are collapsed inside details
    const optionalDetails = screen.getByTestId("stage-optional-inputs");
    expect(optionalDetails).not.toHaveAttribute("open");
    expect(screen.getByText("Optional inputs (3)")).toBeDefined();

    // Drag-over highlights border in primary color, drag-leave clears it, drop uploads file
    const dropzone = screen.getByTestId("port-input-path-dropzone");
    fireEvent.dragOver(dropzone);
    expect(dropzone).toHaveAttribute("data-drag-over", "true");
    expect(dropzone.style.borderColor).toBe("var(--color-primary)");

    fireEvent.dragLeave(dropzone, { relatedTarget: document.body });
    expect(dropzone).not.toHaveAttribute("data-drag-over");

    const file = new File(["col1,col2\n1,2\n"], "dropped.csv", {
      type: "text/csv",
    });
    fireEvent.drop(dropzone, { dataTransfer: { files: [file] } });

    await screen.findByText("Uploaded: dropped.csv");
    expect(screen.getByDisplayValue(".plynx/uploads/dropped.csv")).toBeDefined();

    // Submitting when server returns a field error on an optional field auto-opens Optional inputs (3)
    const startRun = screen.getByRole("button", { name: "Start Run" });
    await waitFor(() => expect(startRun).toBeEnabled());
    fireEvent.click(startRun);
    await screen.findByText("Must be positive");
    expect(optionalDetails).toHaveAttribute("open");
  });

  it("submits the form with filled inputs and triggers createRun", async () => {
    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/process.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("File Processing Workflow")).toBeDefined();
    });

    const submitBtn = screen.getByRole("button", { name: "Start Run" });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith({
        workflow_path: "workflows/process.yaml",
        inputs: {},
        input_review_mode: "review",
        occurrence_id: expect.any(String),
        reviewed_stage: "s1",
        no_cache: false,
      });
      expect(window.location.hash).toBe("#/runs/new-run-888");
    });
  });

  it("handles empty inputs workflow", async () => {
    vi.spyOn(client, "fetchStageFields").mockResolvedValue([{stage_id:"s1", inputs:[], outputs:[]}]);
    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/empty.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(
        screen.getByText("No unbound input parameters required"),
      ).toBeDefined();
    });

    const submitBtn = screen.getByRole("button", { name: "Start Run" });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith({
        workflow_path: "workflows/empty.yaml",
        inputs: {},
        input_review_mode: "review",
        occurrence_id: expect.any(String),
        reviewed_stage: "s1",
        no_cache: false,
      });
    });
  });

  it("allows starting run when stage 2 required input is left empty (deferred to stage 2 execution)", async () => {
    const multiStageDoc: WorkflowDocument = {
      workflow: {
        version: 1,
        name: "Multi-Stage Pipeline",
        stages: {
          stage1: { title: "Stage 1" },
          stage2: { title: "Stage 2" },
        },
        nodes: {
          step1: { op: "standard_io/demo:Echo", stage: "stage1" },
          step2: { op: "standard_io/demo:Echo", stage: "stage2" },
        },
      },
    };

    const multiStageInputs: Array<WorkflowInputSpec> = [
      {
        node_id: "step1",
        name: "text1",
        type: "str",
        nullable: false,
        required: false,
        default: "ready",
        stage_id: "stage1",
      },
      {
        node_id: "step2",
        name: "text2",
        type: "str",
        nullable: false,
        required: true,
        default: null,
        stage_id: "stage2",
      },
    ];

    vi.spyOn(client, "fetchWorkflow").mockResolvedValue(multiStageDoc);
    vi.spyOn(client, "fetchStageFields").mockResolvedValue(describeFields(multiStageInputs));

    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/multi.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Multi-Stage Pipeline")).toBeDefined();
      expect(screen.queryByText("text2")).toBeNull();
    });

    // text2 is empty, but since it belongs to Stage 2, starting the run should not be blocked!
    const submitBtn = screen.getByRole("button", { name: "Start Run" });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith({
        workflow_path: "workflows/multi.yaml",
        inputs: {},
        input_review_mode: "review",
        occurrence_id: expect.any(String),
        reviewed_stage: "stage1",
        no_cache: false,
      });
    });
  });

  it("uses inMemoryWorkflow when running an unsaved draft", async () => {
    vi.spyOn(client, "createRun").mockResolvedValue({ run_id: "unsaved-run-999" });
    vi.spyOn(client, "fetchStageFields").mockResolvedValue([{stage_id:"main", inputs:[], outputs:[]}]);
    const inMemoryWf = {
      version: 1 as const,
      name: "Draft Workflow",
      stages: { main: { title: "Main" } },
      nodes: {
        step1: {
          op: "standard_io/demo:Echo",
          inputs: { text: "draft text" },
        },
      },
    };

    render(
      <RouterProvider>
        <RunInputsForm
          workflowPath="workflows/test.yaml"
          inMemoryWorkflow={inMemoryWf}
        />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("Draft Workflow")).toBeDefined();
      expect(screen.getByTestId("badge-unsaved-draft")).toBeDefined();
    });

    const submitBtn = screen.getByRole("button", { name: "Start Run" });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith({
        workflow_path: "workflows/test.yaml",
        inputs: {},
        input_review_mode: "review",
        occurrence_id: expect.any(String),
        reviewed_stage: "main",
        no_cache: false,
        workflow: inMemoryWf,
        layout: undefined,
      });
    });
  });

  it("handles required bool input without validation failure when false", async () => {
    const boolInputs: Array<WorkflowInputSpec> = [
      {
        node_id: "step1",
        name: "flag",
        type: "bool",
        nullable: false,
        required: true,
        default: null,
        stage_id: "s1",
      },
    ];
    vi.spyOn(client, "fetchStageFields").mockResolvedValue(describeFields(boolInputs));

    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/bool.yaml" />
      </RouterProvider>,
    );

    expect((await screen.findByRole<HTMLInputElement>("checkbox", { name: /flag/ })).checked).toBe(false);

    const submitBtn = screen.getByRole("button", { name: "Start Run" });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith({
        workflow_path: "workflows/bool.yaml",
        inputs: {
          "step1.flag": false,
        },
        input_review_mode: "review",
        occurrence_id: expect.any(String),
        reviewed_stage: "s1",
        no_cache: false,
      });
    });
  });

  it("rejects invalid json inputs with an error and submits valid json", async () => {
    const jsonInputs: Array<WorkflowInputSpec> = [
      {
        node_id: "step1",
        name: "config",
        type: "json",
        nullable: false,
        required: true,
        default: null,
        stage_id: "s1",
      },
    ];
    vi.spyOn(client, "fetchStageFields").mockResolvedValue(describeFields(jsonInputs));

    render(
      <RouterProvider>
        <RunInputsForm workflowPath="workflows/json.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByPlaceholderText("Enter JSON object or array...")).toBeDefined();
    });

    const textarea = screen.getByPlaceholderText("Enter JSON object or array...");
    // Enter invalid JSON
    fireEvent.change(textarea, { target: { value: "{ invalid json: " } });

    const submitBtn = screen.getByRole("button", { name: "Start Run" });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(screen.getByText("Invalid JSON for config")).toBeDefined();
    });
    expect(client.createRun).not.toHaveBeenCalled();

    // Now enter valid JSON
    fireEvent.change(textarea, { target: { value: '{"key": "value", "count": 42}' } });
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith({
        workflow_path: "workflows/json.yaml",
        inputs: {
          "step1.config": { key: "value", count: 42 },
        },
        input_review_mode: "review",
        occurrence_id: expect.any(String),
        reviewed_stage: "s1",
        no_cache: false,
      });
    });
  });
  it("retains an uploaded file and the launch occurrence while correcting a rejected field", async () => {
    vi.spyOn(client, "uploadFile").mockResolvedValue({path: ".plynx/uploads/data.txt"});
    vi.mocked(client.createRun).mockRejectedValueOnce(
      new client.StageFormError("Check the count", {"processor.count": "Outside the allowed range"}),
    );
    render(<RouterProvider><RunInputsForm workflowPath="workflows/process.yaml" /></RouterProvider>);
    const upload = await screen.findByLabelText("Upload file for path");
    fireEvent.change(upload, {target: {files: [new File(["abc"], "data.txt")]}});
    await screen.findByText("Uploaded: data.txt");
    const submit = screen.getByRole("button", {name: "Start Run"});
    await waitFor(() => expect(submit).toBeEnabled());
    fireEvent.click(submit);
    await screen.findByText("Outside the allowed range");
    expect(screen.getByDisplayValue(".plynx/uploads/data.txt")).toBeDefined();
    const count = screen.getByRole("spinbutton", { name: "count" });
    const slider = screen.getByRole<HTMLInputElement>("slider", { name: "count" });
    fireEvent.change(slider, { target: { value: "6" } });
    expect((count as HTMLInputElement).value).toBe("6");
    fireEvent.change(count, {target: {value: "0"}});
    expect(slider.value).toBe("0");
    fireEvent.click(submit);
    await waitFor(() => expect(client.createRun).toHaveBeenCalledTimes(2));
    const [first, second] = vi.mocked(client.createRun).mock.calls;
    expect(second[0].occurrence_id).toBe(first[0].occurrence_id);
    expect(second[0].inputs).toEqual({"reader.path": ".plynx/uploads/data.txt", "processor.count": 0});
    expect(client.uploadFile).toHaveBeenCalledTimes(1);
  });

  it("asModal dismisses on Escape/backdrop when clean, blocks dismissal when dirty or noCache, and supports Maximize/resize (FEAT-UI-10, FEAT-UI-11)", async () => {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: 1280,
    });
    Object.defineProperty(window, "innerHeight", {
      configurable: true,
      writable: true,
      value: 860,
    });

    const onClose = vi.fn();
    const { unmount } = render(
      <RouterProvider>
        <RunInputsForm
          workflowPath="workflows/process.yaml"
          asModal={true}
          onClose={onClose}
        />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByText("File Processing Workflow")).toBeDefined();
    });

    const backdrop = screen.getByTestId("run-inputs-modal");
    const modalWindow = screen.getByTestId("run-inputs-modal-window");

    // Drag-out from inside modal window to backdrop does NOT close
    fireEvent.pointerDown(modalWindow);
    fireEvent.pointerUp(backdrop);
    fireEvent.click(backdrop);
    expect(onClose).not.toHaveBeenCalled();

    // Clean backdrop click closes
    fireEvent.pointerDown(backdrop);
    fireEvent.click(backdrop);
    expect(onClose).toHaveBeenCalledTimes(1);

    // Clean Escape closes
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(2);

    // Checking noCache marks modal dirty -> blocks Escape and backdrop dismissal
    const noCacheCheckbox = screen.getByRole("checkbox", {
      name: /Force re-run/i,
    });
    fireEvent.click(noCacheCheckbox);
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.pointerDown(backdrop);
    fireEvent.click(backdrop);
    expect(onClose).toHaveBeenCalledTimes(2);

    // Unchecking noCache restores clean state, then editing a field marks dirty again
    fireEvent.click(noCacheCheckbox);
    const suffixInput = screen.getByPlaceholderText("Default: _processed");
    fireEvent.change(suffixInput, { target: { value: "_custom" } });
    fireEvent.keyDown(window, { key: "Escape" });
    fireEvent.pointerDown(backdrop);
    fireEvent.click(backdrop);
    expect(onClose).toHaveBeenCalledTimes(2);

    // Explicit Cancel and X buttons still close when dirty
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).toHaveBeenCalledTimes(3);
    fireEvent.click(screen.getByTestId("btn-close-run-modal"));
    expect(onClose).toHaveBeenCalledTimes(4);

    // Resize & Maximize
    const seHandle = screen.getByTestId("modal-resize-handle-se");
    fireEvent.pointerDown(seHandle, { button: 0, clientX: 600, clientY: 500 });
    fireEvent.pointerMove(window, { clientX: 728, clientY: 580 });
    fireEvent.pointerUp(window);
    expect(modalWindow.style.width).toBe("800px");
    expect(modalWindow.style.height).toBe("600px");

    const maxBtn = screen.getByTestId("btn-toggle-maximize-modal");
    fireEvent.click(maxBtn);
    expect(["calc(100vw - 2rem)", "calc(-2rem + 100vw)"]).toContain(
      modalWindow.style.width,
    );
    expect(["calc(100vh - 2rem)", "calc(-2rem + 100vh)"]).toContain(
      modalWindow.style.height,
    );
    expect(
      JSON.parse(window.localStorage.getItem("plynx:ui:runModalBounds") ?? "{}"),
    ).toEqual({ width: 800, height: 600, maximized: true });

    unmount();
  });

  it("displays authored presets over operation defaults and submits untouched presets cleanly vs explicit overrides", async () => {
    vi.spyOn(client, "fetchStageFields").mockResolvedValue([
      {
        stage_id: "s1",
        inputs: [
          {
            ref: "$midi.midi",
            node_id: "midi",
            name: "midi",
            label: "MIDI File",
            type: "file",
            media: "audio/midi",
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
            label: "Tempo (BPM)",
            type: "float",
            source: "declared",
            nullable: false,
            required: false,
            default: 120.0,
            min: 20,
            max: 300,
            has_preset: true,
            preset: 84,
          },
          {
            ref: "$midi.transpose_semitones",
            node_id: "midi",
            name: "transpose_semitones",
            label: "Transpose",
            type: "int",
            source: "declared",
            nullable: false,
            required: false,
            default: 12,
            has_preset: true,
            preset: 0,
          },
          {
            ref: "$midi.normalize",
            node_id: "midi",
            name: "normalize",
            label: "Normalize",
            type: "bool",
            source: "declared",
            nullable: false,
            required: true,
            default: null,
            has_preset: true,
            preset: true,
          },
        ],
        outputs: [],
      },
    ]);

    const { unmount } = render(
      <RouterProvider>
        <RunInputsForm workflowPath="examples/workflows/bach_prelude_c_major.yaml" />
      </RouterProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("port-input-midi")).toHaveValue(
        "examples/samples/bwv_846_prelude_c_major.mid",
      );
    });

    // Required file port with a preset does not render "*" and is primary (not collapsed)
    expect(screen.queryByText("MIDI File *")).toBeNull();
    expect(screen.getByText("MIDI File")).toBeInTheDocument();
    expect(screen.getByTestId("port-input-tempo_bpm")).toHaveValue(84);
    expect(screen.getByTestId("port-input-transpose_semitones")).toHaveValue(0);
    expect(screen.getByTestId("port-input-normalize")).toBeChecked();
    expect(screen.queryByTestId("stage-optional-inputs")).toBeNull();

    // Submit untouched -> sends empty inputs so backend records source="preset"
    fireEvent.click(screen.getByRole("button", { name: "Start Run" }));
    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith(
        expect.objectContaining({
          inputs: {},
        }),
      );
    });
    unmount();

    // Explicit overrides including falsy values (0, false) over non-falsy presets are sent explicitly
    vi.mocked(client.createRun).mockClear();
    vi.spyOn(client, "fetchStageFields").mockResolvedValue([
      {
        stage_id: "s1",
        inputs: [
          {
            ref: "$midi.tempo_bpm",
            node_id: "midi",
            name: "tempo_bpm",
            label: "Tempo (BPM)",
            type: "float",
            source: "declared",
            nullable: false,
            required: false,
            default: 120.0,
            min: 20,
            max: 300,
            has_preset: true,
            preset: 84,
          },
          {
            ref: "$midi.transpose_semitones",
            node_id: "midi",
            name: "transpose_semitones",
            label: "Transpose",
            type: "int",
            source: "declared",
            nullable: false,
            required: false,
            default: 12,
            has_preset: true,
            preset: 5,
          },
          {
            ref: "$midi.normalize",
            node_id: "midi",
            name: "normalize",
            label: "Normalize",
            type: "bool",
            source: "declared",
            nullable: false,
            required: true,
            default: null,
            has_preset: true,
            preset: true,
          },
        ],
        outputs: [],
      },
    ]);
    render(
      <RouterProvider>
        <RunInputsForm workflowPath="examples/workflows/bach_prelude_c_major.yaml" />
      </RouterProvider>,
    );
    await waitFor(() => {
      expect(screen.getByTestId("port-input-tempo_bpm")).toHaveValue(84);
    });
    fireEvent.change(screen.getByTestId("port-input-tempo_bpm"), {
      target: { value: "96" },
    });
    fireEvent.change(screen.getByTestId("port-input-transpose_semitones"), {
      target: { value: "0" },
    });
    fireEvent.click(screen.getByTestId("port-input-normalize"));
    fireEvent.click(screen.getByRole("button", { name: "Start Run" }));
    await waitFor(() => {
      expect(client.createRun).toHaveBeenCalledWith(
        expect.objectContaining({
          inputs: {
            "midi.tempo_bpm": 96,
            "midi.transpose_semitones": 0,
            "midi.normalize": false,
          },
        }),
      );
    });
  });
});
