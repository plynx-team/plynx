import { spawn, type ChildProcess } from "node:child_process";
import { cpSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import http from "node:http";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type FrameLocator, type Page } from "@playwright/test";
import type { ResetPlan, RunState } from "../src/api/types.gen";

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
  tempRoot = mkdtempSync(path.join(os.tmpdir(), "plynx-m5-video-"));
  workspaceDir = path.join(tempRoot, "workspace");
  cpSync(
    path.join(repoRoot, "examples", "workflows", "video_clip_review.yaml"),
    path.join(workspaceDir, "workflows", "video_clip_review.yaml"),
    { recursive: true },
  );
  cpSync(
    path.join(repoRoot, "examples", "samples", "color_segments_offset.webm"),
    path.join(workspaceDir, "examples", "samples", "color_segments_offset.webm"),
    { recursive: true },
  );
  const packsPath = path.join(repoRoot, "examples", "custom_packs").split(path.sep).join("/");
  writeFileSync(
    path.join(workspaceDir, "plynx.yaml"),
    `workflows:\n  - workflows\npacks:\n  - "${packsPath}"\n`,
    "utf8",
  );

  const port = await findFreePort();
  serverUrl = `http://127.0.0.1:${port}`;
  const uvBin = process.env.UV_BIN || "uv";
  const plynxBin = path.join(repoRoot, ".venv", "bin", "plynx");
  const useVenvBin = process.platform !== "win32";
  const childEnv = {
    ...process.env,
    PLYNX_ARTIFACT_GRANT_TTL_SECONDS: "3",
  };

  serverProc = useVenvBin
    ? spawn(plynxBin, ["ui", "--no-browser", "--port", String(port)], {
        cwd: workspaceDir,
        env: childEnv,
        stdio: "pipe",
      })
    : spawn(
        uvBin,
        ["run", "--project", repoRoot, "plynx", "ui", "--no-browser", "--port", String(port)],
        {
          cwd: workspaceDir,
          env: childEnv,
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

async function waitForRunStatus(
  page: Page,
  runId: string,
  expected: RunState["status"],
  timeoutMs = 35000,
): Promise<RunState> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const state = await fetchRun(page, runId);
    if (state.status === expected) return state;
    if (state.status === "FAILED" || state.status === "CANCELED") {
      throw new Error(`Run ${runId} entered ${state.status}: ${state.error}`);
    }
    await page.waitForTimeout(250);
  }
  throw new Error(`Timed out waiting for run ${runId} status ${expected}`);
}

async function sampleRenderedVideoRgb(
  frame: FrameLocator,
  videoId = "clip-preview-video",
): Promise<[number, number, number]> {
  return await frame
    .getByTestId(videoId)
    .evaluate((el) => {
      const video = el as HTMLVideoElement;
      if (video.readyState < 2 || video.videoWidth === 0 || video.videoHeight === 0) {
        return [-1, -1, -1] as [number, number, number];
      }
      const canvas = document.createElement("canvas");
      canvas.width = 24;
      canvas.height = 14;
      const ctx = canvas.getContext("2d");
      if (!ctx) return [-1, -1, -1] as [number, number, number];
      ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
      const px = ctx.getImageData(12, 7, 1, 1).data;
      return [px[0], px[1], px[2]] as [number, number, number];
    });
}

async function dragHandleToFraction(
  page: Page,
  frame: FrameLocator,
  handleTestId: string,
  targetFraction: number,
  steps = 16,
): Promise<void> {
  const trackBox = await frame.getByTestId("clip-timeline-track").boundingBox();
  const handleBox = await frame.getByTestId(handleTestId).boundingBox();
  expect(trackBox).not.toBeNull();
  expect(handleBox).not.toBeNull();
  const startX = handleBox!.x + handleBox!.width / 2;
  const startY = handleBox!.y + handleBox!.height / 2;
  const endX = trackBox!.x + trackBox!.width * targetFraction;
  const endY = trackBox!.y + trackBox!.height / 2;

  await page.mouse.move(startX, startY);
  await page.mouse.down();
  await page.mouse.move(endX, endY, { steps });
  await page.mouse.up();
}

interface ExtractedFrameRow {
  image: string;
  source_pts: number;
  source_seconds: number;
  offset_ms: number;
  seconds: number;
  time_base: [number, number];
  width: number;
  height: number;
}

interface ExtractedManifest {
  schema_version: number;
  source_first_pts: number;
  source_offset_ms: number;
  duration_ms: number;
  clip: { start_ms: number; end_ms: number };
  frames: Array<ExtractedFrameRow>;
}

test("proves clip review on nonzero-offset video: drag handles, verify rendered frames, byte-range EOF seeks, grant expiry & renewal, timestamp alignment, and read-only replay after reset", async ({
  page,
}) => {
  test.setTimeout(120000);

  const observedPartialResponses: Array<{ url: string; contentRange: string | null }> = [];
  page.on("response", (res) => {
    if (res.url().includes("/api/v1/artifact-grants/") && res.status() === 206) {
      observedPartialResponses.push({
        url: res.url(),
        contentRange: res.headers()["content-range"] ?? null,
      });
    }
  });

  // 1. Launch workflow and wait for typed clip review checkpoint
  await page.goto(`${serverUrl}/#/editor/workflows/video_clip_review.yaml`);
  await page.getByTestId("btn-run-workflow").click();
  const launchModal = page.getByTestId("run-inputs-modal");
  await expect(launchModal).toBeVisible();

  await launchModal.getByRole("button", { name: "Browse server for file" }).click();
  for (const name of ["examples/", "samples/", "color_segments_offset.webm"]) {
    await page.getByRole("button", { name, exact: true }).click();
  }
  const createRespPromise = page.waitForResponse(
    (res) => res.url().endsWith("/api/v1/runs") && res.request().method() === "POST",
  );
  await launchModal.getByRole("button", { name: "Start Run" }).click();
  const createResp = await createRespPromise;
  expect(createResp.ok()).toBeTruthy();
  const { run_id: runId } = (await createResp.json()) as { run_id: string };

  const waitingState = await waitForRunStatus(page, runId, "WAITING_FOR_USER");
  expect(waitingState.checkpoints[0].answer).toBeNull();

  const cpCard = page.getByTestId("checkpoint-card-cp_0");
  await expect(cpCard).toBeVisible({ timeout: 25000 });
  const miniFrame = cpCard.getByTestId("checkpoint-typed-cp_0-mini-iframe").contentFrame();
  await expect(miniFrame.getByTestId("clip-mini-range")).toHaveText("00:00.300 – 00:02.700");
  await expect(miniFrame.getByTestId("clip-mini-badge")).toHaveText("Suggested");

  const miniVideo = miniFrame.getByTestId("clip-mini-video");
  await expect(miniVideo).toBeVisible();
  expect(await miniVideo.evaluate((el) => (el as HTMLVideoElement).paused)).toBe(true);
  await expect.poll(() => miniVideo.evaluate((el) => (el as HTMLVideoElement).currentTime))
    .toBeCloseTo(7.8, 2);
  await expect.poll(async () => {
    const [r, g, b] = await sampleRenderedVideoRgb(miniFrame, "clip-mini-video");
    return r > 170 && r > g + 80 && r > b + 80;
  }).toBe(true);

  // 3. Open in full: verify suggestion badge, nonzero source offset, and initial Red frame at 300 ms
  await cpCard.getByRole("button", { name: "Open in full" }).click();
  const fullDialog = page.getByTestId("widget-full-dialog");
  await expect(fullDialog).toBeVisible();
  let fullFrame = fullDialog.locator("iframe").contentFrame();

  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-video-ready",
    "true",
    { timeout: 15000 },
  );
  await expect(fullFrame.getByTestId("suggestion-badge")).toBeVisible();
  await expect(fullFrame.getByTestId("clip-source-offset")).toContainText("+7500 ms");

  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return r > 170 && r > g + 80 && r > b + 80;
    })
    .toBe(true);

  const firstGrantUrl = await fullFrame
    .getByTestId("clip-preview-video")
    .evaluate((v) => (v as HTMLVideoElement).currentSrc);
  expect(firstGrantUrl).toContain("/api/v1/artifact-grants/");

  // 4. Drag Start handle into Green segment (~1300 ms) and verify rendered Green frame + coalescing settle
  await dragHandleToFraction(page, fullFrame, "handle-start", 1300 / 3000, 18);
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute("data-seeking", "false");
  const startMs1 = Number(
    await fullFrame.getByTestId("clip-widget-root").getAttribute("data-start-ms"),
  );
  expect(startMs1).toBeGreaterThanOrEqual(1100);
  expect(startMs1).toBeLessThanOrEqual(1500);
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-settled-ms",
    String(startMs1),
  );
  await expect(fullFrame.getByTestId("preview-target-label")).toHaveText("Start boundary");
  await expect(fullFrame.getByTestId("displayed-time-ms")).toContainText(`(${startMs1} ms)`);
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return g > 130 && g > r + 60 && g > b + 40;
    })
    .toBe(true);

  // 5. Drag End handle near EOF into Blue segment (~2900 ms) and verify rendered Blue frame
  await dragHandleToFraction(page, fullFrame, "handle-end", 2900 / 3000, 18);
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute("data-seeking", "false");
  const endMs1 = Number(
    await fullFrame.getByTestId("clip-widget-root").getAttribute("data-end-ms"),
  );
  expect(endMs1).toBeGreaterThanOrEqual(2750);
  expect(endMs1).toBeLessThanOrEqual(3000);
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-settled-ms",
    String(endMs1),
  );
  await expect(fullFrame.getByTestId("preview-target-label")).toHaveText("End boundary");
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return b > 170 && b > r + 80 && b > g + 50;
    })
    .toBe(true);

  expect(observedPartialResponses.length).toBeGreaterThan(0);

  // 6. Drag independent playhead back into Red (~200 ms) without altering [startMs1, endMs1), then Play selection
  await dragHandleToFraction(page, fullFrame, "handle-playhead", 200 / 3000, 8);
  await expect(fullFrame.getByTestId("preview-target-label")).toHaveText("Playhead");
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return r > 170 && r > g + 80 && r > b + 80;
    })
    .toBe(true);
  expect(
    Number(await fullFrame.getByTestId("clip-widget-root").getAttribute("data-start-ms")),
  ).toBe(startMs1);
  expect(
    Number(await fullFrame.getByTestId("clip-widget-root").getAttribute("data-end-ms")),
  ).toBe(endMs1);

  await fullFrame.getByTestId("btn-play-selection").click();
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-playing-selection",
    "false",
    { timeout: 10000 },
  );

  // Local scrubbing and playback never submit the checkpoint
  const stillWaiting = await fetchRun(page, runId);
  expect(stillWaiting.checkpoints[0].answer).toBeNull();

  // Keep the changed range inside the modal until Accept.
  await expect(miniFrame.getByTestId("clip-mini-range")).toHaveText("00:00.300 – 00:02.700");
  await fullDialog.getByTestId("btn-close-widget-full").click();
  const discard = page.getByRole("alertdialog", { name: "Discard changes?" });
  await expect(discard).toBeVisible();
  await discard.getByRole("button", { name: "Keep editing" }).click();
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute("data-start-ms", String(startMs1));
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute("data-end-ms", String(endMs1));
  await fullDialog.getByRole("button", { name: "Accept", exact: true }).click();
  await expect(fullDialog).toHaveCount(0);

  // Let the grant expire, then reopen to check the accepted range and renew playback.
  await page.waitForTimeout(3300);
  const cleanResp = await page.request.post(`${serverUrl}/api/v1/clean`, {
    data: { days: 0, dry_run: false },
  });
  expect(cleanResp.ok()).toBeTruthy();

  const expiredCheck = await page.request.get(firstGrantUrl, {
    headers: { Range: "bytes=0-31" },
  });
  expect(expiredCheck.status()).toBe(403);
  expect(((await expiredCheck.json()) as { error: { code: string } }).error.code).toBe(
    "grant_expired",
  );

  await cpCard.getByRole("button", { name: "Open in full" }).click();
  await expect(fullDialog).toBeVisible();
  fullFrame = fullDialog.locator("iframe").contentFrame();
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-video-ready",
    "true",
    { timeout: 15000 },
  );
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute("data-start-ms", String(startMs1));
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute("data-end-ms", String(endMs1));
  const reopenedGrantUrl = await fullFrame
    .getByTestId("clip-preview-video")
    .evaluate((v) => (v as HTMLVideoElement).currentSrc);
  expect(reopenedGrantUrl).not.toBe(firstGrantUrl);

  // Seek near EOF after reopen and verify Blue frame renders; also test in-place renewal after expiry while mounted
  await dragHandleToFraction(page, fullFrame, "handle-playhead", 2850 / 3000, 6);
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return b > 170 && b > r + 80 && b > g + 50;
    })
    .toBe(true);

  await page.waitForTimeout(3200);
  await dragHandleToFraction(page, fullFrame, "handle-playhead", startMs1 / 3000, 4);
  await expect
    .poll(async () =>
      Number(
        (await fullFrame
          .getByTestId("clip-widget-root")
          .getAttribute("data-grant-renewals")) ?? "0",
      ),
    )
    .toBeGreaterThanOrEqual(1);
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return g > 130 && g > r + 60 && g > b + 40;
    })
    .toBe(true);

  await fullDialog.getByTestId("btn-close-widget-full").click();
  await expect(fullDialog).toHaveCount(0);

  // 8. Submit once via host Submit button and verify extracted frame timestamps on nonzero-offset footage
  await cpCard.getByTestId("btn-submit-typed-cp_0").click();
  const completed1 = await waitForRunStatus(page, runId, "SUCCESS");
  expect(completed1.nodes.extract.status).toBe("SUCCESS");

  const manifestResp1 = await page.request.get(
    `${serverUrl}/api/v1/runs/${runId}/nodes/extract/outputs/manifest`,
  );
  expect(manifestResp1.ok()).toBeTruthy();
  const manifest1 = (await manifestResp1.json()) as ExtractedManifest;
  expect(manifest1.source_first_pts).toBe(7500);
  expect(manifest1.source_offset_ms).toBe(7500);
  expect(manifest1.clip).toEqual({ start_ms: startMs1, end_ms: endMs1 });
  expect(manifest1.frames.length).toBeGreaterThanOrEqual(12);
  for (const row of manifest1.frames) {
    expect(row.offset_ms).toBeGreaterThanOrEqual(startMs1);
    expect(row.offset_ms).toBeLessThan(endMs1);
    expect(row.source_pts).toBe(7500 + row.offset_ms);
    expect(row.seconds).toBeCloseTo(row.offset_ms / 1000, 6);
  }

  // 9. Reset the review and select a different clip on the same video
  const previewResetResp = await page.request.post(`${serverUrl}/api/v1/runs/${runId}/reset/preview`, {
    data: { roots: ["review"] },
  });
  expect(previewResetResp.ok()).toBeTruthy();
  const resetPlan = (await previewResetResp.json()) as ResetPlan;
  expect(resetPlan.roots).toEqual(["review"]);
  expect(resetPlan.downstream_nodes).toEqual(["extract"]);

  const applyResetResp = await page.request.post(`${serverUrl}/api/v1/runs/${runId}/reset/apply`, {
    data: { roots: ["review"], plan_id: resetPlan.plan_id, acknowledged_writes: [] },
  });
  expect(applyResetResp.ok()).toBeTruthy();

  const resumeResp = await page.request.post(`${serverUrl}/api/v1/runs/${runId}/resume`);
  expect(resumeResp.ok()).toBeTruthy();

  await expect.poll(async () => (await fetchRun(page, runId)).stage_gates.review?.status).toBe("WAITING");
  const gate = (await fetchRun(page, runId)).stage_gates.review;
  const inputResp = await page.request.post(`${serverUrl}/api/v1/runs/${runId}/stages/review/inputs`, {
    data: { occurrence_id: gate.occurrence_id, inputs: { "review.video": "examples/samples/color_segments_offset.webm" } },
  });
  expect(inputResp.ok()).toBeTruthy();

  await expect(cpCard).toBeVisible({ timeout: 15000 });
  await cpCard.getByRole("button", { name: "Open in full" }).click();
  await expect(fullDialog).toBeVisible();
  fullFrame = fullDialog.locator("iframe").contentFrame();
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-video-ready",
    "true",
    { timeout: 15000 },
  );

  // Drag Start into Red (~200 ms) and End into Green (~1600 ms)
  await dragHandleToFraction(page, fullFrame, "handle-start", 200 / 3000, 12);
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return r > 170 && r > g + 80 && r > b + 80;
    })
    .toBe(true);
  const startMs2 = Number(
    await fullFrame.getByTestId("clip-widget-root").getAttribute("data-start-ms"),
  );

  await dragHandleToFraction(page, fullFrame, "handle-end", 1600 / 3000, 12);
  await expect
    .poll(async () => {
      const [r, g, b] = await sampleRenderedVideoRgb(fullFrame);
      return g > 130 && g > r + 60 && g > b + 40;
    })
    .toBe(true);
  const endMs2 = Number(
    await fullFrame.getByTestId("clip-widget-root").getAttribute("data-end-ms"),
  );
  expect(startMs2).toBeLessThan(800);
  expect(endMs2).toBeGreaterThan(1200);
  expect(endMs2).toBeLessThan(2000);

  await fullDialog.getByRole("button", { name: "Accept", exact: true }).click();
  await cpCard.getByTestId("btn-submit-typed-cp_0").click();

  const completed2 = await waitForRunStatus(page, runId, "SUCCESS");

  const manifestResp2 = await page.request.get(
    `${serverUrl}/api/v1/runs/${runId}/nodes/extract/outputs/manifest`,
  );
  expect(manifestResp2.ok()).toBeTruthy();
  const manifest2 = (await manifestResp2.json()) as ExtractedManifest;
  expect(manifest2.clip).toEqual({ start_ms: startMs2, end_ms: endMs2 });
  for (const row of manifest2.frames) {
    expect(row.offset_ms).toBeGreaterThanOrEqual(startMs2);
    expect(row.offset_ms).toBeLessThan(endMs2);
    expect(row.source_pts).toBe(7500 + row.offset_ms);
  }

  const checkpointDecisions = completed2.decisions.filter((d) => d.kind === "checkpoint");
  expect(checkpointDecisions).toHaveLength(2);
  expect(checkpointDecisions[0].outcome).toBe("superseded");
  expect(checkpointDecisions[1].outcome).toBe("answered");

  // 10. Open archived/superseded decision in Stepper Technical details -> Activity in full read-only view
  await page.getByRole("tab", { name: "Stepper", exact: true }).click();
  const reviewStageCard = page.getByTestId("stage-card-review");
  await expect(reviewStageCard).toBeVisible();
  if ((await reviewStageCard.getAttribute("open")) === null) {
    await reviewStageCard.locator("summary").first().click();
  }
  await reviewStageCard.locator("summary", { hasText: "Technical details" }).click();
  const supersededSequence = checkpointDecisions[0].sequence;
  const historyHost = page.getByTestId(`history-typed-${supersededSequence}`);
  await expect(historyHost).toBeVisible();
  await historyHost.getByRole("button", { name: "Open in full" }).click();
  await expect(fullDialog).toBeVisible();
  await expect(fullDialog.getByText("Read-only")).toBeVisible();
  fullFrame = fullDialog.locator("iframe").contentFrame();
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-editable",
    "false",
  );
  await expect(fullFrame.getByTestId("clip-widget-root")).toHaveAttribute(
    "data-video-ready",
    "true",
    { timeout: 15000 },
  );
  await fullDialog.getByTestId("btn-close-widget-full").click();
});

test("keeps the numeric clip controls usable when the browser cannot decode playback", async ({ page }) => {
  await page.route("**/api/v1/artifact-grants/*", (route) =>
    route.fulfill({
      contentType: "video/webm",
      headers: { "Access-Control-Allow-Origin": "*" },
      body: "undecodable video",
    }),
  );
  await page.goto(`${serverUrl}/#/editor/workflows/video_clip_review.yaml`);
  await page.getByTestId("btn-run-workflow").click();
  const launch = page.getByTestId("run-inputs-modal");
  await launch.getByLabel("Upload file from device for video").setInputFiles(
    path.join(workspaceDir, "examples", "samples", "color_segments_offset.webm"),
  );
  await expect(launch.getByLabel(/Source Video/)).toHaveValue(/\.plynx\/uploads\//);
  const createRun = page.waitForResponse(
    (res) => res.url().endsWith("/api/v1/runs") && res.request().method() === "POST",
  );
  await launch.getByRole("button", { name: "Start Run" }).click();
  const { run_id: runId } = (await (await createRun).json()) as { run_id: string };
  const card = page.getByTestId("checkpoint-card-cp_0");
  await card.getByRole("button", { name: "Open in full" }).click();
  const dialog = page.getByTestId("widget-full-dialog");
  const frame = dialog.locator("iframe").contentFrame();
  await expect(frame.getByTestId("clip-video-placeholder")).toContainText("Enter clip times");
  await expect(frame.getByTestId("btn-play-selection")).toBeDisabled();
  const start = frame.getByTestId("input-start-ms");
  await expect(start).toBeEditable();
  await start.fill("1000");
  await start.press("Tab");
  await expect(frame.getByTestId("clip-widget-root")).toHaveAttribute("data-start-ms", "1000");
  await dialog.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(card.getByTestId("checkpoint-typed-cp_0-mini-iframe").contentFrame().getByTestId("clip-mini-range"))
    .toHaveText("00:00.300 – 00:02.700");

  await card.getByRole("button", { name: "Open in full" }).click();
  await expect(start).toHaveValue("300");
  await start.fill("1100");
  await start.press("Tab");
  await start.press("Escape");
  const discard = page.getByRole("alertdialog", { name: "Discard changes?" });
  await expect(discard).toBeVisible();
  await discard.getByRole("button", { name: "Keep editing" }).click();
  await expect(start).toHaveValue("1100");
  await page.mouse.click(4, 4);
  await expect(discard).toBeVisible();
  await discard.getByRole("button", { name: "Discard changes" }).click();
  await expect(dialog).toHaveCount(0);

  await card.getByRole("button", { name: "Open in full" }).click();
  await expect(start).toHaveValue("300");
  await start.fill("1000");
  await dialog.getByRole("button", { name: "Accept", exact: true }).click();
  await expect(card.getByTestId("checkpoint-typed-cp_0-mini-iframe").contentFrame().getByTestId("clip-mini-range"))
    .toHaveText("00:01.000 – 00:02.700");
  await card.getByTestId("btn-submit-typed-cp_0").click();
  const completed = await waitForRunStatus(page, runId, "SUCCESS");
  expect(completed.nodes.extract.status).toBe("SUCCESS");
});
