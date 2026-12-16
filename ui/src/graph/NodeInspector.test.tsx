import { useState } from "react";
import { toggleStagePortInWorkflow, updateStageFieldLabelInWorkflow } from "./mutations";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { OpEntry, RunState, Workflow } from "../api/types.gen";
import {
  INLINE_PREVIEW_MAX_BYTES,
  INLINE_PREVIEW_MAX_CHARS,
  INLINE_PREVIEW_MAX_LINES,
  NodeInspector,
} from "./NodeInspector";

vi.mock("../api/client", () => ({
  uploadFile: vi.fn().mockResolvedValue({ path: ".plynx/uploads/sample.txt" }),
}));

afterEach(() => {
  cleanup();
  window.localStorage.clear();
  vi.clearAllMocks();
});

const OPS_MAP: Record<string, OpEntry> = {
  "pack/mod:Producer": {
    id: "pack/mod:Producer",
    pack: "pack",
    module: "mod",
    name: "Producer",
    kind: "class",
    title: "Producer",
    category: "Demo",
    cacheable: true,
    side_effects: "none",
    description: "Produces text.",
    inputs: [],
    outputs: [{ name: "text", type: "str", media: null }],
    allow_extra_inputs: false,
    source: "mod.py",
    valid: true,
    error: null,
  },
  "pack/mod:RichOp": {
    id: "pack/mod:RichOp",
    pack: "pack",
    module: "mod",
    name: "RichOp",
    kind: "class",
    title: "Rich Op",
    category: "Demo",
    cacheable: true,
    side_effects: "none",
    description: "Op exercising all registry input types.",
    inputs: [
      {
        name: "text",
        type: "str",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: true,
        default: null,
      },
      {
        name: "mode",
        type: "str",
        media: null,
        options: ["fast", "accurate"],
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: false,
        default: "fast",
      },
      {
        name: "count",
        type: "int",
        media: null,
        options: null,
        min: 1,
        max: 10,
        step: 1,
        nullable: false,
        required: false,
        default: 3,
      },
      {
        name: "enabled",
        type: "bool",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: false,
        default: false,
      },
      {
        name: "config",
        type: "json",
        media: null,
        options: null,
        min: null,
        max: null,
        step: null,
        nullable: false,
        required: false,
        default: null,
      },
    ],
    outputs: [
      { name: "summary", type: "str", media: null },
      { name: "report", type: "file", media: "text/markdown" },
    ],
    allow_extra_inputs: false,
    source: "mod.py",
    valid: true,
    error: null,
  },
};

const WORKFLOW: Workflow = {
  version: 1,
  name: "inspector_test",
  stages: {
    s1: { title: "Stage 1", require_approval: false },
    s2: { title: "Stage 2", require_approval: false },
  },
  nodes: {
    producer: {
      op: "pack/mod:Producer",
      stage: "s1",
      inputs: {},
    },
    rich: {
      op: "pack/mod:RichOp",
      title: "Rich Node",
      stage: "s2",
      inputs: {
        text: { from_node: "producer", output: "text" },
        mode: "fast",
        count: 5,
        enabled: true,
      },
    },
  },
};

const RUN_STATE: RunState = {
  id: "20261118_003000_123456",
  workflow_path: "examples/workflows/demo.yaml",
  workflow_sha256: "deadbeef",
  status: "SUCCESS",
  decisions: [],
  recorded_ports: [],
  input_review_mode: "missing" as const,
  input_sources: {},
  run_inputs: {},
  owner_pid: null,
  cancel_requested: false,
  pinned: false,
  created_at: 1731800000,
  nodes: {
    producer: {
      node_id: "producer",
      status: "SUCCESS",
      cache_hit: false,
      attempt: 1,
    warnings: [],
    },
    rich: {
      node_id: "rich",
      status: "SUCCESS",
      cache_hit: false,
      attempt: 1,
    warnings: [],
    },
  },
  checkpoints: [],
  stage_gates: {},
};

describe("NodeInspector component (Task 6.11)", () => {
  it("edits registry-typed literals (enum, bounded int, bool, json)", () => {
    const onUpdateNodeSpec = vi.fn();

    render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        onUpdateNodeSpec={onUpdateNodeSpec}
      />,
    );

    // Enum select
    fireEvent.change(screen.getByTestId("inspector-input-mode"), {
      target: { value: "accurate" },
    });
    expect(onUpdateNodeSpec).toHaveBeenCalledTimes(1);
    const updater1 = onUpdateNodeSpec.mock.calls[0][1];
    expect(updater1(WORKFLOW.nodes!.rich).inputs?.mode).toBe("accurate");

    // Bounded numeric slider + input
    expect(screen.getByTestId("inspector-input-count-slider")).toBeInTheDocument();
    fireEvent.change(screen.getByTestId("inspector-input-count"), {
      target: { value: "8" },
    });
    const updater2 = onUpdateNodeSpec.mock.calls[1][1];
    expect(updater2(WORKFLOW.nodes!.rich).inputs?.count).toBe(8);

    // Boolean checkbox
    fireEvent.click(screen.getByTestId("inspector-input-enabled"));
    const updater3 = onUpdateNodeSpec.mock.calls[2][1];
    expect(updater3(WORKFLOW.nodes!.rich).inputs?.enabled).toBe(false);

    // JSON object input
    fireEvent.change(screen.getByTestId("inspector-input-config"), {
      target: { value: '{"k": 42}' },
    });
    const updater4 = onUpdateNodeSpec.mock.calls[3][1];
    expect(updater4(WORKFLOW.nodes!.rich).inputs?.config).toEqual({ k: 42 });
  });

  it("unbinds an existing reference and binds an upstream output reference", () => {
    const onUnbind = vi.fn();
    const onBind = vi.fn();

    const { rerender } = render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        onUnbindInput={onUnbind}
        onBindReference={onBind}
      />,
    );

    // Currently bound to $producer.text
    expect(screen.getByTestId("inspector-ref-text")).toHaveTextContent(
      "$producer.text",
    );
    fireEvent.click(screen.getByTestId("inspector-unbind-text"));
    expect(onUnbind).toHaveBeenCalledWith("rich", "text");

    // After unbinding, bind dropdown lets user wire back to producer.text
    const unboundWorkflow: Workflow = {
      ...WORKFLOW,
      nodes: {
        ...WORKFLOW.nodes,
        rich: {
          ...WORKFLOW.nodes!.rich,
          inputs: { mode: "fast" },
        },
      },
    };
    rerender(
      <NodeInspector
        nodeId="rich"
        workflow={unboundWorkflow}
        opsMap={OPS_MAP}
        onUnbindInput={onUnbind}
        onBindReference={onBind}
      />,
    );

    fireEvent.change(screen.getByTestId("inspector-bind-text"), {
      target: { value: "producer.text" },
    });
    expect(onBind).toHaveBeenCalledWith("rich", "text", "producer", "text");
  });

  it("shows recorded values and artifact availability in a read-only run", () => {
    const recordedText = "First line\n\nSecond line with a literal \\n";
    render(<NodeInspector nodeId="rich" workflow={WORKFLOW} opsMap={OPS_MAP} readOnly
      runState={{...RUN_STATE, recorded_ports: [
        {node_id: "rich", direction: "input", port: "mode", status: "consumed", value: {kind: "scalar", value: "original"}},
        {node_id: "rich", direction: "input", port: "text", status: "consumed", value: {kind: "scalar", value: recordedText}},
        {node_id: "rich", direction: "input", port: "old_port", status: "submitted", value: false},
        {node_id: "rich", direction: "output", port: "report", status: "cleaned_up", value: {kind: "file", sha256: "saved-digest"}},
      ]}} />);
    expect(screen.getByTestId("inspector-port-mode")).toHaveTextContent("consumed · original");
    const value = screen.getByText("consumed · First line Second line with a literal \\n");
    expect(value).toHaveClass("whitespace-pre-wrap");
    expect(value.textContent).toContain(`consumed · ${recordedText}`);
    expect(screen.getByTestId("inspector-port-old_port")).toHaveTextContent("submitted · false");
    expect(screen.getByTestId("inspector-output-report")).toHaveTextContent("cleaned up ·");
    expect(screen.queryByTestId("inspector-preview-output-report")).toBeNull();
  });

  it("triggers artifact preview for completed node outputs", () => {
    const onPreview = vi.fn();

    render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        runState={RUN_STATE}
        onPreviewArtifact={onPreview}
      />,
    );

    fireEvent.click(screen.getByTestId("inspector-preview-output-report"));
    expect(onPreview).toHaveBeenCalledWith({
      title: "rich.report",
      url: "/api/v1/runs/20261118_003000_123456/nodes/rich/outputs/report",
      mediaType: "text/markdown",
      filename: "rich-report",
      outputKind: "file",
    });

    fireEvent.click(screen.getByTestId("inspector-preview-output-summary"));
    expect(onPreview).toHaveBeenCalledWith({
      title: "rich.summary",
      url: "/api/v1/runs/20261118_003000_123456/nodes/rich/outputs/summary",
      mediaType: "application/json",
      filename: "rich-summary.json",
      outputKind: "scalar",
    });
  });

  it("inspects a node that was removed from workflow but exists in run snapshot", () => {
    const wfWithoutRich: Workflow = {
      ...WORKFLOW,
      nodes: {
        producer: WORKFLOW.nodes!.producer,
      },
    };

    const runDiff = {
      nodeId: "rich",
      status: "new_in_run" as const,
      opChanged: false,
      runOp: "pack/mod:RichOp",
      changedInputs: {},
    };

    render(
      <NodeInspector
        nodeId="rich"
        workflow={wfWithoutRich}
        opsMap={OPS_MAP}
        runState={RUN_STATE}
        nodeDiff={runDiff}
      />,
    );

    expect(screen.getByText("Properties of Rich Op")).toBeDefined();
    expect(screen.getByTestId("inspector-node-diff")).toBeDefined();
    expect(
      screen.getByText(
        "This operation was executed in this run, but is not present in the current workflow.",
      ),
    ).toBeDefined();

    const titleInput = screen.getByTestId("inspector-node-title");
    expect(titleInput).toBeDisabled();
  });

  it("renders modified diff with Editor as newer (- Run baseline, + Editor current)", () => {
    const modifiedDiff = {
      nodeId: "rich",
      status: "modified" as const,
      opChanged: true,
      editorOp: "pack/mod:RichOp",
      runOp: "pack/mod:RichOpV2",
      changedInputs: {
        mode: {
          portName: "mode",
          editorValue: "fast",
          runValue: "accurate",
        },
      },
    };

    render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        runState={RUN_STATE}
        nodeDiff={modifiedDiff}
      />,
    );

    expect(screen.getByTestId("inspector-node-diff")).toBeDefined();
    expect(screen.getByText("Editor Changes vs. Run")).toBeDefined();
    expect(screen.getByText("- Run op: pack/mod:RichOpV2")).toBeDefined();
    expect(screen.getByText("+ Editor op: pack/mod:RichOp")).toBeDefined();
    expect(screen.getByText('- Run: "accurate"')).toBeDefined();
    expect(screen.getByText('+ Editor: "fast"')).toBeDefined();
  });

  it("inspects a selected stage, allows editing title and toggling approval gate", () => {
    const handleUpdateStage = vi.fn();
    const handleDeleteStage = vi.fn();
    const handleReorderStages = vi.fn().mockReturnValue({ success: true });

    render(
      <NodeInspector
        nodeId={undefined}
        selectedStageId="s1"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        onUpdateStage={handleUpdateStage}
        onDeleteStage={handleDeleteStage}
        onReorderStages={handleReorderStages}
      />,
    );

    expect(screen.getByTestId("stage-inspector")).toBeDefined();
    expect(screen.getByText("Stage: Stage 1")).toBeDefined();

    // Title editing
    const titleInput = screen.getByTestId("inspector-stage-title");
    fireEvent.change(titleInput, { target: { value: "User Input" } });
    expect(handleUpdateStage).toHaveBeenCalledWith("s1", {
      title: "User Input",
    });

    // Approval gate checkbox
    const gateCheckbox = screen.getByTestId("inspector-stage-gate-checkbox");
    fireEvent.click(gateCheckbox);
    expect(handleUpdateStage).toHaveBeenCalledWith("s1", {
      require_approval: true,
    });

    // Reorder stage
    const moveLaterBtn = screen.getByTestId("btn-stage-move-later");
    fireEvent.click(moveLaterBtn);
    expect(handleReorderStages).toHaveBeenCalled();
  });

  it("allows adding a new stage from Workflow Properties", () => {
    const handleAddStage = vi.fn();

    render(
      <NodeInspector
        nodeId={undefined}
        selectedStageId={undefined}
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        onAddStage={handleAddStage}
      />,
    );

    expect(screen.getByText("Properties of inspector_test")).toBeDefined();

    // Click Add Stage
    const addStageBtn = screen.getByTestId("btn-add-stage-workflow");
    fireEvent.click(addStageBtn);

    const input = screen.getByTestId("input-new-stage-title");
    fireEvent.change(input, { target: { value: "Processing Stage" } });

    const submitBtn = screen.getByTestId("btn-submit-add-stage");
    fireEvent.click(submitBtn);

    expect(handleAddStage).toHaveBeenCalledWith(
      "processing_stage",
      "Processing Stage",
      { requireApproval: false },
    );
  });

  it("allows reordering stages directly from Workflow Properties", () => {
    const handleReorderStages = vi.fn().mockReturnValue({ success: true });

    render(
      <NodeInspector
        nodeId={undefined}
        selectedStageId={undefined}
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        onReorderStages={handleReorderStages}
      />,
    );

    const moveDownBtn = screen.getByTestId("btn-workflow-stage-move-down-s1");
    fireEvent.click(moveDownBtn);
    expect(handleReorderStages).toHaveBeenCalledWith(["s2", "s1"]);
  });

  it("renders help icon and tooltip for inputs with a description", () => {
    const opsWithHelp = {
      ...OPS_MAP,
      "pack/mod:RichOp": {
        ...OPS_MAP["pack/mod:RichOp"],
        inputs: [
          {
            ...OPS_MAP["pack/mod:RichOp"].inputs[0],
            description: "Detailed input text description for LLM prompt.",
          },
          ...OPS_MAP["pack/mod:RichOp"].inputs.slice(1),
        ],
      },
    };

    render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={opsWithHelp}
      />,
    );

    const helpIcon = screen.getByTestId("inspector-port-help-text");
    expect(helpIcon).toBeDefined();
    expect(helpIcon).toHaveAttribute(
      "title",
      "Detailed input text description for LLM prompt.",
    );
  });

  it("supports adding and removing dynamic extra input ports when allow_extra_inputs is true (Task 3.3)", () => {
    const handleUpdateNodeSpec = vi.fn();
    const opsWithExtra = {
      ...OPS_MAP,
      "pack/mod:VariadicOp": {
        id: "pack/mod:VariadicOp",
        pack: "pack",
        module: "mod",
        name: "VariadicOp",
        kind: "class" as const,
        title: "Variadic Op",
        category: "Demo",
        cacheable: true,
        side_effects: "none" as const,
        description: "Op accepting extra inputs.",
        inputs: [],
        outputs: [],
        allow_extra_inputs: true,
        extra_inputs_type: {
          name: "tracks",
          type: "file" as const,
          media: "audio/wav",
          options: null,
          min: null,
          max: null,
          step: null,
          nullable: false,
          required: false,
          default: null,
        },
        source: "mod.py",
        valid: true,
        error: null,
      },
    };

    const wf: Workflow = {
      version: 1,
      name: "variadic_test",
      nodes: {
        var_node: {
          op: "pack/mod:VariadicOp",
          stage: "s1",
          inputs: {
            track_1: "audio1.wav",
          },
        },
      },
      stages: {
        s1: { title: "Stage 1", require_approval: false },
      },
    };

    render(
      <NodeInspector
        nodeId="var_node"
        workflow={wf}
        opsMap={opsWithExtra}
        onUpdateNodeSpec={handleUpdateNodeSpec}
      />,
    );

    // Dynamic port track_1 should be rendered with extra badge and remove button
    expect(screen.getByText("track_1")).toBeInTheDocument();
    expect(screen.getByText("extra")).toBeInTheDocument();
    const removeBtn = screen.getByTestId("inspector-remove-extra-track_1");
    expect(removeBtn).toBeInTheDocument();

    // Clicking remove should delete the port
    fireEvent.click(removeBtn);
    expect(handleUpdateNodeSpec).toHaveBeenCalled();

    // Add input button is visible
    const addInputBtn = screen.getByTestId("btn-add-extra-input");
    expect(addInputBtn).toBeInTheDocument();
    fireEvent.click(addInputBtn);

    // Form is displayed
    const inputField = screen.getByTestId("input-new-extra-port-name");
    const submitBtn = screen.getByTestId("btn-submit-add-extra-input");

    // Invalid snake_case
    fireEvent.change(inputField, { target: { value: "Track 2" } });
    fireEvent.click(submitBtn);
    expect(screen.getByText("Port name must be snake_case (e.g. track_1)")).toBeInTheDocument();

    // Valid snake_case
    fireEvent.change(inputField, { target: { value: "track_2" } });
    fireEvent.click(submitBtn);
    expect(handleUpdateNodeSpec).toHaveBeenCalled();
  });

  it("renders per-node warnings in PropertiesBar", () => {
    const runWithWarnings: RunState = {
      ...RUN_STATE,
      status: "WAITING_FOR_USER",
      nodes: {
        ...RUN_STATE.nodes,
        rich: {
          ...RUN_STATE.nodes.rich,
          status: "WAITING_FOR_USER",
          warnings: ["Detected French language (lang=fr)"],
        },
      },

    };

    render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        runState={runWithWarnings}
        readOnly={true}
      />,
    );

    expect(screen.getByTestId("inspector-warnings-badge")).toBeInTheDocument();
    expect(screen.getByTestId("inspector-node-warnings")).toBeInTheDocument();
    expect(
      screen.getByText("Detected French language (lang=fr)"),
    ).toBeInTheDocument();
  });

  it("displays write (external) badge in PropertiesBar when op declares side_effects === 'write'", () => {
    const opsWithWrite: Record<string, OpEntry> = {
      ...OPS_MAP,
      "pack/mod:SendWebhook": {
        id: "pack/mod:SendWebhook",
        pack: "pack",
        module: "mod",
        name: "SendWebhook",
        kind: "class",
        title: "Send Webhook",
        category: "Network",
        cacheable: false,
        side_effects: "write",
        description: "Posts external webhook.",
        inputs: [],
        outputs: [],
        allow_extra_inputs: false,
        source: "mod.py",
        valid: true,
        error: null,
      },
    };
    const wf: Workflow = {
      version: 1,
      name: "write_inspector_test",
      nodes: {
        hook: { op: "pack/mod:SendWebhook", stage: "main", inputs: {} },
      },
    };

    render(<NodeInspector nodeId="hook" workflow={wf} opsMap={opsWithWrite} />);
    expect(screen.getByTestId("inspector-side-effects")).toHaveTextContent(
      "write (external)",
    );
  });

  it("skips fetch for binary, directory, and >2 MiB text outputs, showing directory summary with Preview and Download .zip", () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const opsWithArtifacts: Record<string, OpEntry> = {
      ...OPS_MAP,
      "pack/mod:ArtifactOp": {
        id: "pack/mod:ArtifactOp",
        pack: "pack",
        module: "mod",
        name: "ArtifactOp",
        kind: "class",
        title: "Artifact Op",
        category: "Demo",
        cacheable: true,
        side_effects: "none",
        description: "Produces binary, archive, directory, and oversized text outputs.",
        inputs: [],
        outputs: [
          { name: "deck", type: "file", media: null },
          { name: "archive", type: "file", media: null },
          { name: "raw_blob", type: "file", media: "application/octet-stream" },
          { name: "bundle", type: "directory", media: null },
          { name: "huge_bundle", type: "directory", media: null },
          { name: "big_log", type: "file", media: "text/plain" },
        ],
        allow_extra_inputs: false,
        source: "mod.py",
        valid: true,
        error: null,
      },
    };
    const wf: Workflow = {
      version: 1,
      name: "artifact_guard_test",
      nodes: {
        art: { op: "pack/mod:ArtifactOp", stage: "main", inputs: {} },
      },
    };
    const run: RunState = {
      ...RUN_STATE,
      nodes: {
        art: {
          node_id: "art",
          status: "SUCCESS",
          cache_hit: false,
          attempt: 1,
          warnings: [],
        },
      },
      recorded_ports: [
        {
          node_id: "art",
          direction: "output",
          port: "deck",
          status: "produced",
          value: { kind: "file", sha256: "a".repeat(64), filename: "slides.pptx", size_bytes: 4096 },
        },
        {
          node_id: "art",
          direction: "output",
          port: "archive",
          status: "produced",
          value: { kind: "file", sha256: "b".repeat(64), filename: "bundle.zip", size_bytes: 8192 },
        },
        {
          node_id: "art",
          direction: "output",
          port: "raw_blob",
          status: "produced",
          value: {
            kind: "file",
            sha256: "c".repeat(64),
            filename: "weights.dat",
            media: "application/octet-stream",
            size_bytes: 1024,
          },
        },
        {
          node_id: "art",
          direction: "output",
          port: "bundle",
          status: "produced",
          value: {
            kind: "directory",
            tree_sha256: "d".repeat(64),
            entries: [
              { path: "a.txt", sha256: "1".repeat(64), size_bytes: 512 },
              { path: "b.txt", sha256: "2".repeat(64), size_bytes: 1536 },
            ],
          },
        },
        {
          node_id: "art",
          direction: "output",
          port: "huge_bundle",
          status: "produced",
          value: {
            kind: "directory",
            tree_sha256: "f".repeat(64),
            entries: [
              {
                path: "big.bin",
                sha256: "3".repeat(64),
                size_bytes: 200 * 1024 * 1024 + 1,
              },
            ],
          },
        },
        {
          node_id: "art",
          direction: "output",
          port: "big_log",
          status: "produced",
          value: {
            kind: "file",
            sha256: "e".repeat(64),
            filename: "huge.log",
            media: "text/plain",
            size_bytes: 2 * 1024 * 1024 + 1,
          },
        },
      ],
    };

    render(
      <NodeInspector
        nodeId="art"
        workflow={wf}
        opsMap={opsWithArtifacts}
        runState={run}
        readOnly={true}
        onPreviewArtifact={vi.fn()}
      />,
    );

    expect(fetchSpy).not.toHaveBeenCalled();

    for (const port of ["deck", "archive", "raw_blob", "big_log"]) {
      expect(screen.queryByTestId(`inspector-preview-output-${port}`)).toBeNull();
      expect(screen.queryByTestId(`inline-output-preview-art.${port}`)).toBeNull();
      const dl = screen.getByTestId(`inspector-download-output-${port}`);
      expect(dl).toHaveAttribute(
        "href",
        `/api/v1/runs/${RUN_STATE.id}/nodes/art/outputs/${port}?download=1`,
      );
    }
    expect(screen.getByTestId("inspector-download-output-deck")).toHaveAttribute(
      "download",
      "slides.pptx",
    );
    expect(screen.getAllByText("Binary file cannot be previewed.")).toHaveLength(3);
    expect(
      screen.getByText("File exceeds 2 MiB preview limit."),
    ).toBeInTheDocument();

    // Directory output shows Preview + Download .zip and compact summary (no InlineOutputPreview fetch)
    expect(screen.queryByTestId("inline-output-preview-art.bundle")).toBeNull();
    expect(screen.getByTestId("inspector-preview-output-bundle")).toBeInTheDocument();
    const bundleDl = screen.getByTestId("inspector-download-output-bundle");
    expect(bundleDl).toHaveAttribute(
      "href",
      `/api/v1/runs/${RUN_STATE.id}/nodes/art/outputs/bundle?download=1`,
    );
    expect(bundleDl).toHaveAttribute("download", "bundle.zip");
    expect(bundleDl).toHaveTextContent("Download .zip");
    expect(screen.getByTestId("inspector-directory-summary-bundle")).toHaveTextContent(
      "2 files · 2 KiB",
    );

    // >200 MiB directory keeps Preview enabled and disables Download .zip
    expect(screen.getByTestId("inspector-preview-output-huge_bundle")).toBeInTheDocument();
    const hugeDl = screen.getByTestId("inspector-download-output-huge_bundle");
    expect(hugeDl).toBeDisabled();
    expect(hugeDl).toHaveAttribute(
      "title",
      "Directory exceeds 200 MiB .zip download limit",
    );
    expect(screen.getByTestId("inspector-directory-summary-huge_bundle")).toHaveTextContent(
      "1 file · 200 MiB",
    );

    fetchSpy.mockRestore();
  });

  it("resizes docked PropertiesBar, persists width in localStorage, resets on double-click, and disables sash when inline (FEAT-UI-8)", () => {
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: 1400,
    });

    const { rerender, unmount } = render(
      <NodeInspector nodeId="rich" workflow={WORKFLOW} opsMap={OPS_MAP} />,
    );

    const inspector = screen.getByTestId("node-inspector");
    const handle = screen.getByTestId("properties-resize-handle");
    expect(handle).toHaveAttribute("role", "separator");
    expect(handle).toHaveAttribute("aria-orientation", "vertical");
    expect(handle).toHaveAttribute("aria-label", "Resize properties pane");
    expect(inspector.style.width).toBe("340px");

    // Drag left by 80px -> width increases from 340 to 420
    fireEvent.pointerDown(handle, { button: 0, clientX: 1000 });
    fireEvent.pointerMove(window, { clientX: 920 });
    fireEvent.pointerUp(window);

    expect(inspector.style.width).toBe("420px");
    expect(window.localStorage.getItem("plynx:ui:propertiesWidth")).toBe("420");

    // Clamp max width: Math.min(720, Math.floor(1400 * 0.45)) = 630
    fireEvent.pointerDown(handle, { button: 0, clientX: 920 });
    fireEvent.pointerMove(window, { clientX: 100 });
    fireEvent.pointerUp(window);
    expect(inspector.style.width).toBe("630px");

    // Clamp min width: 280
    fireEvent.pointerDown(handle, { button: 0, clientX: 500 });
    fireEvent.pointerMove(window, { clientX: 1200 });
    fireEvent.pointerUp(window);
    expect(inspector.style.width).toBe("280px");

    // Remounting StageInspectorPanel reads persisted width from localStorage
    unmount();
    window.localStorage.setItem("plynx:ui:propertiesWidth", "410");
    const { rerender: rerender2 } = render(
      <NodeInspector
        nodeId={undefined}
        selectedStageId="s1"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
      />,
    );
    const stageInspector = screen.getByTestId("stage-inspector");
    expect(stageInspector.style.width).toBe("410px");

    // Double-click sash resets to 340px
    fireEvent.doubleClick(screen.getByTestId("properties-resize-handle"));
    expect(stageInspector.style.width).toBe("340px");
    expect(window.localStorage.getItem("plynx:ui:propertiesWidth")).toBe("340");

    // Inline mode (narrow Stepper fallback) omits sash and fixed pixel width
    rerender2(
      <NodeInspector
        inline={true}
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
      />,
    );
    expect(screen.queryByTestId("properties-resize-handle")).toBeNull();
    expect(screen.getByTestId("node-inspector").style.width).toBe("");
    void rerender;
  });

  it("caps InlineOutputPreview with HTTP Range (2048B / 400 chars / 8 lines), renders short scalars compactly, and triggers Preview full output (FEAT-UI-9)", async () => {
    expect(INLINE_PREVIEW_MAX_BYTES).toBe(2048);
    expect(INLINE_PREVIEW_MAX_CHARS).toBe(400);
    expect(INLINE_PREVIEW_MAX_LINES).toBe(8);

    const tenLines = Array.from({ length: 10 }, (_, idx) => `Line ${idx + 1}`).join("\n");
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockImplementation((input) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      if (url.endsWith("/outputs/summary")) {
        return Promise.resolve(
          new Response(JSON.stringify({ kind: "scalar", value: "short-ok" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return Promise.resolve(
        new Response(tenLines, {
          status: 206,
          headers: {
            "Content-Type": "text/markdown",
            "Content-Range": "bytes 0-120/4096",
          },
        }),
      );
    });

    const onPreview = vi.fn();
    render(
      <NodeInspector
        nodeId="rich"
        workflow={WORKFLOW}
        opsMap={OPS_MAP}
        runState={{
          ...RUN_STATE,
          recorded_ports: [
            {
              node_id: "rich",
              direction: "output",
              port: "summary",
              status: "produced",
              value: { kind: "scalar", value: "short-ok" },
            },
            {
              node_id: "rich",
              direction: "output",
              port: "report",
              status: "produced",
              value: {
                kind: "file",
                sha256: "f".repeat(64),
                filename: "report.md",
                media: "text/markdown",
                size_bytes: 4096,
              },
            },
          ],
        }}
        readOnly={true}
        onPreviewArtifact={onPreview}
      />,
    );

    // Both fetches send Range: bytes=0-2047
    await waitFor(() => {
      expect(screen.getByTestId("inline-output-preview-rich.summary")).toHaveTextContent("short-ok");
      expect(screen.getByTestId("inline-output-preview-rich.report")).toBeInTheDocument();
    });

    for (const [, init] of fetchSpy.mock.calls) {
      expect((init?.headers as Record<string, string>)?.Range).toBe("bytes=0-2047");
    }

    // Short scalar primitive is rendered as compact 1-line pill without expand button
    expect(screen.queryByTestId("inline-preview-expand-rich.summary")).toBeNull();

    // 10-line / 4096-byte report is capped at 8 lines (Line 9 and Line 10 excluded) and shows "Preview full output"
    const reportPreview = screen.getByTestId("inline-output-preview-rich.report");
    expect(reportPreview).toHaveTextContent("Line 8");
    expect(reportPreview).not.toHaveTextContent("Line 9");

    const expandBtn = screen.getByTestId("inline-preview-expand-rich.report");
    expect(expandBtn).toHaveTextContent("Preview full output");
    fireEvent.click(expandBtn);
    expect(onPreview).toHaveBeenCalledWith(
      expect.objectContaining({
        title: "rich.report",
        filename: "report.md",
        sizeBytes: 4096,
      }),
    );

    fetchSpy.mockRestore();
  });
});

it("promotes pinned defaults, preserves editable literal presets, edits labels in both inspectors and unpins from the stage", () => {
  function Editor({ stage = false, readOnly = false }) {
    const [wf, setWf] = useState<Workflow>({
      ...WORKFLOW, nodes: { ...WORKFLOW.nodes, rich: {
        ...WORKFLOW.nodes!.rich, inputs: { text: "$producer.text", count: 0 },
      } },
    });
    return <NodeInspector workflow={wf} opsMap={OPS_MAP} nodeId={stage ? undefined : "rich"}
      selectedStageId={stage ? "s2" : undefined} readOnly={readOnly} runState={readOnly ? RUN_STATE : undefined}
      onUpdateNodeSpec={(nid, updater) => setWf(old => ({ ...old, nodes: { ...old.nodes, [nid]: updater(old.nodes![nid]) } }))}
      onToggleStagePort={(...args) => setWf(old => toggleStagePortInWorkflow(old, ...args))}
      onUpdateStageFieldLabel={(...args) => setWf(old => updateStageFieldLabelInWorkflow(old, ...args))} />;
  }
  const { rerender } = render(<Editor />);
  const rowOrder = () => screen.getAllByTestId(/^inspector-port-(text|mode|count|enabled|config)$/)
    .map(el => el.getAttribute("data-testid")?.replace("inspector-port-", ""));
  expect(rowOrder()).toEqual(["text", "count", "mode", "enabled", "config"]);
  expect(screen.getByText("Optional defaults (3)")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "Expose text in stage inputs" })).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Expose mode in stage inputs" }));
  fireEvent.click(screen.getByRole("button", { name: "Expose count in stage inputs" }));
  expect(rowOrder()).toEqual(["text", "mode", "count", "enabled", "config"]);
  expect(screen.getByText("Optional defaults (2)")).toBeInTheDocument();
  expect(screen.getAllByText("Stage input")).toHaveLength(2);
  expect(screen.getByTestId("inspector-star-input-mode")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("inspector-star-input-count")).toHaveAttribute("aria-pressed", "true");
  expect(screen.getByTestId("inspector-input-mode")).toBeInTheDocument();
  expect(screen.getByTestId("inspector-input-count")).toHaveValue(0);
  fireEvent.change(screen.getByTestId("inspector-input-count"), { target: { value: "84" } });
  expect(screen.getByTestId("inspector-input-count")).toHaveValue(84);
  expect(screen.getByTestId("inspector-star-input-count")).toHaveAttribute("aria-pressed", "true");
  fireEvent.change(screen.getByTestId("inspector-stage-input-label-mode"), { target: { value: "Review mode" } });
  fireEvent.click(screen.getByRole("button", { name: "Feature summary in stage outputs" }));
  expect(screen.getByTestId("inspector-star-output-summary")).toHaveAttribute("aria-pressed", "true");
  rerender(<Editor stage />);
  expect(screen.getByLabelText("Stage input label for $rich.mode")).toHaveValue("Review mode");
  fireEvent.change(screen.getByLabelText("Stage output label for $rich.summary"), { target: { value: " Report title " } });
  fireEvent.click(screen.getByRole("button", { name: "Remove $rich.mode from stage inputs" }));
  fireEvent.click(screen.getByRole("button", { name: "Remove $rich.count from stage inputs" }));
  rerender(<Editor />);
  expect(screen.getByTestId("inspector-input-count")).toHaveValue(84);
  expect(screen.getByTestId("inspector-stage-output-label-summary")).toHaveValue("Report title");
  expect(screen.getByTestId("inspector-star-input-mode")).toHaveAttribute("aria-pressed", "false");
  fireEvent.click(screen.getByRole("button", { name: "Remove summary from stage outputs" }));
  rerender(<Editor stage />);
  expect(screen.getByText(/Star ports on an operation/)).toBeInTheDocument();
  rerender(<Editor readOnly />);
  expect(screen.queryByText(/Optional defaults/)).not.toBeInTheDocument();
  expect(screen.queryByTestId(/^inspector-star-/)).not.toBeInTheDocument();
});

it("removes a stale stage field from the selected stage without pinning it in the node's current stage", () => {
  const onToggle = vi.fn();
  const onUpdate = vi.fn();
  const workflow = {
    ...WORKFLOW,
    stages: { ...WORKFLOW.stages, s1: { outputs: [{ ref: "$rich.summary" }, { ref: "$producer.text" }] } },
  };
  render(<NodeInspector nodeId={undefined} selectedStageId="s1" workflow={workflow} opsMap={OPS_MAP}
    onUpdateStage={onUpdate} onToggleStagePort={onToggle} />);
  fireEvent.click(screen.getByRole("button", { name: "Remove $rich.summary from stage outputs" }));
  expect(onToggle).not.toHaveBeenCalled();
  expect(onUpdate).toHaveBeenCalledWith("s1", { outputs: [{ ref: "$producer.text" }] });
});
