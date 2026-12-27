import { spawn, type ChildProcess } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { test, expect } from "@playwright/test";
import { createInitialRunState } from "../src/api/reducer";
import type { RunState } from "../src/api/types.gen";

async function waitForHealth(baseUrl: string, timeoutMs = 15000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    try {
      const res = await fetch(`${baseUrl}/health`);
      if (res.ok) return;
    } catch {
      // Server not ready yet
    }
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`Timed out waiting for ${baseUrl}/health`);
}

function startPlynxServer(workspaceRoot: string, port: number): ChildProcess {
  const binPath =
    process.platform === "win32"
      ? path.join(workspaceRoot, ".venv", "Scripts", "plynx.exe")
      : path.join(workspaceRoot, ".venv", "bin", "plynx");
  return spawn(binPath, ["ui", "--no-browser", "--port", String(port)], {
    cwd: workspaceRoot,
    stdio: "ignore",
  });
}

async function stopProcess(proc: ChildProcess | null, signal: NodeJS.Signals = "SIGTERM"): Promise<void> {
  if (!proc || proc.exitCode !== null) return;
  await new Promise<void>((resolve) => {
    proc.once("exit", () => resolve());
    proc.kill(signal);
    setTimeout(resolve, 3000);
  });
}

test.describe("PLynx UI Smoke Test", () => {
  test("Task 6.1: renders navbar and navigates between Workflows and Runs", async ({ page }) => {
    // 1. Visit root (defaults to Workflows)
    await page.goto("/");

    // 2. Navbar is rendered
    await expect(page.locator("header")).toBeVisible();
    await expect(page.getByRole("link", { name: "PLynx" })).toBeVisible();

    // 3. Default view is Workflows
    await expect(
      page.getByPlaceholder("Search workflows by name or file path..."),
    ).toBeVisible();
    await expect(page.getByText("examples/workflows/foo_or_woo.yaml")).toBeVisible();

    // 4. Click Runs nav link
    await page.getByRole("link", { name: "Runs", exact: true }).click();
    await expect(page).toHaveURL(/.*#\/runs/);
    await expect(page.getByPlaceholder("Filter by title, run ID or workflow...")).toBeVisible();

    // 5. Click Workflows nav link to return
    await page.getByRole("link", { name: "Workflows", exact: true }).click();
    await expect(page).toHaveURL(/.*#\/workflows/);
    await expect(
      page.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml"),
    ).toBeVisible();
  });

  test("Task 6.2 - 6.5 & 6.7: launches workflow, interacts with Stepper, Checkpoint card, Logs panel, and Previews", async ({ page }) => {
    await page.goto("/#/workflows");
    await expect(page.getByText("examples/workflows/foo_or_woo.yaml")).toBeVisible();

    const descriptors = await page.request.get("/api/v1/workflows/examples/workflows/foo_or_woo.yaml/stage-fields");
    expect(descriptors.ok()).toBe(true);
    expect(await descriptors.json()).toEqual([
      {
        stage_id: "ask", inputs: [],
        outputs: [expect.objectContaining({ ref: "$pick.choice", label: "Selected answer" })],
      },
      { stage_id: "print", inputs: [], outputs: [] },
    ]);

    // Click "Run" on the foo_or_woo workflow
    const fooCard = page.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml");
    await fooCard.getByRole("button", { name: "Run" }).click();
    await expect(page).toHaveURL(/.*#\/workflows\/examples\/workflows\/foo_or_woo\.yaml/);

    // Form is displayed
    await expect(page.getByRole("heading", { name: "foo_or_woo" })).toBeVisible();
    await expect(page.getByText("Path: examples/workflows/foo_or_woo.yaml")).toBeVisible();

    // Launch the run
    await page.getByRole("button", { name: "Start Run" }).click();

    // Navigates to /runs/<run_id>
    await expect(page).toHaveURL(/.*#\/runs\/[0-9a-zA-Z_-]+/);

    // Task 6.3: Stepper view elements are visible
    await expect(page.getByText("Overall Progress")).toBeVisible();
    await expect(page.getByRole("heading", { name: "1. Ask" })).toBeVisible();
    const askStage = page.getByTestId("stage-card-ask");
    const pickNode = askStage.getByRole("button", { name: /^pick / });

    // Task 6.5: Wait for Checkpoint card to appear when node pauses at AskFooOrWoo
    const checkpointCard = page.getByTestId("checkpoint-card-cp_0");
    await expect(checkpointCard).toBeVisible({ timeout: 10000 });
    await expect(checkpointCard.getByText("Please answer: foo or woo?", { exact: true })).toBeVisible();

    // Select option "foo" and submit to answer the checkpoint
    const fooRadio = checkpointCard.getByRole("radio", { name: "foo", exact: true });
    await expect(fooRadio).toBeVisible();
    await fooRadio.check();
    await checkpointCard.getByRole("button", { name: "Submit Answers" }).click();

    // Checkpoint card disappears on checkpoint_resolved!
    await expect(checkpointCard).not.toBeVisible({ timeout: 10000 });
    await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS", { timeout: 10000 });

    // Frontier stage ('print') is open while earlier completed stage ('ask') auto-collapses with output count
    await expect(page.getByTestId("stage-card-print")).toHaveAttribute("open");
    await expect(askStage).not.toHaveAttribute("open");
    await expect(askStage.getByText("1 output", { exact: true })).toBeVisible();
    await askStage.locator("> summary").click();
    await expect(askStage).toHaveAttribute("open");
    await expect(askStage.getByRole("link", { name: "Download Selected answer" })).toBeVisible();

    // Operation selection opens Inputs and the bottom log pane.
    await askStage.getByText("Technical details", { exact: true }).click();
    await pickNode.click();
    const inspector = page.getByTestId("node-inspector");
    await expect(inspector.getByTestId("properties-resize-handle")).toBeVisible();
    await expect(inspector.getByRole("button", { name: "Inputs", exact: true })).toHaveAttribute("aria-pressed", "true");
    const logs = page.getByTestId("logs-panel");
    await expect(logs).toBeVisible();
    await expect(logs.getByTestId("logs-resize-handle")).toBeVisible();
    await expect(inspector.getByTestId("logs-panel")).toHaveCount(0);
    await expect(logs.getByRole("tab", { name: "All" })).toHaveAttribute("aria-selected", "true");
    await expect(logs.getByText("--- attempt 2 ---", { exact: true })).toBeVisible();
    await expect(page.getByRole("button", { name: "Download" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Copy" })).toBeVisible();

    await inspector.getByRole("button", { name: "Outputs", exact: true }).click();
    await expect(logs).toBeVisible();
    await logs.getByRole("button", { name: "Close logs" }).click();
    await expect(logs).toHaveCount(0);

    // Preview the selected operation’s output.
    const previewBtn = page.getByTestId("inspector-preview-output-choice");
    await expect(previewBtn).toBeVisible({ timeout: 5000 });
    await previewBtn.click();
    await expect(page.getByTestId("artifact-preview-dialog")).toBeVisible();
    await page.getByRole("button", { name: "Close dialog" }).click();
    await expect(page.getByTestId("artifact-preview-dialog")).not.toBeVisible();
    await expect(previewBtn).toBeFocused();
  });

  test("runs the stage example from launch review through featured results", async ({ page }) => {
    await page.goto("/#/editor/examples/workflows/stage_example.yaml");
    await page.getByRole("tab", { name: "Stepper" }).click();
    const draftCompose = page.getByTestId("stage-card-compose");
    const draftFinish = page.getByTestId("stage-card-finish");
    const fields = draftCompose.getByRole("region", { name: "Inputs" }).getByRole("textbox");
    await expect(fields).toHaveCount(2);
    await expect(fields.nth(0)).toHaveAccessibleName("Message *");
    await expect(fields.nth(0)).toHaveValue("");
    await expect(fields.nth(0)).toBeDisabled();
    await expect(fields.nth(1)).toHaveAccessibleName("Suffix");
    await expect(fields.nth(1)).toHaveValue(" ");
    await expect(draftCompose.getByText("1 space", { exact: true })).toBeVisible();
    await expect(draftCompose.getByRole("heading", { name: "Inputs" })).toHaveCSS("font-size", "12px");
    await expect(draftFinish.getByLabel("Ending", { exact: true })).toBeDisabled();
    await expect(draftCompose.locator("details")).not.toHaveAttribute("open");
    await draftCompose.getByText("Technical details").click();
    await expect(draftCompose.getByText("join", { exact: true })).toBeVisible();
    await expect(draftCompose.getByText("NOT IN RUN")).toHaveCount(0);
    await draftFinish.getByText("Technical details").click();
    await draftFinish.getByRole("button", { name: /^end / }).click();
    const draftInspector = page.getByTestId("node-inspector");
    await expect(draftInspector.getByTestId("inspector-ref-a")).toHaveText("$join.text");
    await draftInspector.getByText("Operation definition").click();
    await expect(draftInspector.getByText("standard_io/text:Concat", { exact: true })).toBeVisible();
    await draftInspector.getByRole("button", { name: "Close operation inspector" }).click();

    await page.getByTestId("btn-run-workflow").click();
    const launch = page.getByTestId("run-inputs-modal");
    await expect(launch.getByLabel(/Suffix/)).toHaveValue(" ");
    await expect(launch.getByLabel(/Suffix/)).toBeEditable();
    await expect(launch.getByLabel(/Ending/)).toHaveCount(0);
    await expect(launch.getByRole("checkbox", { name: /Force re-run/ })).toBeVisible();
    await launch.getByLabel(/Message/).fill("Hello");
    await launch.getByRole("button", { name: "Start Run" }).click();

    const gate = page.getByTestId("stage-approval-card-finish");
    await expect(gate.getByLabel(/Ending/)).toHaveValue(" ");
    const compose = page.getByTestId("stage-card-compose");
    await expect(compose).not.toHaveAttribute("open");
    await expect(compose.getByText("1 output", { exact: true })).toBeVisible();
    await compose.locator("> summary").click();
    await expect(compose).toHaveAttribute("open");
    const submitted = compose.getByRole("region", { name: "Inputs" });
    await expect(submitted.getByText("Hello", { exact: true })).toBeVisible();
    await expect(submitted.locator("dd")).toHaveText(["Hello", "1 space · default"]);
    const draftResults = compose.getByRole("region", { name: "Outputs" });
    await expect(draftResults.getByText("Draft message", { exact: true })).toBeVisible();
    await expect(draftResults.getByText("Hello", { exact: true })).toBeVisible();

    await page.getByRole("tab", { name: "Graph" }).click();
    await gate.getByLabel(/Ending/).fill("!");
    await gate.getByRole("button", { name: "Start stage" }).click();
    await expect(page.getByTestId("run-mode-hud").getByText("SUCCESS", { exact: true })).toBeVisible();
    const finalResults = page.getByTestId("stage-run-content-finish").getByRole("region", { name: "Outputs" });
    await expect(finalResults.getByText("Message", { exact: true })).toBeVisible();
    await expect(finalResults.getByText("Hello !", { exact: true })).toBeVisible();

    const runId = new URLSearchParams(new URL(page.url()).hash.split("?")[1]).get("run_id");
    expect(runId).toBeTruthy();
    const response = await page.request.get(`/api/v1/runs/${runId}`);
    expect(response.ok()).toBe(true);
    const state = await response.json();
    expect(state.run_inputs).toEqual({ "join.a": "Hello", "join.b": " ", "end.b": "!" });
    expect(state.input_sources).toEqual({ "join.a": "stage", "join.b": "default", "end.b": "stage" });
  });

  test("preserves checkpoint line breaks in Stepper and Properties", async ({ page }) => {
    const runId = "multiline_checkpoint";
    const workflowPath = "examples/workflows/foo_or_woo.yaml";
    const question = "Review the proposal.\n\nApprove <draft> or suggest changes.\nKeep the literal \\n in the draft.";
    const option = "Approve\nContinue to the next stage";
    const run: RunState = {
      ...createInitialRunState(runId, workflowPath),
      status: "WAITING_FOR_USER",
      nodes: {
        pick: { node_id: "pick", status: "WAITING_FOR_USER", cache_hit: false, attempt: 1, warnings: [] },
      },
      checkpoints: [{
        occurrence_id: "pick.cp_0",
        node_id: "pick",
        checkpoint_id: "cp_0",
        question,
        questions: [],
        options: [option, "Suggest changes"],
        allow_freeform: false,
        created_at: 1,
      }],
      workflow_snapshot: {
        stages: { ask: { title: "Ask" } },
        nodes: { pick: { op: "standard_io/interactive:AskChoice", stage: "ask" } },
      },
    };
    await page.route(`**/api/v1/runs/${runId}`, route => route.fulfill({ json: run }));
    await page.route(`**/api/v1/runs/${runId}/stream*`, route => route.fulfill({ contentType: "text/event-stream", body: ": idle\n\n" }));
    await page.route("**/checkpoints/pick/cp_0/answer", route => route.fulfill({ status: 204 }));
    await page.goto(`/#/runs/${runId}`);

    const card = page.getByTestId("checkpoint-card-cp_0");
    const prompt = card.getByText(question, { exact: true });
    const choice = card.getByText(option, { exact: true });
    await expect(prompt).toHaveJSProperty("innerText", question);
    await expect(choice).toHaveJSProperty("innerText", option);

    await page.getByTestId("view-toggle-graph").click();
    const properties = page.getByRole("complementary", { name: "Stage properties" });
    await expect(properties.locator("p").filter({ hasText: question })).toHaveJSProperty("innerText", question);
    const review = properties.getByRole("button", { name: /^Review questions/ });
    await expect(review).toHaveJSProperty("innerText", `Review questions · ${question}`);
    await expect(review).toHaveCSS("max-height", "none");

    await choice.click();
    const answer = page.waitForRequest("**/checkpoints/pick/cp_0/answer");
    await card.getByRole("button", { name: "Submit Answers" }).click();
    expect((await answer).postDataJSON()).toMatchObject({ answer: option });
  });

  test("aligns stage fields and stacks them when the inspector narrows a running card", async ({ page }) => {
    const runId = "stepper_layout";
    const workflowPath = "examples/workflows/stage_example.yaml";
    const longLabel = "Portrait".repeat(11);
    const validatorId = "__stage_validator__render";
    const run: RunState = {
      ...createInitialRunState(runId, workflowPath),
      run_inputs: { "render.text": "Portrait image for review" },
      nodes: {
        render: { node_id: "render", status: "SUCCESS", cache_hit: false, attempt: 1, warnings: [] },
        [validatorId]: { node_id: validatorId, status: "RUNNING", cache_hit: false, attempt: 1, warnings: [] },
      },
      recorded_ports: [{
        node_id: "render", port: "file", direction: "output", status: "produced",
        value: { kind: "file", filename: "portrait.svg", media: "image/svg+xml" },
      }],
      workflow_snapshot: {
        stages: {
          render: {
            title: "Render artwork",
            inputs: [{ ref: "$render.text", label: "Prompt" }],
            outputs: [{ ref: "$render.file", label: longLabel }],
            validator: { op: "standard_io/agent:StageSupervisor", mode: "always" },
          },
          finish: { title: "Finish" },
        },
        nodes: {
          render: { op: "standard_io/demo:WriteText", stage: "render" },
          finish: { op: "standard_io/demo:Echo", stage: "finish" },
        },
      },
    };
    await page.route(`**/api/v1/runs/${runId}`, route => route.fulfill({ json: run }));
    await page.route(`**/api/v1/runs/${runId}/stream*`, route => route.fulfill({ contentType: "text/event-stream", body: ": idle\n\n" }));
    await page.route(`**/api/v1/runs/${runId}/nodes/render/logs/all*`, route => route.fulfill({ json: { entries: [], next_seq: 0, ordered: true } }));
    await page.route(`**/api/v1/runs/${runId}/nodes/render/logs/{stdout,stderr}*`, route => route.fulfill({ contentType: "text/plain", body: "" }));
    await page.route(`**/api/v1/runs/${runId}/nodes/render/outputs/file`, route => route.fulfill({
      contentType: "image/svg+xml",
      body: '<svg xmlns="http://www.w3.org/2000/svg" width="160" height="400"><rect width="160" height="400" fill="#2680eb"/><circle cx="80" cy="100" r="56" fill="#ebebeb"/></svg>',
    }));
    await page.setViewportSize({ width: 1030, height: 800 });
    await page.goto(`/#/editor/${workflowPath}?view=stepper&run_id=${runId}`);

    const stage = page.getByTestId("stage-card-render");
    const input = stage.getByText("Portrait image for review", { exact: true });
    const outputLabel = stage.getByText(longLabel, { exact: true });
    const thumbnail = stage.getByRole("img", { name: longLabel });
    const preview = stage.getByRole("button", { name: `Preview ${longLabel}` });
    await expect(stage.getByText("1 running", { exact: true })).toBeVisible();
    await expect(thumbnail).toHaveJSProperty("naturalHeight", 400);
    const imageBox = (await thumbnail.boundingBox())!;
    expect(imageBox.height).toBeLessThanOrEqual(160);
    expect(imageBox.width / imageBox.height).toBeCloseTo(160 / 400);
    expect((await input.boundingBox())!.x).toBe(imageBox.x);
    expect((await outputLabel.boundingBox())!.x).toBeLessThan(imageBox.x);
    expect((await preview.boundingBox())!.y).toBeGreaterThan(imageBox.y + imageBox.height);

    await preview.press("Enter");
    const dialog = page.getByRole("dialog", { name: longLabel });
    await expect(dialog.getByRole("button", { name: "Close dialog" })).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    await expect(preview).toBeFocused();
    await expect(preview).toHaveCSS("outline-style", "solid");

    await stage.getByText("Technical details", { exact: true }).press("Enter");
    const validator = stage.getByTestId("stage-validator-row-render");
    await expect(validator).toHaveCSS("animation-name", "stageValidatorGlow");
    await page.emulateMedia({ reducedMotion: "reduce" });
    await expect(validator).toHaveCSS("animation-name", "none");
    await expect(validator).toHaveCSS("outline-style", "solid");
    await stage.getByRole("button", { name: /^render / }).press("Enter");
    const inspector = page.getByTestId("node-inspector");
    await expect(inspector).toBeVisible();
    await expect(stage.getByTestId("node-inspector")).toHaveCount(0);
    const resizeHandle = inspector.getByTestId("properties-resize-handle");
    await expect(resizeHandle).toBeVisible();
    const handleBox = (await resizeHandle.boundingBox())!;
    await page.mouse.move(handleBox.x + handleBox.width / 2, handleBox.y + 80);
    await page.mouse.down();
    await page.mouse.move(handleBox.x - 90, handleBox.y + 80, { steps: 6 });
    await page.mouse.up();
    await expect.poll(async () => (await thumbnail.boundingBox())!.x).toBe((await outputLabel.boundingBox())!.x);
    expect((await thumbnail.boundingBox())!.y).toBeGreaterThan((await outputLabel.boundingBox())!.y);
    expect(await stage.evaluate(el => el.scrollWidth)).toBe(await stage.evaluate(el => el.clientWidth));

    const bar = page.getByTestId("run-mode-hud");
    const stepperBar = (await bar.boundingBox())!;
    expect((await page.locator(".stepper-workspace").boundingBox())!.y).toBeGreaterThanOrEqual(stepperBar.y + stepperBar.height);
    await page.getByRole("tab", { name: "Graph" }).click();
    const graph = page.locator(".react-flow");
    async function expectBarAboveGraph() {
      const header = (await bar.boundingBox())!;
      const canvas = (await graph.boundingBox())!;
      const properties = (await page.getByTestId("node-inspector").boundingBox())!;
      expect(header.x).toBeCloseTo(canvas.x, 0);
      expect(header.width).toBeCloseTo(canvas.width, 0);
      expect(header.y + header.height).toBeLessThanOrEqual(canvas.y);
      expect(header.x + header.width).toBeLessThanOrEqual(properties.x);
    }
    await expect(graph).toBeVisible();
    await expectBarAboveGraph();
    const graphHandle = page.getByTestId("properties-resize-handle");
    await graphHandle.dblclick();
    await expect(graphHandle).toHaveAttribute("aria-valuenow", "340");
    await expectBarAboveGraph();
  });

  test("keeps a later stage draft while inspecting earlier results in Stepper and Graph", async ({ page }) => {
    const name = `shared_${process.pid}_${Date.now()}`;
    const relPath = `examples/workflows/${name}.yaml`;
    const file = path.resolve("..", relPath);
    const uploadName = `${name}.txt`;
    fs.writeFileSync(file, `version: 1
stages:
  first:
    title: Compose
    inputs: [{ref: $join.b, label: Suffix}]
    outputs: [{ref: $save.file, label: Message file}]
  last:
    title: Finish
    inputs: [{ref: $read.path, label: Attachment}, {ref: $end.b, label: Ending}]
nodes:
  join: {op: 'standard_io/text:Concat', stage: first}
  save: {op: 'standard_io/demo:WriteText', stage: first, inputs: {text: $join.text}}
  read: {op: 'standard_io/demo:ReadText', stage: last}
  end: {op: 'standard_io/text:Concat', stage: last, inputs: {a: $read.text}}
`);
    let releaseUpload!: () => void;
    const uploadBarrier = new Promise<void>(resolve => { releaseUpload = resolve; });
    await page.route("**/api/v1/uploads", async route => {
      await uploadBarrier;
      await route.continue();
    });
    try {
      await page.goto(`/#/workflows/${relPath}`);
      await page.getByTestId("port-input-a").fill(`Hello ${name}`);
      await page.getByLabel(/Suffix/).fill("!");
      await page.getByRole("button", { name: "Start Run" }).click();
      const gate = page.getByTestId("stage-approval-card-last");
      const first = page.getByTestId("stage-card-first");
      const last = page.getByTestId("stage-card-last");
      await expect(gate).toBeVisible();
      const runId = page.url().split("/").pop()!;
      await expect(last.getByText("Stage inputs required", { exact: true })).toBeVisible();
      await expect(last.getByText("0/2 completed")).toBeVisible();
      await gate.getByLabel(/Ending/).fill(" draft ending");
      await gate.getByLabel("Upload file for path").setInputFiles({
        name: uploadName,
        mimeType: "text/plain",
        buffer: Buffer.from("Uploaded contents"),
      });
      await expect(gate.getByRole("button", { name: "Start stage" })).toBeDisabled();

      await expect(first).not.toHaveAttribute("open");
      await expect(first.getByText("1 output", { exact: true })).toBeVisible();
      await expect(last).toHaveAttribute("open");
      await expect(first.getByText("COMPLETED", { exact: true })).toBeVisible();
      await first.locator("> summary").click();
      await expect(first).toHaveAttribute("open");
      await expect(first.getByRole("region", { name: "Inputs" }).getByText("!", { exact: true })).toBeVisible();
      const messageFile = first.getByRole("listitem").filter({
        has: page.getByRole("button", { name: "Preview Message file" }),
      });
      await expect(messageFile.getByTestId("stage-output-box-save.file")).toContainText(`Hello ${name}!`);
      await first.getByRole("button", { name: "Preview Message file" }).press("Enter");
      const previewDialog = page.getByTestId("artifact-preview-dialog");
      await expect(previewDialog).toContainText(`Hello ${name}!`);
      const maximizeBtn = previewDialog.getByTestId("btn-toggle-maximize-modal");
      await expect(maximizeBtn).toHaveAttribute("aria-label", "Maximize dialog");
      await maximizeBtn.click();
      await expect(maximizeBtn).toHaveAttribute("aria-label", "Restore dialog size");
      await maximizeBtn.click();
      await expect(maximizeBtn).toHaveAttribute("aria-label", "Maximize dialog");
      await previewDialog.click({ position: { x: 4, y: 4 } });
      await expect(previewDialog).not.toBeVisible();
      await expect(first.getByRole("button", { name: "Preview Message file" })).toBeFocused();
      const download = page.waitForEvent("download");
      await first.getByRole("link", { name: "Download Message file" }).click();
      expect((await download).suggestedFilename()).toBe("out.txt");

      await first.getByText("Technical details", { exact: true }).click();
      await first.getByRole("button", { name: /^save / }).click();
      const inspector = page.getByTestId("node-inspector");
      await expect(inspector.getByTestId("properties-resize-handle")).toBeVisible();
      await expect(inspector.getByTestId("inspector-port-text")).toContainText(`Hello ${name}!`);
      await expect(inspector.getByTestId("inspector-port-text")).toContainText("$join.text");
      await page.setViewportSize({ width: 700, height: 800 });
      await expect(first.getByTestId("node-inspector")).toBeVisible();
      await expect(first.getByTestId("properties-resize-handle")).toHaveCount(0);
      await expect(gate.getByLabel(/Ending/)).toHaveValue(" draft ending");
      await inspector.getByRole("button", { name: "Close operation inspector" }).click();
      await page.setViewportSize({ width: 1280, height: 720 });

      const graphToggle = page.getByTestId("view-toggle-graph");
      await graphToggle.press("Enter");
      await expect(page.getByText(runId, { exact: true })).toBeVisible();
      const properties = page.getByRole("complementary", { name: "Stage properties" });
      await expect(properties.getByTestId("stage-approval-card-last")).toBeVisible();
      await expect(gate.getByLabel(/Ending/)).toHaveValue(" draft ending");
      await expect(gate.getByRole("button", { name: "Start stage" })).toBeDisabled();
      await properties.getByLabel("Stage", { exact: true }).selectOption("first");
      await expect(page.getByTestId("graph-node-join").getByTitle("Stage input: Suffix (b)")).toBeVisible();
      await expect(page.getByTestId("graph-node-save").getByTitle("Featured result: Message file (file)")).toBeVisible();
      await expect(properties.getByRole("button", { name: "Preview Message file" })).toBeVisible();
      releaseUpload();

      await page.getByTestId("view-toggle-stepper").press("Enter");
      await expect(page.getByText(runId, { exact: true })).toBeVisible();
      await expect(gate.getByLabel(/Ending/)).toHaveValue(" draft ending");
      await expect(gate.getByLabel(/Attachment/)).toHaveValue(`.plynx/uploads/${uploadName}`);
      await expect(gate.getByText(`Uploaded: ${uploadName}`)).toBeVisible();
      await gate.getByRole("button", { name: "Start stage" }).press("Enter");
      await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");

      const readHistory = async (mode: "stepper" | "graph") => {
        await page.getByTestId(`view-toggle-${mode}`).click();
        await page.reload();
        await expect(page.getByText(runId, { exact: true })).toBeVisible();
        if (mode === "graph") await page.getByLabel("Stage", { exact: true }).selectOption("last");
        const submitted = page.getByTestId("stage-run-content-last").getByRole("region", { name: "Inputs" });
        await expect(submitted.getByText(uploadName, { exact: true })).toBeVisible();
        await expect(submitted.getByText("draft ending", { exact: true })).toBeVisible();
        const stage = mode === "graph" ? page.getByRole("complementary", { name: "Stage properties" }) : last;
        await stage.getByText(mode === "graph" ? "History" : "Technical details", { exact: true }).press("Enter");
        const history = stage.getByRole("region", { name: "Activity" });
        await expect(history.getByText("Stage inputs submitted")).toBeVisible();
        await expect(history.getByText(/draft ending/)).toBeVisible();
        await expect(history.getByRole("button")).toHaveCount(0);
        return history.locator("ol").innerText();
      };
      expect(await readHistory("stepper")).toBe(await readHistory("graph"));

      await page.route(`**/api/v1/runs/${runId}`, async route => {
        const response = await route.fetch();
        const snapshot = await response.json();
        const artifact = snapshot.recorded_ports.find((port: { node_id: string; direction: string }) =>
          port.node_id === "save" && port.direction === "output");
        artifact.status = "cleaned_up";
        await route.fulfill({ response, json: snapshot });
      });
      await page.reload();
      await page.getByLabel("Stage", { exact: true }).selectOption("first");
      const results = page.getByRole("region", { name: "Outputs" });
      await expect(results.getByText(/cleaned up/)).toBeVisible();
      await expect(results.getByRole("button", { name: "Preview Message file" })).toHaveCount(0);
      await expect(results.getByRole("link", { name: "Download Message file" })).toHaveCount(0);
    } finally {
      releaseUpload();
      await page.unrouteAll({ behavior: "wait" });
      fs.unlinkSync(file);
      fs.rmSync(path.resolve("..", ".plynx", "uploads", uploadName), { force: true });
    }
  });

  test("opens the failed operation's logs directly from its stage", async ({ page }) => {
    const relPath = `examples/workflows/failure_${process.pid}_${Date.now()}.yaml`;
    const file = path.resolve("..", relPath);
    fs.writeFileSync(file, `version: 1
nodes:
  save:
    op: standard_io/demo:WriteText
    inputs: {text: 'Example', filename: '../invalid.txt'}
`);
    try {
      await page.goto(`/#/workflows/${relPath}`);
      await page.getByRole("button", { name: "Start Run" }).click();
      const run = page.getByTestId("stage-card-main");
      await expect(run.getByText("FAILED", { exact: true }).first()).toBeVisible();
      await run.getByRole("button", { name: "View failure logs" }).press("Enter");
      await expect(page.getByRole("tab", { name: "All" })).toHaveAttribute("aria-selected", "true");
      await expect(page.getByTestId("logs-panel")).toContainText("filename must be a single relative file name");
    } finally {
      fs.unlinkSync(file);
    }
  });

  test("selects implicit main in Graph without a frame and exposes unfeatured outputs", async ({ page }) => {
    const name = `implicit_${process.pid}_${Date.now()}`;
    const relPath = `examples/workflows/${name}.yaml`;
    const file = path.resolve("..", relPath);
    fs.writeFileSync(file, `version: 1
nodes:
  echo: {op: 'standard_io/demo:Echo', inputs: {text: 'Implicit stage'}}
`);
    try {
      await page.goto(`/#/workflows/${relPath}`);
      await page.getByRole("button", { name: "Start Run" }).click();
      await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");
      await page.getByTestId("view-toggle-graph").press("Enter");
      await expect(page.getByLabel("Stage", { exact: true })).toHaveValue("main");
      await expect(page.getByTestId("stage-group-main")).toHaveCount(0);
      const stage = page.getByTestId("stage-run-content-main");
      await expect(stage.getByText("Implicit stage", { exact: true })).toBeVisible();
      await expect(page.getByTestId("graph-node-status-echo")).toBeVisible();
      await expect(page.getByTestId("graph-node-status-echo")).toHaveText("SUCCESS");
    } finally {
      fs.unlinkSync(file);
    }
  });

  test("approves an artifact-backed repair and reopens its history in both views", async ({ page }) => {
    const name = `repair_${Date.now()}`;
    const relPath = `examples/workflows/${name}.yaml`;
    const file = path.resolve("..", relPath);
    const turns = [
      { status: "propose_patch", graph_patch: {
        reason: "Read back the saved text.",
        add_nodes: { read: { op: "standard_io/demo:ReadText", inputs: { path: "$save.file" } } },
        retarget_stage_outputs: [{ stage: "main", from: "$source.text", to: "$read.text" }],
      } },
      { status: "completed", outputs: { summary: "Verified." } },
    ];
    fs.writeFileSync(file, `version: 1
stages:
  main:
    outputs: [{ref: $source.text, label: Message}]
    validator:
      op: standard_io/agent:StageSupervisor
      mode: always
      inputs:
        provider: mock
        mock_responses: ${JSON.stringify(turns)}
nodes:
  source: {op: 'standard_io/demo:Echo', inputs: {text: '${name}'}}
  save: {op: 'standard_io/demo:WriteText', inputs: {text: $source.text}}
`);
    try {
      await page.goto(`/#/workflows/${relPath}`);
      await page.getByRole("button", { name: "Start Run" }).click();
      const approval = page.getByTestId("checkpoint-card-cp_0");
      await page.getByText("Technical details", { exact: true }).click();
      await page.getByRole("button", { name: "Review repair decision" }).click();
      await expect(approval.locator("..")).toBeFocused();
      await approval.locator("summary").click();
      await expect(approval.getByText("read.path ← Output $save.file")).toBeVisible();
      await expect(approval.getByText("main · $source.text → $read.text")).toBeVisible();
      await approval.getByRole("button", { name: "Approve Patch" }).click();
      await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");
      for (const mode of ["stepper", "graph"]) {
        await page.getByTestId(`view-toggle-${mode}`).click();
        await page.reload();
        await expect(page.getByRole("link", { name: "Download Message" })).toHaveAttribute("href", /\/nodes\/read\/outputs\/text$/);
        if (mode === "stepper") {
          await page.getByText("Technical details", { exact: true }).click();
          const settings = page.getByRole("region", { name: "Stage settings" });
          await expect(settings).toContainText("always");
          await expect(settings).toContainText("confirm");
        } else {
          await page.getByRole("button", { name: "View repair decision" }).click();
          await expect(page.getByText("Approve Patch", { exact: true }).locator("..")).toBeFocused();
        }
        const activity = page.getByRole("region", { name: "Activity" });
        await expect(activity.getByText("Repair approved", { exact: true })).toBeVisible();
        const applied = activity.getByRole("listitem").filter({ hasText: "Change applied" });
        await expect(applied).toBeVisible();
        await applied.getByRole("button", { name: "Inspect __stage_validator__main" }).click();
        await expect(page.getByTestId("node-inspector")).toBeVisible();
      }
    } finally {
      fs.unlinkSync(file);
    }
  });

  test("approves the wizard's batch answers and uses their summary in the report", async ({ page }) => {
    const workflowPath = "examples/workflows/interactive_wizard_staged.yaml";
    await page.goto("/#/workflows");
    await page.getByTestId(`workflow-card-${workflowPath}`).getByRole("button", { name: "Run" }).click();
    await page.getByRole("button", { name: "Start Run" }).click();
    await expect(page).toHaveURL(/.*#\/runs\/[0-9a-zA-Z_-]+/);

    const inputStage = page.getByTestId("stage-card-input_stage");
    const checkpoint = inputStage.getByTestId("checkpoint-card-cp_0");
    const gate = inputStage.getByRole("region", { name: "Stage approval" });
    const reportStage = page.getByTestId("stage-card-report_stage");
    const reportLink = reportStage.getByRole("link", { name: "Download Onboarding report" });
    const submit = checkpoint.getByRole("button", { name: "Submit Answers" });
    await expect(gate).toHaveCount(0);
    await checkpoint.getByRole("group", { name: "Project category" }).getByRole("radio", { name: "Audio Production" }).check();
    await expect(submit).toBeDisabled();
    await checkpoint.getByRole("group", { name: "Primary role" }).getByRole("radio", { name: "Researcher" }).check();
    await submit.click();

    await expect(gate).toBeVisible();
    await expect(checkpoint).toHaveCount(0);
    await expect(reportLink).toHaveCount(0);
    const summary = inputStage.getByRole("region", { name: "Outputs" }).getByRole("paragraph");
    await expect(summary).toBeVisible();
    const approvedSummary = await summary.textContent();
    expect(approvedSummary).toBe("- **Project category**: Audio Production\n- **Primary role**: Researcher");
    await gate.getByRole("button", { name: "Approve & Continue" }).click();

    await expect(gate).toHaveCount(0);
    await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");
    await expect(reportLink).toBeVisible();
    const report = await page.request.get((await reportLink.getAttribute("href"))!);
    expect(report.ok()).toBe(true);
    expect(await report.text()).toBe(`# Project Onboarding Summary\n\n${approvedSummary}\n`);

    const runId = new URL(page.url()).hash.split("/").at(-1);
    const stateResponse = await page.request.get(`/api/v1/runs/${runId}`);
    expect(stateResponse.ok()).toBe(true);
    const state: RunState = await stateResponse.json();
    expect(state.decisions.filter(({ kind }) => kind === "checkpoint" || kind === "approval")).toMatchObject([
      {
        kind: "checkpoint", stage_id: "input_stage", outcome: "answered",
        answer: { category: "Audio Production", role: "Researcher" },
      },
      { kind: "approval", stage_id: "input_stage", outcome: "answered", answer: true },
    ]);
  });

  test("Task 6.8: toggles between Stepper and read-only Graph view with stage groups and live status", async ({ page }) => {
    await page.goto("/#/workflows");
    const fooCard = page.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml");
    await fooCard.getByRole("button", { name: "Run" }).click();
    await page.getByRole("button", { name: "Start Run" }).click();
    await expect(page).toHaveURL(/.*#\/runs\/[0-9a-zA-Z_-]+/);

    // Default view is Stepper
    await expect(page.getByTestId("view-toggle-stepper")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByText("Workflow Stages (Stepper)")).toBeVisible();

    // Switch to Graph view
    await page.getByTestId("view-toggle-graph").click();
    await expect(page.getByTestId("view-toggle-graph")).toHaveAttribute("aria-selected", "true");
    await expect(page.getByTestId("graph-view")).toBeVisible();

    const toolbar = page.getByRole("group", { name: "Run actions" });
    const original = toolbar.getByRole("button", { name: "Original", exact: true });
    const relayout = toolbar.getByRole("button", { name: "Re-Layout", exact: true });
    await expect(relayout).toHaveAttribute("aria-pressed", "true");
    await original.click();
    await expect(original).toHaveAttribute("aria-pressed", "true");
    await relayout.click();

    // Stage group nodes and workflow nodes render
    await expect(page.getByTestId("stage-group-ask")).toBeVisible();
    await expect(page.getByTestId("stage-group-print")).toBeVisible();
    await expect(page.getByTestId("graph-node-pick")).toBeVisible();
    await expect(page.getByTestId("graph-node-echo")).toBeVisible();

    // Wait for checkpoint to pause pick node, verify live WAITING_FOR_USER status in Graph view
    const checkpointCard = page.getByTestId("checkpoint-card-cp_0");
    await expect(checkpointCard).toBeVisible({ timeout: 10000 });
    await expect(page.getByTestId("graph-node-status-pick")).toHaveText("WAITING_FOR_USER");

    await expect(page.getByRole("complementary", { name: "Stage properties" }).getByTestId("checkpoint-card-cp_0")).toBeVisible();
    await page.getByTestId("graph-node-pick").getByTitle("Pick one", { exact: true }).click();
    await expect(page.getByTestId("node-inspector").getByTestId("checkpoint-card-cp_0")).toBeVisible();
    await expect(checkpointCard).toHaveCount(1);

    // Answer checkpoint while in Graph view and observe live transition to SUCCESS
    await checkpointCard.getByRole("radio", { name: "foo", exact: true }).check();
    await checkpointCard.getByRole("button", { name: "Submit Answers" }).click();
    await expect(page.getByTestId("graph-node-status-pick")).toHaveText("SUCCESS", { timeout: 10000 });
    await expect(page.getByTestId("graph-node-status-echo")).toHaveText("SUCCESS", { timeout: 10000 });

    // Selecting an operation in Graph opens its bottom log pane.
    await page.getByTestId("graph-node-echo").click();
    const properties = page.getByTestId("node-inspector");
    await expect(properties.getByRole("button", { name: "View logs" })).toHaveCount(0);
    await expect(page.getByTestId("logs-panel")).toBeVisible();

    await page.getByTestId("graph-node-echo").click({ button: "right" });
    const menu = page.getByRole("menu", { name: "Operation echo" });
    await expect(menu.getByRole("menuitem")).toHaveText([
      "Open reset preview", "Copy node ID", "Copy operation name", "Copy reset preview command",
      "Preview text", "Download text",
    ]);
    const triggers = page.getByTestId("graph-view").locator("[data-graph-menu-trigger]");
    await expect(triggers).toHaveCount(2);
    await expect(triggers.nth(0)).toHaveAccessibleName(/^Actions for operation /);
    await expect(triggers.nth(1)).toHaveAccessibleName(/^Actions for operation /);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("menu")).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Actions for operation echo" })).toBeFocused();
    await expect(page.getByTestId("logs-panel")).toBeVisible();

    // Toggle back to Stepper
    await page.getByTestId("view-toggle-stepper").click();
    await expect(page.getByText("Workflow Stages (Stepper)")).toBeVisible();
  });

  test("Task 6.9: opens Graph Editor, searches palette with '/' shortcut, adds, duplicates, and deletes nodes", async ({ page }) => {
    await page.goto("/#/workflows");
    const editBtn = page.getByTestId("edit-workflow-examples/workflows/foo_or_woo.yaml");
    await expect(editBtn).toBeVisible();
    await editBtn.click();

    await expect(page).toHaveURL(/.*#\/editor\/examples\/workflows\/foo_or_woo\.yaml/);
    await expect(page.getByTestId("workflow-editor")).toBeVisible();
    await expect(page.getByTestId("op-palette")).toBeVisible();

    // Ops grouped by CATEGORY (Core / Files, Core / Interactive, Core / Text & Data)
    await expect(page.getByTestId("palette-category-Core / Files")).toBeVisible();
    await expect(page.getByTestId("palette-category-Core / Interactive")).toBeVisible();
    await expect(page.getByTestId("palette-category-Core / Text & Data")).toBeVisible();

    // Focus palette search with '/' shortcut
    await page.keyboard.press("/");
    const searchInput = page.getByTestId("palette-search");
    await expect(searchInput).toBeFocused();

    // Search for Concat and add it
    await searchInput.fill("Concat");
    const concatBtn = page.getByTestId("palette-op-standard_io/text:Concat");
    await expect(concatBtn).toBeVisible();
    await concatBtn.click();

    // New node appears on the canvas with untouched optional defaults collapsed
    await expect(page.getByTestId("graph-node-concat")).toBeVisible();
    const toggleDefaults = page.getByTestId("node-toggle-defaults-concat");
    await expect(toggleDefaults).toHaveText("+ 1 default");
    await expect(page.getByTestId("node-input-concat-b")).toHaveCount(0);
    await toggleDefaults.click();
    await expect(toggleDefaults).toHaveText("Hide defaults");
    await expect(page.getByTestId("node-input-concat-b")).toBeVisible();

    // Duplicate the newly added node
    await page.getByTestId("btn-duplicate-node").click();
    await expect(page.getByTestId("graph-node-concat_copy")).toBeVisible();

    // Delete the duplicated node
    await page.getByTestId("btn-delete-node").click();
    await expect(page.getByTestId("graph-node-concat_copy")).not.toBeVisible();
    await expect(page.getByTestId("graph-node-concat")).toBeVisible();
  });

  test("Task 6.10: drags edges between ports and visibly rejects backward stage edges and type mismatches", async ({ page }) => {
    const dragHandle = async (sourceTestId: string, targetTestId: string) => {
      const src = page.getByTestId(sourceTestId);
      const dst = page.getByTestId(targetTestId);
      await expect(src).toBeVisible();
      await expect(dst).toBeVisible();
      const srcBox = await src.boundingBox();
      const dstBox = await dst.boundingBox();
      if (!srcBox || !dstBox) {
        throw new Error(`Missing bounding box for ${sourceTestId} or ${targetTestId}`);
      }
      await page.mouse.move(srcBox.x + srcBox.width / 2, srcBox.y + srcBox.height / 2);
      await page.mouse.down();
      await page.mouse.move(dstBox.x + dstBox.width / 2, dstBox.y + dstBox.height / 2, {
        steps: 12,
      });
      await page.mouse.up();
    };

    await page.goto("/#/editor/examples/workflows/foo_or_woo.yaml");
    await expect(page.getByTestId("graph-node-pick")).toBeVisible();
    await expect(page.getByTestId("graph-node-echo")).toBeVisible();

    // 1. Backward stage edge: echo (stage print) -> pick (stage ask) rejected visibly
    await dragHandle("handle-out-echo-text", "handle-in-pick-question");
    await expect(page.getByTestId("wire-error-banner")).toBeVisible();
    await expect(page.getByTestId("wire-error-banner")).toContainText("Backward stage edge");

    // 2. Add ReadText (input path: file) to stage print and try connecting echo.text (str) -> read_text.path (file)
    await page.getByTestId("palette-op-standard_io/demo:ReadText").click();
    await expect(page.getByTestId("graph-node-read_text")).toBeVisible();
    await page.getByTestId("btn-auto-layout").click();
    await dragHandle("handle-out-echo-text", "handle-in-read_text-path");
    await expect(page.getByTestId("wire-error-banner")).toBeVisible();
    await expect(page.getByTestId("wire-error-banner")).toContainText("Port type mismatch");

    // 3. Add Concat (inputs a: str, b: str) and drag valid edge echo.text (str) -> concat.a (str)
    await page.getByTestId("palette-op-standard_io/text:Concat").click();
    await expect(page.getByTestId("graph-node-concat")).toBeVisible();
    await page.getByTestId("btn-auto-layout").click();
    await dragHandle("handle-out-echo-text", "handle-in-concat-a");
    await expect(page.getByTestId("wire-error-banner")).not.toBeVisible();
    await expect(page.locator('[data-id="echo.text->concat.a"]')).toBeVisible();
  });

  test("Task 6.11: edits literals, binds/unbinds references, and previews node artifacts in Node Inspector", async ({ page }) => {
    await page.goto("/#/editor/examples/workflows/foo_or_woo.yaml");
    await expect(page.getByTestId("graph-node-pick")).toBeVisible();
    await expect(page.getByTestId("graph-node-echo")).toBeVisible();

    // 1. Select 'pick' and edit its literal 'question' input
    await page.getByTestId("graph-node-pick").getByTitle("Pick one", { exact: true }).click();
    const questionInput = page.getByTestId("inspector-input-question");
    await expect(questionInput).toHaveValue("Please answer:\nfoo or woo?\n");
    await questionInput.fill("choose wisely?");
    await expect(questionInput).toHaveValue("choose wisely?");

    // 2. Select 'echo', unbind '$pick.choice', verify literal widget appears, then re-bind '$pick.choice'
    await page.getByTestId("graph-node-echo").click();
    await expect(page.getByTestId("inspector-ref-text")).toHaveText("$pick.choice");
    await page.getByTestId("inspector-unbind-text").click();
    await expect(page.getByTestId("inspector-input-text")).toBeVisible();
    await expect(page.locator('[data-id="pick.choice->echo.text"]')).toHaveCount(0);

    await page.getByTestId("inspector-bind-text").selectOption("pick.choice");
    await expect(page.getByTestId("inspector-ref-text")).toHaveText("$pick.choice");
    await expect(page.locator('[data-id="pick.choice->echo.text"]')).toHaveCount(1);
  });

  test("Task 6.12: saves a temporary workflow and its stage declarations, surviving reload", async ({ page }) => {
    const workspaceRoot = path.dirname(process.cwd());
    const tmpName = `__e2e_save_test_${Date.now()}`;
    const relPath = `examples/workflows/${tmpName}.yaml`;
    const wfFile = path.join(workspaceRoot, "examples", "workflows", `${tmpName}.yaml`);
    const sidecarFile = path.join(workspaceRoot, "examples", "workflows", `.${tmpName}.layout.json`);

    const initialYaml = `version: 1
name: ${tmpName}
stages:
  ask:
    title: "1. Ask"
    require_approval: false
    inputs:
      - ref: $pick.allow_freeform
        label: Allow custom answer
    outputs:
      - ref: $pick.choice
        label: Answer
  print:
    title: "2. Print"
    require_approval: false
nodes:
  pick:
    op: standard_io/interactive:AskChoice
    stage: ask
    inputs:
      question: "foo or woo?"
      options_csv: "foo, woo"
  echo:
    op: standard_io/demo:Echo
    stage: print
    inputs:
      text: "$pick.choice"
`;
    fs.writeFileSync(wfFile, initialYaml, "utf-8");
    const stageDeclarations = {
      inputs: [{ ref: "$pick.allow_freeform", label: "Allow custom answer" }],
      outputs: [{ ref: "$pick.choice", label: "Answer" }],
    };
    const apiPath = `/api/v1/workflows/${relPath}`;

    try {
      await page.goto(`/#/editor/${relPath}`);
      await expect(page.getByTestId("graph-node-pick")).toBeVisible();

      // Initially clean (not dirty)
      await expect(page.getByTestId("dirty-indicator")).not.toBeVisible();

      // Edit a literal -> dirty indicator appears
      await page.getByTestId("graph-node-pick").click();
      const questionInput = page.getByTestId("inspector-input-question");
      await questionInput.fill("foo or woo saved?");
      await expect(page.getByTestId("dirty-indicator")).toBeVisible();
      await expect(page.getByTestId("dirty-indicator")).toContainText("Unsaved changes");

      // Drag echo node slightly so coordinates are saved to sidecar
      const echoNode = page.getByTestId("graph-node-echo");
      const echoBox = await echoNode.boundingBox();
      if (!echoBox) throw new Error("Missing echo bounding box");
      await page.mouse.move(echoBox.x + echoBox.width / 2, echoBox.y + 16);
      await page.mouse.down();
      await page.mouse.move(echoBox.x + echoBox.width / 2 + 40, echoBox.y + 56, { steps: 6 });
      await page.mouse.up();

      // Save through PUT /workflows
      const saving = page.waitForResponse(
        (response) => response.request().method() === "PUT" &&
          decodeURIComponent(new URL(response.url()).pathname) === apiPath,
      );
      await page.getByTestId("btn-save-workflow").click();
      const saved = await (await saving).json();
      expect(saved.workflow.stages.ask).toMatchObject(stageDeclarations);
      await expect(page.getByTestId("dirty-indicator")).not.toBeVisible({ timeout: 5000 });
      await expect(page.getByTestId("save-status")).toHaveText("Saved");

      // Layout sidecar exists on disk with schema: 1, node coordinates, and NO viewport
      expect(fs.existsSync(sidecarFile)).toBe(true);
      const parsedSidecar = JSON.parse(fs.readFileSync(sidecarFile, "utf-8")) as {
        schema: number;
        nodes: Record<string, { x: number; y: number }>;
        viewport?: unknown;
      };
      expect(parsedSidecar.schema).toBe(1);
      expect(parsedSidecar.nodes.pick).toBeDefined();
      expect(parsedSidecar.nodes.echo).toBeDefined();
      expect(parsedSidecar.viewport).toBeUndefined();

      // Reload page -> edited question and clean state survive from YAML + sidecar
      const reloading = page.waitForResponse(
        (response) => response.request().method() === "GET" &&
          decodeURIComponent(new URL(response.url()).pathname) === apiPath,
      );
      await page.reload();
      const reloaded = await (await reloading).json();
      expect(reloaded.workflow.stages.ask).toMatchObject(stageDeclarations);
      await expect(page.getByTestId("graph-node-pick")).toBeVisible();
      await expect(page.getByTestId("dirty-indicator")).not.toBeVisible();
      await page.getByTestId("graph-node-pick").click();
      await expect(page.getByTestId("inspector-input-question")).toHaveValue("foo or woo saved?");
      await expect(page.getByTestId("inspector-star-input-allow_freeform")).toHaveAttribute("aria-pressed", "true");
      await expect(page.getByTestId("inspector-stage-input-label-allow_freeform")).toHaveValue("Allow custom answer");
      await expect(page.getByTestId("inspector-input-allow_freeform")).toBeVisible();

      // A literal value on an exposed input acts as a stage preset without error.
      const presetYaml = fs
        .readFileSync(wfFile, "utf-8")
        .replace(/question: .+/, "$&\n      allow_freeform: true");
      expect(presetYaml).toContain("allow_freeform: true");
      fs.writeFileSync(wfFile, presetYaml, "utf-8");
      await page.reload();
      await page.getByTestId("graph-node-pick").click();
      await expect(page.getByTestId("inspector-input-allow_freeform")).toBeChecked();

      // Exposing a wired input in hand-edited YAML must surface validation errors on save, Stepper, and Run.
      const invalidYaml = fs
        .readFileSync(wfFile, "utf-8")
        .replace(/ {2}print:\n(?: {4}.+\n)+/, "$&    inputs:\n      - ref: $echo.text\n");
      expect(invalidYaml).toContain("- ref: $echo.text");
      fs.writeFileSync(wfFile, invalidYaml, "utf-8");
      await page.reload();
      await page.getByTestId("stage-group-print").click({ position: { x: 16, y: 12 } });
      await page.getByTestId("inspector-stage-title").fill("2. Print updated");
      await page.getByTestId("btn-save-workflow").click();
      const declarationError = "Stage 'print' inputs '$echo.text': input is already wired in YAML";
      await expect(page.getByTestId("save-error-banner")).toContainText(declarationError);

      await page.getByRole("tab", { name: "Stepper" }).click();
      await expect(page.getByTestId("stage-card-print").getByRole("alert")).toContainText(declarationError);
      await expect(page.getByTestId("stage-card-ask").getByRole("alert")).toHaveCount(0);

      await page.getByTestId("btn-run-workflow").click();
      await page.getByTestId("btn-run-without-saving").click();
      const launch = page.getByTestId("run-inputs-modal");
      await expect(launch.getByRole("alert")).toContainText(declarationError);
      await expect(launch.getByRole("button", { name: "Start Run" })).toHaveCount(0);
    } finally {
      if (fs.existsSync(wfFile)) {
        fs.unlinkSync(wfFile);
      }
      if (fs.existsSync(sidecarFile)) {
        fs.unlinkSync(sidecarFile);
      }
    }
  });

  test("renders multiline checkpoint questions with blank lines and indentation", async ({ page, request }) => {
    const question = "Choose a value.\n\n  foo or woo?";
    const response = await request.post("/api/v1/runs", { data: {
      workflow_path: "examples/workflows/foo_or_woo.yaml",
      inputs: { "pick.question": question },
    } });
    expect(response.ok()).toBe(true);
    const { run_id } = await response.json();
    await page.goto(`/#/runs/${run_id}`);
    const card = page.getByTestId("checkpoint-card-cp_0");
    const prompt = card.getByTestId("checkpoint-question-default").locator("p");
    await expect(prompt).toBeVisible();
    expect(await prompt.innerText()).toBe(question);
    await card.getByRole("radio", { name: "foo", exact: true }).check();
    await card.getByRole("button", { name: "Submit Answers" }).click();
    await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");
  });

  test("canceling with an open draft rejects that occurrence after resume", async ({page, request}) => {
    const response = await request.post("/api/v1/runs", {data: {workflow_path: "examples/workflows/foo_or_woo.yaml"}});
    const {run_id} = await response.json();
    const url = `/api/v1/runs/${run_id}`;
    await page.goto(`/#/runs/${run_id}`);
    const card = page.getByTestId("checkpoint-card-cp_0");
    await card.getByRole("radio", {name:"foo",exact:true}).check();
    const before = await (await request.get(url)).json();
    const old = before.checkpoints[0].occurrence_id;
    expect((await request.post(url + "/cancel")).ok()).toBe(true);
    await expect(page.getByTestId("run-status-badge")).toHaveText("CANCELED");
    await expect(card).toHaveCount(0);
    await page.getByRole("button", {name:"Resume Run"}).click();
    await expect(card).toBeVisible();
    await expect(card.getByRole("radio", {name:"foo",exact:true})).not.toBeChecked();
    const stale = await request.post(url + "/checkpoints/pick/cp_0/answer", {data:{occurrence_id:old,answer:"foo"}});
    expect(stale.status()).toBe(409);
    await card.getByRole("radio", {name:"woo",exact:true}).check();
    await card.getByRole("button", {name:"Submit Answers"}).click();
    await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");
    const {decisions} = await (await request.get(url)).json();
    expect(decisions).toMatchObject([
      {sequence:1,occurrence_id:old,outcome:"canceled",answer:null},
      {sequence:2,outcome:"answered",answer:"woo"},
    ]);
    expect(decisions[1].occurrence_id).not.toBe(old);
  });

  test("Graph, Stepper and the interactive CLI race one checkpoint", async ({ page, context, request }) => {
    const root = path.dirname(process.cwd());
    const name = `race-${process.pid}-${Date.now()}.yaml`;
    const file = path.join(root, name);
    const bin = path.join(root, ".venv", process.platform === "win32" ? "Scripts/plynx.exe" : "bin/plynx");
    const workflow = fs.readFileSync(path.join(root, "examples/workflows/foo_or_woo.yaml"), "utf8");
    fs.writeFileSync(file, workflow.replace('"foo, woo"', '"foo, woo, third"'));
    const cli = spawn(bin, ["run", name, "--no-cache"], { cwd: root, env: { ...process.env, CI: "false" } });
    let output = "";
    cli.stdout.on("data", data => { output += data; });
    try {
      await expect.poll(() => output).toContain("Select [1-3]");
      const runs = await (await request.get("/api/v1/runs", {params: {workflow_path: name}})).json();
      const runId = runs.runs.find((r: {workflow_path: string}) => r.workflow_path === name).id;
      const graph = await context.newPage();
      await Promise.all([page, graph].map(view => view.goto(`/#/runs/${runId}`)));
      await graph.getByTestId("view-toggle-graph").click();
      const cards = [page, graph].map(view => view.getByTestId("checkpoint-card-cp_0"));
      await cards[0].getByRole("radio", {name: "foo", exact: true}).check();
      await cards[1].getByRole("radio", {name: "woo", exact: true}).check();

      // Hold both browser submissions until both drafts have been sent.
      let arrived = 0;
      let release!: () => void;
      const barrier = new Promise<void>(resolve => { release = resolve; });
      await context.route("**/checkpoints/pick/cp_0/answer", async route => {
        expect(route.request().postDataJSON().occurrence_id).toBe("pick.cp_0");
        if (++arrived === 2) {
          cli.stdin.end("3\n");
          release();
        }
        await barrier;
        await route.continue();
      });
      const replies = [page, graph].map(view => view.waitForResponse(r => r.url().endsWith("/cp_0/answer")));
      await Promise.all(cards.map(card => card.getByRole("button", {name: "Submit Answers"}).click()));
      const statuses = (await Promise.all(replies)).map(r => r.status());
      await expect.poll(() => cli.exitCode).toBe(0);
      const state = await (await request.get(`/api/v1/runs/${runId}`)).json();
      expect(state.decisions).toHaveLength(1);
      const decision = state.decisions[0];
      expect(decision.outcome).toBe("answered");
      expect(["foo","woo","third"]).toContain(decision.answer);
      expect(statuses).toEqual(["foo","woo"].map(v => v === decision.answer ? 200 : 409));
      expect(state.recorded_ports).toContainEqual(expect.objectContaining({
        node_id: "echo", direction: "input", value: {kind: "scalar", value: decision.answer},
      }));
      for (const view of [page, graph]) {
        await view.reload();
        await expect(view.getByTestId("run-status-badge")).toHaveText("SUCCESS");
        await expect(view.getByTestId("checkpoint-card-cp_0")).toHaveCount(0);
      }
    } finally {
      await stopProcess(cli);
      fs.unlinkSync(file);
    }
  });

  test("Task 6.13: refresh during a run, during a checkpoint, and after a real server restart restores view from SQLite", async ({ page }) => {
    // Part A: Refresh during an active run & checkpoint (also verifying Graph view persists)
    await page.goto("/#/workflows");
    const fooCard = page.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml");
    await fooCard.getByRole("button", { name: "Run" }).click();
    await page.getByRole("button", { name: "Start Run" }).click();
    await expect(page).toHaveURL(/.*#\/runs\/[0-9a-zA-Z_-]+/);

    // Switch to Graph view and wait for checkpoint pause
    await page.getByTestId("view-toggle-graph").click();
    const checkpointCard = page.getByTestId("checkpoint-card-cp_0");
    await expect(checkpointCard).toBeVisible({ timeout: 10000 });
    await expect(page.getByTestId("run-status-badge")).toHaveText("WAITING_FOR_USER");

    // Browser refresh during open checkpoint restores Graph view, WAITING_FOR_USER, and checkpoint card from SQLite
    await page.reload();
    await expect(page.getByTestId("graph-view")).toBeVisible();
    await expect(page.getByTestId("run-status-badge")).toHaveText("WAITING_FOR_USER");
    await expect(page.getByTestId("checkpoint-card-cp_0")).toBeVisible({ timeout: 10000 });
    await expect(checkpointCard.getByText("Please answer: foo or woo?", { exact: true })).toBeVisible();

    // Answer after reload -> run completes to SUCCESS, and reloading again restores SUCCESS from SQLite
    const reloadedCard = page.getByTestId("checkpoint-card-cp_0");
    await reloadedCard.getByRole("radio", { name: "foo", exact: true }).check();
    await reloadedCard.getByRole("button", { name: "Submit Answers" }).click();
    await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS", { timeout: 10000 });
    await page.reload();
    await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS");
    await expect(page.getByTestId("graph-node-status-echo")).toHaveText("SUCCESS");

    // Part B: Refresh after a real server crash & restart restores FAILED (engine_died) from SQLite and allows Resume
    const workspaceRoot = path.dirname(process.cwd());
    const restartPort = 8089;
    const restartBase = `http://127.0.0.1:${restartPort}`;
    let server1: ChildProcess | null = null;
    let server2: ChildProcess | null = null;

    try {
      server1 = startPlynxServer(workspaceRoot, restartPort);
      await waitForHealth(restartBase);

      await page.goto(`${restartBase}/#/workflows`);
      await page.getByTestId("workflow-card-examples/workflows/foo_or_woo.yaml").getByRole("button", { name: "Run" }).click();
      await page.getByRole("button", { name: "Start Run" }).click();
      await expect(page).toHaveURL(/.*#\/runs\/[0-9a-zA-Z_-]+/);
      await expect(page.getByTestId("checkpoint-card-cp_0")).toBeVisible({ timeout: 10000 });

      // Kill server 1 abruptly while run is paused at checkpoint, then start server 2
      await stopProcess(server1, "SIGKILL");
      server1 = null;

      server2 = startPlynxServer(workspaceRoot, restartPort);
      await waitForHealth(restartBase);

      // Reload browser -> server 2 reconciled dead owner in SQLite -> UI shows FAILED (engine_died) + Resume Run
      await page.reload();
      await expect(page.getByTestId("run-status-badge")).toHaveText("FAILED", { timeout: 10000 });
      await expect(page.getByTestId("run-error-banner")).toContainText("engine_died");
      await expect(page.getByTestId("checkpoint-card-cp_0")).not.toBeVisible();

      // Resume Run on server 2 -> checkpoint re-opens -> answer -> SUCCESS
      await page.getByRole("button", { name: "Resume Run" }).click();
      const resumedCp = page.getByTestId("checkpoint-card-cp_0");
      await expect(resumedCp).toBeVisible({ timeout: 10000 });
      await resumedCp.getByRole("radio", { name: "woo", exact: true }).check();
      await resumedCp.getByRole("button", { name: "Submit Answers" }).click();
      await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS", { timeout: 10000 });
    } finally {
      await stopProcess(server1, "SIGKILL");
      await stopProcess(server2, "SIGTERM");
    }
  });
});
