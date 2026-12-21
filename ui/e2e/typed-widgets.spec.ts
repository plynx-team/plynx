import { spawn, type ChildProcess } from "node:child_process";
import { cpSync, mkdtempSync, rmSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type FrameLocator, type Page } from "@playwright/test";
import type { RunState } from "../src/api/types.gen";
import type { WidgetHostStatePayload } from "../src/widgets/protocol";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "../..");

let tempRoot = "";
let workspaceDir = "";
let serverUrl = "";
let serverProc: ChildProcess | null = null;

function findFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.once("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      if (!addr || typeof addr === "string") {
        srv.close();
        reject(new Error("Could not allocate TCP port"));
        return;
      }
      const { port } = addr;
      srv.close(() => resolve(port));
    });
  });
}

function waitForHealth(baseUrl: string, timeoutMs = 25000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolve, reject) => {
    const poll = () => {
      const req = http.get(`${baseUrl}/health`, { timeout: 1000 }, (res) => {
        let body = "";
        res.on("data", (chunk) => {
          body += chunk;
        });
        res.on("end", () => {
          if (res.statusCode === 200 && body.includes('"ok"')) {
            resolve();
            return;
          }
          retry();
        });
      });
      req.on("error", retry);
      req.on("timeout", () => {
        req.destroy();
        retry();
      });
    };
    const retry = () => {
      if (Date.now() >= deadline) {
        reject(new Error(`Timed out waiting for ${baseUrl}/health`));
        return;
      }
      setTimeout(poll, 200);
    };
    poll();
  });
}

test.beforeAll(async () => {
  tempRoot = mkdtempSync(path.join(os.tmpdir(), "plynx-m3-widgets-"));
  // Preserve 5-level relative path from tests/fixtures/color_widgets/custom_packs/palette to packages/plynx-sdk
  workspaceDir = path.join(tempRoot, "tests", "fixtures", "color_widgets");
  cpSync(
    path.join(repoRoot, "tests", "fixtures", "color_widgets"),
    workspaceDir,
    { recursive: true },
  );
  cpSync(path.join(repoRoot, "ui", "public", "logo.png"), path.join(workspaceDir, "reference.png"));
  cpSync(
    path.join(repoRoot, "packages", "plynx-sdk"),
    path.join(tempRoot, "packages", "plynx-sdk"),
    {
      recursive: true,
      filter: (src) =>
        !src.includes("__pycache__") &&
        !src.endsWith(".pyc") &&
        !src.includes(`${path.sep}dist`),
    },
  );

  const port = await findFreePort();
  serverUrl = `http://127.0.0.1:${port}`;
  const uvBin = process.env.UV_BIN || "uv";
  const plynxBin = path.join(repoRoot, ".venv", "bin", "plynx");
  const useVenvBin = process.platform !== "win32";
  serverProc = useVenvBin
    ? spawn(plynxBin, ["ui", "--no-browser", "--port", String(port)], {
        cwd: workspaceDir,
        stdio: "pipe",
      })
    : spawn(
        uvBin,
        ["run", "--project", repoRoot, "plynx", "ui", "--no-browser", "--port", String(port)],
        {
          cwd: workspaceDir,
          stdio: "pipe",
        },
      );

  await waitForHealth(serverUrl);
});

test.afterAll(async () => {
  if (serverProc && !serverProc.killed) {
    serverProc.kill("SIGTERM");
    await new Promise<void>((resolve) => {
      const timer = setTimeout(() => {
        serverProc?.kill("SIGKILL");
        resolve();
      }, 4000);
      serverProc?.once("exit", () => {
        clearTimeout(timer);
        resolve();
      });
    });
  }
  if (tempRoot) {
    rmSync(tempRoot, { recursive: true, force: true });
  }
});

async function fetchRun(page: Page, runId: string): Promise<RunState> {
  const res = await page.request.get(`${serverUrl}/api/v1/runs/${runId}`);
  expect(res.ok()).toBeTruthy();
  return (await res.json()) as RunState;
}

test("mounts core and external widgets, shares one draft across views, preserves wires and HTML reports, and locks completed runs", async ({
  page,
}) => {
  test.setTimeout(90000);

  // 1. Open Graph editor: verify graph wires stay wires and saved zero values resolve by presence
  await page.goto(`${serverUrl}/#/editor/workflows/color_review.yaml`);
  await page.getByRole("tab", { name: "Graph", exact: true }).click();

  await page.getByTestId("graph-node-core_ask").locator(".flow-node-header").click();
  await expect(page.getByTestId("inspector-ref-initial")).toHaveText("$core_hex.color");

  await page.getByTestId("graph-node-variants").locator(".flow-node-header").click();
  await expect(page.getByTestId("inspector-ref-both")).toHaveText("$ext_review.result");
  // Saved {r: 0, g: 0, b: 0} resolves 0 by presence rather than falling back to example {32, 128, 224}
  await expect(page.getByTestId("inspector-input-plain-field-r")).toHaveValue("0");
  await expect(page.getByTestId("inspector-input-plain-field-g")).toHaveValue("0");
  await expect(page.getByTestId("inspector-input-plain-field-b")).toHaveValue("0");

  // 2. Open Run modal: exercise core both, external mini-only, mini-readonly + generic editor, full-only summary, and broken fallback
  await page.getByTestId("btn-run-workflow").click();
  const modal = page.getByTestId("run-inputs-modal");
  await expect(modal).toBeVisible();

  // Core-provided widget (standard_io:rgb_color_picker, both mini + full)
  const coreMiniFrame = modal
    .locator('[data-widget-id="standard_io:rgb_color_picker"][data-widget-view="mini"] iframe')
    .contentFrame();
  await expect(coreMiniFrame.getByTestId("color-hex")).toHaveText("#0C2238");
  await expect(coreMiniFrame.locator("html")).toHaveCSS("padding", "6px");
  await expect.poll(() => coreMiniFrame.locator("body").evaluate((body) => ({
    inset: window.innerHeight - Math.ceil(body.getBoundingClientRect().height),
    compact: window.innerHeight < 56,
  }))).toEqual({ inset: 12, compact: true });
  const miniRed = coreMiniFrame.getByLabel("Red");
  await miniRed.fill("-1");
  await expect(miniRed).toHaveValue("0");
  await miniRed.fill("256");
  await expect(miniRed).toHaveValue("255");
  await expect(coreMiniFrame.getByTestId("color-hex")).toHaveText("#FF2238");
  await miniRed.fill("90");
  await expect(coreMiniFrame.getByTestId("color-hex")).toHaveText("#5A2238");

  // Expand core widget to full, verify shared unsaved draft, exercise local UI gesture, edit Green, and close
  await modal
    .locator('[data-widget-id="standard_io:rgb_color_picker"][data-widget-view="mini"]')
    .locator("..")
    .getByRole("button", { name: "Open in full" })
    .click();
  const fullDialog = page.getByTestId("widget-full-dialog");
  await expect(fullDialog).toBeVisible();
  const coreFullFrame = fullDialog.locator("iframe").contentFrame();
  await expect(coreFullFrame.getByTestId("color-hex")).toHaveText("#5A2238");
  await expect(coreFullFrame.locator("html")).toHaveCSS("padding", "12px");
  await expect.poll(() => coreFullFrame.locator("body").evaluate((body) =>
    window.innerHeight - Math.ceil(body.getBoundingClientRect().height),
  )).toBe(24);
  await coreFullFrame.getByTestId("toggle-preview-pulse").click();
  await expect(coreFullFrame.getByTestId("rgb-widget-root")).toHaveAttribute(
    "data-preview-pulse",
    "true",
  );
  const fullGreen = coreFullFrame.getByLabel("Green", { exact: true });
  await fullGreen.fill("999");
  await expect(fullGreen).toHaveValue("255");
  await expect(coreFullFrame.getByRole("slider", { name: "Green slider" })).toHaveValue("255");
  await fullGreen.fill("140");
  await expect(coreFullFrame.getByTestId("color-hex")).toHaveText("#5A8C38");
  await fullDialog.getByTestId("btn-close-widget-full").click();
  await expect(fullDialog).toHaveCount(0);
  await expect(coreMiniFrame.getByTestId("color-hex")).toHaveText("#5A8C38");

  // External mini-only editable: no Open in full button
  const miniOnlyContainer = modal.locator(
    '[data-widget-id="palette:color_mini_only"][data-widget-view="mini"]',
  );
  await expect(miniOnlyContainer).toBeVisible();
  await expect(
    miniOnlyContainer.locator("..").getByRole("button", { name: "Open in full" }),
  ).toHaveCount(0);
  const miniOnlyFrame = miniOnlyContainer.contentFrame
    ? miniOnlyContainer.locator("iframe").contentFrame()
    : miniOnlyContainer.locator("iframe").contentFrame();
  await expect(miniOnlyFrame.getByTestId("color-hex")).toHaveText("#28323C");
  await miniOnlyFrame.getByLabel("Blue").fill("75");
  await expect(miniOnlyFrame.getByTestId("color-hex")).toHaveText("#28324B");

  // External mini-only read-only: mini frame is non-editable AND generic schema editor edits alongside it
  const miniRoContainer = modal.locator(
    '[data-widget-id="palette:color_mini_readonly"][data-widget-view="mini"]',
  );
  const miniRoFrame = miniRoContainer.locator("iframe").contentFrame();
  await expect(miniRoFrame.getByTestId("rgb-widget-root")).toHaveAttribute(
    "data-editable",
    "false",
  );
  await expect(miniRoFrame.getByLabel("Red")).toBeDisabled();
  const miniRoHost = miniRoContainer.locator("../..");
  await miniRoHost.getByLabel("r", { exact: true }).fill("85");
  await expect(miniRoFrame.getByTestId("color-hex")).toHaveText("#55505A");

  // External full-only: compact summary inline + Open in full
  await expect(modal.getByText("r: 100 · g: 110 · b: 120")).toBeVisible();
  await modal
    .getByText("r: 100 · g: 110 · b: 120")
    .locator("..")
    .getByRole("button", { name: "Open in full" })
    .click();
  const extFullFrame = page.getByTestId("widget-full-dialog").locator("iframe").contentFrame();
  await expect(extFullFrame.getByTestId("color-hex")).toHaveText("#646E78");
  await extFullFrame.getByLabel("Red", { exact: true }).fill("160");
  await page.getByTestId("btn-close-widget-full").click();
  await expect(modal.getByText("r: 160 · g: 110 · b: 120")).toBeVisible();

  // Broken widget falls back to generic schema editor with saved {130, 140, 150}
  await expect(modal.getByText("Schema editor (widget fallback)")).toBeVisible();

  // Start Run via enclosing form action
  const createRunPromise = page.waitForResponse(
    (res) => res.url().endsWith("/api/v1/runs") && res.request().method() === "POST",
  );
  await modal.getByRole("button", { name: "Start Run" }).click();
  const createRunResp = await createRunPromise;
  expect(createRunResp.ok()).toBeTruthy();
  const { run_id: runId } = (await createRunResp.json()) as { run_id: string };

  // Switch back to Stepper tab inside Run Inspection mode
  await page.getByRole("tab", { name: "Stepper", exact: true }).click();

  // 3. Typed checkpoint: edit in mini, expand to full, return, unmount/remount, reject invalid draft with 0 answers, correct & submit once
  const extCard = page
    .locator('[data-testid="checkpoint-card-cp_0"]')
    .filter({ hasText: "node: ext_review" });
  await expect(extCard).toBeVisible({ timeout: 25000 });

  const extMiniIframeEl = extCard.locator("iframe");
  const firstInstanceId = await extMiniIframeEl.getAttribute("data-instance-id");
  const extMini = extMiniIframeEl.contentFrame();
  await expect(extMini.getByTestId("color-hex")).toHaveText("#2080B4");

  // Edit to invalid value (r = 240 > max_channel 200) in mini
  await extMini.getByLabel("Red").fill("240");
  await expect(extMini.getByTestId("color-hex")).toHaveText("#F080B4");

  // Expand to full, verify identical draft & frozen context, toggle local gesture, and close
  await extCard.getByRole("button", { name: "Open in full" }).click();
  const cpFullDialog = page.getByTestId("widget-full-dialog");
  const cpFullFrame = cpFullDialog.locator("iframe").contentFrame();
  await expect(cpFullFrame.getByTestId("color-context")).toHaveText("Max channel: 200");
  await expect(cpFullFrame.getByLabel("Red", { exact: true })).toHaveValue("240");
  await cpFullFrame.getByTestId("toggle-preview-pulse").click();
  await cpFullDialog.getByTestId("btn-close-widget-full").click();
  await expect(extMini.getByLabel("Red")).toHaveValue("240");

  // Opening and closing full recorded zero answers on ext_review
  let state = await fetchRun(page, runId);
  expect(
    state.checkpoints.find((c) => c.node_id === "ext_review")?.answer,
  ).toBeNull();
  expect(
    state.decisions.filter((d) => d.kind === "checkpoint" && d.outcome === "answered"),
  ).toHaveLength(0);

  // Unmount and remount: switch to Graph (Graph dock mounts a new frame with the same draft),
  // select core_hex so zero ext_review checkpoint frames remain mounted, then return to Stepper
  await page.getByRole("tab", { name: "Graph", exact: true }).click();
  await expect(extCard.locator("iframe").contentFrame().getByLabel("Red")).toHaveValue("240");
  const graphInstanceId = await extCard.locator("iframe").getAttribute("data-instance-id");
  expect(graphInstanceId).not.toBe(firstInstanceId);
  await page.getByTestId("graph-node-core_hex").locator(".flow-node-header").click();
  await expect(extCard).toHaveCount(0);
  await page.getByRole("tab", { name: "Stepper", exact: true }).click();
  await expect(extCard).toBeVisible();
  const remountedInstanceId = await extCard.locator("iframe").getAttribute("data-instance-id");
  expect(remountedInstanceId).not.toBe(firstInstanceId);
  expect(remountedInstanceId).not.toBe(graphInstanceId);
  await expect(extCard.locator("iframe").contentFrame().getByLabel("Red")).toHaveValue("240");

  // Submit invalid draft (240 > max_channel 200): records zero answers and retains draft
  await extCard.getByRole("button", { name: "Submit" }).click();
  await expect(extCard.getByRole("alert")).toContainText("max_channel 200");
  state = await fetchRun(page, runId);
  expect(
    state.checkpoints.find((c) => c.node_id === "ext_review")?.answer,
  ).toBeNull();
  expect(
    state.decisions.filter((d) => d.kind === "checkpoint" && d.outcome === "answered"),
  ).toHaveLength(0);
  await expect(extCard.locator("iframe").contentFrame().getByLabel("Red")).toHaveValue("240");

  // Correct draft to r = 180 and submit once
  await extCard.locator("iframe").contentFrame().getByLabel("Red").fill("180");
  await expect(extCard.locator("iframe").contentFrame().getByTestId("color-hex")).toHaveText(
    "#B480B4",
  );
  await extCard.getByRole("button", { name: "Submit" }).click();
  await expect(extCard).toHaveCount(0);

  // Also submit the core-provided typed checkpoint (core_ask)
  const coreCard = page
    .locator('[data-testid="checkpoint-card-cp_0"]')
    .filter({ hasText: "node: core_ask" });
  await expect(coreCard).toBeVisible();
  await expect(
    coreCard.locator("iframe").contentFrame().getByTestId("color-hex"),
  ).toHaveText("#5A8C38");
  await coreCard.getByRole("button", { name: "Open in full" }).click();
  const coreReviewDialog = page.getByTestId("widget-full-dialog");
  const reviewFrame = coreReviewDialog.locator("iframe").contentFrame();
  const reviewRed = reviewFrame.getByLabel("Red", { exact: true });
  await expect(reviewFrame.getByRole("slider", { name: "Red slider" })).toHaveAttribute("max", "200");
  await reviewRed.fill("245");
  await expect(reviewRed).toHaveValue("200");
  await reviewRed.fill("90");
  const reference = reviewFrame.getByAltText("Color reference");
  await expect(reference).toHaveAttribute("src", /\/api\/v1\/artifact-grants\//);
  await expect.poll(() => reference.evaluate((image: HTMLImageElement) => image.naturalWidth))
    .toBeGreaterThan(0);
  expect((await fetchRun(page, runId)).checkpoints.find((c) => c.node_id === "core_ask")?.answer)
    .toBeNull();
  await coreReviewDialog.getByTestId("btn-close-widget-full").click();
  await coreCard.getByRole("button", { name: "Submit" }).click();

  // 4. Completed run inspection: outputs & decision history support mini + Open in full and ignore attempted draft writes
  const approvedCoreOut = page.getByTestId("stage-output-typed-core_ask.color");
  await expect(approvedCoreOut).toBeVisible({ timeout: 25000 });

  // Verify clean durable values (no local UI gesture keys in submitted answer)
  state = await fetchRun(page, runId);
  expect(state.status).toBe("SUCCESS");
  const extDecision = state.decisions.find(
    (d) => d.kind === "checkpoint" && d.node_id === "ext_review",
  );
  expect(extDecision?.answer).toEqual({
    $typed: { r: 180, g: 128, b: 180 },
  });
  const outMiniIframe = approvedCoreOut.locator("iframe");
  await expect(
    outMiniIframe.contentFrame().getByTestId("rgb-widget-root"),
  ).toHaveAttribute("data-editable", "false");
  await expect(
    outMiniIframe.contentFrame().getByTestId("color-hex"),
  ).toHaveText("#5A8C38");

  // Attempt a forged draft postMessage from inside the completed run's widget iframe -> host ignores it
  const outInstId = await outMiniIframe.getAttribute("data-instance-id");
  const outBindId = await outMiniIframe.getAttribute("data-binding-id");
  await outMiniIframe.contentFrame().locator("body").evaluate(
    (_body, { instanceId, bindingId }) => {
      window.parent.postMessage(
        {
          protocol: "plynx.widget.v1",
          instance_id: instanceId,
          binding_id: bindingId,
          type: "draft",
          value: { r: 1, g: 2, b: 3 },
        },
        "*",
      );
    },
    { instanceId: outInstId, bindingId: outBindId },
  );
  await expect(
    outMiniIframe.contentFrame().getByTestId("color-hex"),
  ).toHaveText("#5A8C38");

  // Full-only output shows compact summary + Open in full
  const fullOnlyOut = page.getByTestId("stage-output-typed-variants.full_out");
  await expect(fullOnlyOut).toContainText("r: 160 · g: 110 · b: 120");
  await fullOnlyOut.getByRole("button", { name: "Open in full" }).click();
  const roFullDialog = page.getByTestId("widget-full-dialog");
  await expect(roFullDialog).toContainText("Read-only");
  const roFullFrame = roFullDialog.locator("iframe").contentFrame();
  await expect(roFullFrame.getByTestId("color-hex")).toHaveText("#A06E78");
  await expect(roFullFrame.getByLabel("Red", { exact: true })).toBeDisabled();
  // Local playback/preview gesture still works in read-only completed run
  await roFullFrame.getByTestId("toggle-preview-pulse").click();
  await expect(roFullFrame.getByTestId("rgb-widget-root")).toHaveAttribute(
    "data-preview-pulse",
    "true",
  );
  await roFullDialog.getByTestId("btn-close-widget-full").click();

  // Decision history under Technical details -> Activity shows Open in full and opens read-only full view
  const stageCard = page.getByTestId("stage-card-review");
  await stageCard.locator("summary", { hasText: "Technical details" }).click();
  const historyHost = stageCard.locator(`[data-testid="history-typed-${extDecision!.sequence}"]`);
  await expect(historyHost.getByRole("button", { name: "Open in full" })).toBeVisible();
  await historyHost.getByRole("button", { name: "Open in full" }).click();
  const histDialog = page.getByTestId("widget-full-dialog");
  await expect(
    histDialog.locator("iframe").contentFrame().getByTestId("color-hex"),
  ).toHaveText("#B480B4");
  await histDialog.getByTestId("btn-close-widget-full").click();

  // 5. Standalone HTML report output keeps its existing HtmlPreviewer viewer
  await stageCard.getByRole("button", { name: "Preview Swatch HTML" }).click();
  const reportFrame = page
    .frameLocator('iframe[title="Interactive HTML preview"]')
    .frameLocator('iframe[title="Report"]');
  await expect(reportFrame.locator("#report-heading")).toHaveText("Swatch #B480B4");
  await expect(
    page.getByTestId("artifact-preview-dialog").getByRole("button", { name: "View source" }),
  ).toBeVisible();
  await page.getByTestId("artifact-preview-dialog").getByRole("button", { name: "Close dialog" }).click();
});

test("rejects stale frames/occurrences after reset and falls back cleanly when a widget is missing", async ({
  page,
  context,
}) => {
  test.setTimeout(90000);

  // 1. Old frame after reset
  const createRes = await page.request.post(`${serverUrl}/api/v1/runs`, {
    data: {
      workflow_path: "workflows/reset-typed.yaml",
      workflow: {
        version: 1,
        name: "reset_typed",
        nodes: {
          review: {
            op: "palette/ops:review_color",
            inputs: { color: { r: 20, g: 40, b: 60 }, max_channel: 200 },
          },
        },
      },
    },
  });
  expect(createRes.ok()).toBeTruthy();
  const { run_id: runId } = (await createRes.json()) as { run_id: string };

  await page.goto(`${serverUrl}/#/runs/${runId}`);
  const staleTab = await context.newPage();
  await staleTab.goto(`${serverUrl}/#/runs/${runId}`);

  await expect(page.getByTestId("run-status-badge")).toHaveText("WAITING_FOR_USER", {
    timeout: 25000,
  });
  await expect(staleTab.getByTestId("checkpoint-card-cp_0")).toBeVisible();

  const beforeReset = await fetchRun(page, runId);
  const oldOccurrenceId = beforeReset.checkpoints[0].occurrence_id!;
  const staleIframe = staleTab.getByTestId("checkpoint-card-cp_0").locator("iframe");
  const oldInstanceId = await staleIframe.getAttribute("data-instance-id");
  const oldBindingId = await staleIframe.getAttribute("data-binding-id");

  // Hold staleTab's checkpoint answer request in transit across reset -> resume
  let releaseStaleSubmit!: () => void;
  const staleSubmitGate = new Promise<void>((resolve) => {
    releaseStaleSubmit = resolve;
  });
  const heldStaleReq = staleTab.waitForEvent("request", (req) =>
    req.url().endsWith("/checkpoints/review/cp_0/answer"),
  );
  await staleTab.route("**/checkpoints/review/cp_0/answer", async (route) => {
    await staleSubmitGate;
    await route.continue();
  });
  await staleIframe.contentFrame().getByLabel("Red").fill("50");
  await staleTab.getByTestId("checkpoint-card-cp_0").getByRole("button", { name: "Submit" }).click();
  const intercepted = await heldStaleReq;
  expect(intercepted.postDataJSON().occurrence_id).toBe(oldOccurrenceId);

  // Reset operation on main page and resume to open a fresh checkpoint occurrence
  await page.getByRole("tab", { name: "Graph", exact: true }).click();
  await page.getByTestId("graph-node-review").locator(".flow-node-header").click();
  await page
    .getByRole("group", { name: "Run actions" })
    .getByRole("button", { name: "Reset Operation" })
    .click();
  await page.getByRole("button", { name: "Confirm reset" }).click();
  await expect(page.getByTestId("run-status-badge")).toHaveText("PENDING");
  await page.getByRole("button", { name: "Resume Run" }).click();
  await page.getByRole("tab", { name: "Stepper", exact: true }).click();

  const freshCard = page.getByTestId("checkpoint-card-cp_0");
  await expect(freshCard).toBeVisible({ timeout: 25000 });
  const afterReset = await fetchRun(page, runId);
  const newOccurrenceId = afterReset.checkpoints[0].occurrence_id!;
  expect(newOccurrenceId).not.toBe(oldOccurrenceId);

  // Stale postMessage bearing oldInstanceId / oldBindingId is discarded by the fresh frame host
  const freshIframe = freshCard.locator("iframe");
  await expect(
    freshIframe.contentFrame().getByTestId("color-hex"),
  ).toHaveText("#14283C");
  await freshIframe.contentFrame().locator("body").evaluate(
    (_body, { instanceId, bindingId }) => {
      window.parent.postMessage(
        {
          protocol: "plynx.widget.v1",
          instance_id: instanceId,
          binding_id: bindingId,
          type: "draft",
          value: { r: 199, g: 199, b: 199 },
        },
        "*",
      );
    },
    { instanceId: oldInstanceId, bindingId: oldBindingId },
  );
  await expect(
    freshIframe.contentFrame().getByTestId("color-hex"),
  ).toHaveText("#14283C");

  // Releasing the stale tab's in-flight submission returns 409 and leaves the fresh occurrence unanswered
  const staleRespPromise = staleTab.waitForResponse((res) =>
    res.url().endsWith("/checkpoints/review/cp_0/answer"),
  );
  releaseStaleSubmit();
  expect((await staleRespPromise).status()).toBe(409);
  expect((await fetchRun(page, runId)).checkpoints[0].answer).toBeNull();
  await staleTab.close();

  // Complete fresh occurrence
  await freshIframe.contentFrame().getByLabel("Green").fill("150");
  await freshCard.getByRole("button", { name: "Submit" }).click();
  await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS", {
    timeout: 25000,
  });

  // 2. Missing widget on checkpoint falls back cleanly to generic schema editor
  const missingRes = await page.request.post(`${serverUrl}/api/v1/runs`, {
    data: {
      workflow_path: "workflows/missing-widget.yaml",
      workflow: {
        version: 1,
        name: "missing_widget",
        nodes: {
          ask: {
            op: "palette/ops:review_missing_widget",
            inputs: { color: { r: 15, g: 25, b: 35 } },
          },
        },
      },
    },
  });
  expect(missingRes.ok()).toBeTruthy();
  const { run_id: missingRunId } = (await missingRes.json()) as { run_id: string };

  await page.goto(`${serverUrl}/#/runs/${missingRunId}`);
  await expect(page.getByTestId("run-status-badge")).toHaveText("WAITING_FOR_USER", {
    timeout: 25000,
  });
  const missingCard = page.getByTestId("checkpoint-card-cp_0");
  await expect(missingCard.getByText("Schema editor (widget fallback)")).toBeVisible();
  await expect(missingCard.getByLabel("r", { exact: true })).toHaveValue("15");
  await missingCard.getByLabel("r", { exact: true }).fill("99");
  await missingCard.getByRole("button", { name: "Submit" }).click();
  await expect(page.getByTestId("run-status-badge")).toHaveText("SUCCESS", {
    timeout: 25000,
  });

  const finalMissingState = await fetchRun(page, missingRunId);
  expect(
    finalMissingState.decisions.find((d) => d.kind === "checkpoint")?.answer,
  ).toEqual({
    $typed: { r: 99, g: 25, b: 35 },
  });
});

const styleThemes = {
  light: {
    name: "Day",
    body: "rgb(243, 243, 243)",
    grid: "rgb(250, 250, 250)",
    input: "rgb(246, 246, 246)",
    button: "rgb(248, 248, 248)",
    text: "rgb(35, 35, 35)",
    label: "rgb(80, 80, 80)",
    border: "rgb(212, 212, 212)",
    error: "rgb(171, 48, 38)",
    focus: "rgb(16, 77, 138)",
  },
  dark: {
    name: "Night",
    body: "rgb(36, 36, 36)",
    grid: "rgb(51, 51, 51)",
    input: "rgb(28, 28, 28)",
    button: "rgb(48, 48, 48)",
    text: "rgb(235, 235, 235)",
    label: "rgb(176, 176, 176)",
    border: "rgb(64, 64, 64)",
    error: "rgb(255, 128, 118)",
    focus: "rgb(61, 145, 245)",
  },
};

type ColorScheme = keyof typeof styleThemes;

async function expectWidgetStyles(frame: FrameLocator, scheme: ColorScheme) {
  const theme = styleThemes[scheme];
  const body = frame.locator("body");
  const grid = frame.locator(".caption-grid");
  const input = frame.getByRole("textbox", { name: "Caption" });
  const button = frame.getByRole("button", { name: "Clear" });
  await expect(frame.locator("html")).toHaveCSS("color-scheme", scheme);
  await expect(frame.locator("html")).toHaveCSS("padding", "6px");
  await expect(frame.locator("#plynx-widget-base-v1")).toHaveCount(1);
  await expect(body).toHaveCSS("background-color", theme.body);
  await expect(body).toHaveCSS("margin", "0px");
  await expect(body).toHaveCSS("padding", "0px");
  await expect.poll(() => body.evaluate((element) =>
    window.innerHeight - Math.ceil(element.getBoundingClientRect().height),
  )).toBe(12);
  await expect(grid).toHaveCSS("background-color", theme.grid);
  await expect(grid).toHaveCSS("display", "grid");
  await expect(grid).toHaveCSS("gap", "6px");
  await expect(grid).toHaveCSS("padding", "4px");
  await expect(grid).toHaveCSS("margin-bottom", "4px");
  await expect(grid).toHaveCSS("border-top", `1px solid ${theme.border}`);
  await expect(input).toHaveCSS("background-color", theme.input);
  await expect(input).toHaveCSS("color", theme.text);
  await expect(input).toHaveCSS("font-family", /-apple-system.+sans-serif/);
  await expect(input).toHaveCSS("font-size", "14px");
  await expect(input).toHaveCSS("font-weight", "400");
  await expect(input).toHaveCSS("line-height", "19.6px");
  await expect(input).toHaveCSS("padding", "4px 8px");
  await expect(input).toHaveCSS("border-top", `1px solid ${theme.border}`);
  await expect(input).toHaveCSS("border-radius", "5px");
  await input.evaluate((element) => element.setAttribute("aria-invalid", "true"));
  await expect(input).toHaveCSS("border-top-color", theme.error);
  await input.evaluate((element) => element.removeAttribute("aria-invalid"));
  await expect(frame.locator("code")).toHaveCSS("font-family", /ui-monospace.+monospace/);
  await expect(frame.locator("label")).toHaveCSS("font-size", "12px");
  await expect(frame.locator("label")).toHaveCSS("font-weight", "600");
  await expect(frame.locator("label")).toHaveCSS("color", theme.label);
  await expect(button).toHaveCSS("background-color", theme.button);
  await expect(button).toHaveCSS("border-top", `1px solid ${theme.border}`);
}

async function expectKeyboardFocus(frame: FrameLocator, scheme: ColorScheme) {
  const input = frame.getByRole("textbox", { name: "Caption" });
  await expect(input).toBeFocused();
  await expect(frame.locator("input:focus-visible")).toHaveCount(1);
  await expect(input).toHaveCSS("outline-color", styleThemes[scheme].focus);
  await expect(input).toHaveCSS("outline-style", "solid");
  await expect(input).toHaveCSS("outline-width", "2px");
  await expect(input).toHaveCSS("outline-offset", "2px");
}

for (const initial of ["light", "dark"] as const) {
  test(`styles the unchanged v1 pack from first render in ${styleThemes[initial].name} and preserves state on theme updates`, async ({ page }) => {
    await page.emulateMedia({ colorScheme: initial });
    await page.goto(`${serverUrl}/#/editor/workflows/style_v1.yaml`);
    await page.getByRole("tab", { name: "Graph", exact: true }).click();
    await page.getByTestId("graph-node-caption").locator(".flow-node-header").click();

    const iframe = page.getByTestId("inspector-input-caption-mini-iframe");
    const frame = iframe.contentFrame();
    const input = frame.getByRole("textbox", { name: "Caption" });
    const audio = frame.locator("audio");
    const readFixture = () => frame.locator("body").evaluate(() => {
      const fixtureWindow = window as Window & {
        styleV1Fixture: {
          startup: { scheme: string; fontSize: string; gridGap: string };
          state: WidgetHostStatePayload;
        };
      };
      return fixtureWindow.styleV1Fixture;
    });
    await expect(input).toHaveValue("Draft caption");
    const instanceId = await iframe.getAttribute("data-instance-id");
    expect((await readFixture()).startup).toEqual({ scheme: initial, fontSize: "14px", gridGap: "6px" });
    expect((await readFixture()).state.styling.version).toBe(1);
    await expectWidgetStyles(frame, initial);

    await expect(audio).toHaveJSProperty("duration", 4);
    await audio.evaluate((element: HTMLAudioElement) => {
      element.currentTime = 1.75;
    });
    await expect(audio).toHaveJSProperty("seeking", false);
    await expect(audio).toHaveJSProperty("currentTime", 1.75);
    await frame.getByRole("button", { name: "Clear" }).focus();
    await page.keyboard.press("Shift+Tab");
    await expectKeyboardFocus(frame, initial);
    await input.evaluate((element: HTMLInputElement) => element.setSelectionRange(0, 0));
    await page.keyboard.insertText("Edited ");
    await expect(input).toHaveValue("Edited Draft caption");

    const next = initial === "light" ? "dark" : "light";
    // Activate the header handler without moving keyboard focus out of the frame.
    await page.getByRole("button", { name: `Switch to ${styleThemes[next].name} theme` })
      .evaluate((button: HTMLButtonElement) => button.click());
    await expectWidgetStyles(frame, next);
    await expectKeyboardFocus(frame, next);
    await expect(iframe).toHaveAttribute("data-instance-id", instanceId!);
    await expect(input).toHaveValue("Edited Draft caption");
    await expect(audio).toHaveJSProperty("currentTime", 1.75);
    const { startup, state } = await readFixture();
    expect(startup.scheme).toBe(initial);
    expect(state.value).toEqual({ text: "Edited Draft caption" });
    expect(state.styling.color_scheme).toBe(next);

    // Simulate a later v1 host adding a resolved token. Keep the pack assets unchanged.
    await iframe.evaluate((element: HTMLIFrameElement, payload) => {
      element.contentWindow!.postMessage({
        protocol: "plynx.widget.v1",
        instance_id: element.dataset.instanceId,
        binding_id: element.dataset.bindingId,
        type: "update",
        payload: {
          ...payload,
          styling: {
            ...payload.styling,
            tokens: { ...payload.styling.tokens, "--plynx-widget-surface-highlight": "#abcdef" },
          },
        },
      }, "*");
    }, state);
    await expect.poll(() => frame.locator("html").evaluate((root) =>
      getComputedStyle(root).getPropertyValue("--plynx-widget-surface-highlight").trim(),
    )).toBe("#abcdef");
    await expectWidgetStyles(frame, next);
    await expectKeyboardFocus(frame, next);
    await expect(iframe).toHaveAttribute("data-instance-id", instanceId!);
    await expect(input).toHaveValue("Edited Draft caption");
    await expect(audio).toHaveJSProperty("currentTime", 1.75);
  });
}
