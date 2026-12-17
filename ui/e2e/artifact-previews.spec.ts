import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

let runId: string;
const fixture = "tests/fixtures/artifact_previews/seed.py";
function fixtureCommand(...args: string[]) {
  return execFileSync(process.env.UV_BIN || "uv", ["run", "python", fixture, ...args], {
    cwd: "..",
    encoding: "utf8",
  }).trim();
}

test.beforeAll(() => { runId = fixtureCommand(); });
test.afterAll(() => { if (runId) fixtureCommand(runId); });

const bundleUrl = () => `/api/v1/runs/${runId}/nodes/bundle/outputs/bundle`;

async function openDirectory(page: Page, view: "Graph" | "Stepper") {
  await page.goto(`/#/runs/${runId}`);
  await page.getByRole("tab", { name: view, exact: true }).click();
  const trigger = view === "Graph"
    ? page.getByTestId("inspector-preview-output-bundle")
    : page.getByRole("button", { name: "Preview Artifacts" });
  if (view === "Graph") {
    await page.getByTestId("graph-node-bundle").click();
  }
  await trigger.click();
  return { dialog: page.getByRole("dialog"), trigger };
}

for (const view of ["Graph", "Stepper"] as const) {
  test(`${view} browses filtered nested entries and restores the listing`, async ({ page }) => {
    const { dialog, trigger } = await openDirectory(page, view);
    const filter = dialog.getByRole("searchbox", { name: "Filter directory paths" });
    await expect(dialog.getByRole("button", { name: "Download .zip" })).toBeDisabled();

    await filter.fill("METRICS.CSV");
    await expect(dialog.getByRole("button", { name: "test/metrics.csv" })).toBeVisible();
    await expect(dialog.getByRole("button", { name: "train/metrics.csv" })).toBeVisible();
    await filter.fill("no such file");
    await expect(dialog.getByText(/No files match/)).toBeVisible();
    await filter.clear();

    const downloadEvent = page.waitForEvent("download");
    await dialog.getByRole("link", { name: "Download video.webm" }).click();
    const download = await downloadEvent;
    expect(download.suggestedFilename()).toBe("video.webm");
    expect((await readFile((await download.path())!)).subarray(0, 4).toString("hex")).toBe("1a45dfa3");

    await dialog.getByRole("button", { name: "train", exact: true }).click();
    await filter.fill(".csv");
    const entry = dialog.getByRole("button", { name: "nested/score é #%25.csv" });
    await entry.click();
    await expect(dialog.getByText("train/nested/score é #%25.csv", { exact: true })).toBeVisible();
    await expect(dialog.getByRole("cell", { name: "0.96" })).toBeVisible();
    await expect(dialog.getByText("2 of 4")).toBeVisible();
    const individual = page.waitForEvent("download");
    await dialog.getByRole("link", { name: "Download", exact: true }).click();
    expect((await individual).suggestedFilename()).toBe("score é #%25.csv");
    await dialog.getByRole("button", { name: "Previous", exact: true }).click();
    await expect(dialog.getByRole("button", { name: "Previous" })).toBeDisabled();
    await page.keyboard.press("ArrowRight");
    await expect(dialog.getByRole("cell", { name: "0.96" })).toBeVisible();

    let release!: () => void;
    const delayed = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/entries/train/slow.csv", async route => {
      await delayed;
      await route.fulfill({ contentType: "text/csv", body: "name\nobsolete" }).catch(() => {});
    });
    const slow = page.waitForRequest("**/entries/train/slow.csv");
    await dialog.getByRole("button", { name: "Next" }).click();
    await slow;
    await expect(dialog.getByRole("status")).toHaveText("Loading preview...");
    await dialog.getByRole("button", { name: "Next" }).click();
    await expect(dialog.getByRole("alert")).toHaveText("Failed to load artifact (404).");
    await expect(dialog.getByRole("button", { name: "Next" })).toBeDisabled();
    release();
    await expect(dialog.getByText("obsolete")).toHaveCount(0);
    await dialog.getByRole("button", { name: "Back to folder" }).click();
    await expect(filter).toHaveValue(".csv");
    await expect(entry).toBeFocused();
    await expect(dialog.getByRole("navigation", { name: "Directory path" })).toHaveText("Root/train");

    await dialog.getByRole("button", { name: "Close dialog" }).click();
    await expect(trigger).toBeFocused();
  });
}

test("pages and navigates a large manifest without losing scroll or row count", async ({ page }) => {
  const response = await page.request.get(bundleUrl());
  expect((await response.body()).length).toBeGreaterThan(2 * 1024 * 1024);
  const { dialog } = await openDirectory(page, "Stepper");
  await dialog.getByRole("button", { name: "train", exact: true }).click();
  const filter = dialog.getByRole("searchbox");
  await filter.fill(".png");
  await filter.press("ArrowRight");
  await expect(dialog.getByRole("button", { name: "images/image-201.png" })).toHaveCount(0);
  await dialog.getByRole("button", { name: "images/image-200.png" }).click();
  await expect(dialog.getByText("200 of 202")).toBeVisible();
  await dialog.getByRole("button", { name: "Next" }).click();
  await expect(dialog.getByRole("img", { name: "train/images/image-201.png" })).toHaveJSProperty("naturalWidth", 1);
  await dialog.getByRole("button", { name: "Back to folder" }).click();
  await dialog.getByRole("button", { name: "Show more" }).click();
  const image = dialog.getByRole("button", { name: "images/image-201.png" });
  await image.scrollIntoViewIfNeeded();
  const listing = dialog.locator(".preview-content-box").filter({ has: page.getByRole("searchbox") });
  const scrollTop = await listing.evaluate(element => element.scrollTop);
  expect(scrollTop).toBeGreaterThan(0);
  await image.click();
  await expect(dialog.getByText("201 of 202")).toBeVisible();
  await dialog.getByRole("button", { name: "Back to folder" }).click();
  await expect(image).toBeFocused();
  await expect(filter).toHaveValue(".png");
  expect(await listing.evaluate(element => element.scrollTop)).toBe(scrollTop);

  await dialog.getByRole("button", { name: "Root" }).click();
  await filter.clear();
  await dialog.getByRole("button", { name: "test", exact: true }).click();
  await dialog.getByRole("button", { name: "shape.json" }).click();
  await expect(dialog.getByText(/"kind": "scalar"/)).toBeVisible();
  await dialog.getByRole("button", { name: "Previous" }).click();
  await dialog.getByRole("button", { name: "Previous" }).click();
  await expect(dialog.getByText(/"kind": "directory"/)).toBeVisible();
});

const fileUrl = (node: string) => `/api/v1/runs/${runId}/nodes/${node}/outputs/file`;
const reportFrame = (page: Page) => page.frameLocator('iframe[title="Interactive HTML preview"]').frameLocator('iframe[title="Report"]');
const streamedReportFrame = (page: Page) => page.frameLocator('iframe[title="Interactive HTML report"]');
const pianoPath = "reports/nested/piano é #%25.htm";
const fixtureFile = (name: string) => readFile(`../tests/fixtures/artifact_previews/${name}`);

async function decodeEmbeddedModel() {
  const data = URL.createObjectURL(new Blob(["embedded model data"]));
  const script = URL.createObjectURL(new Blob([
    `onmessage = async ({ data }) => {
      try {
        await WebAssembly.compile(new Uint8Array([0, 97, 115, 109, 1, 0, 0, 0]));
        postMessage(await (await fetch(data)).text());
      } catch (error) {
        postMessage(String(error));
      }
    } `,
  ], { type: "application/javascript" }));
  const worker = new Worker(script);
  try {
    return await new Promise<string>((resolve, reject) => {
      worker.onmessage = event => resolve(event.data);
      worker.onerror = reject;
      worker.postMessage(data);
    });
  } finally {
    worker.terminate();
    URL.revokeObjectURL(script);
    URL.revokeObjectURL(data);
  }
}

async function blockExternalNetwork(page: Page, baseURL: string) {
  const attempted: string[] = [];
  const origin = new URL(baseURL).origin;
  await page.context().route("**/*", route => {
    const url = new URL(route.request().url());
    if (url.origin === origin && !url.searchParams.has("report-probe")) return route.continue();
    attempted.push(url.href);
    return route.abort();
  });
  return attempted;
}

test("renders a standalone point cloud offline through maximize, source, and download", async ({ page, baseURL }) => {
  const attempted = await blockExternalNetwork(page, baseURL!);
  const manifests: string[] = [];
  page.on("request", request => {
    if (new URL(request.url()).pathname === bundleUrl()) manifests.push(request.url());
  });
  await page.goto(`/#/runs/${runId}`);
  await page.getByRole("tab", { name: "Stepper", exact: true }).click();
  await page.getByRole("button", { name: "Preview Point cloud" }).click();
  const dialog = page.getByRole("dialog");
  const frame = reportFrame(page);
  const canvas = frame.locator("canvas");
  const camera = frame.locator("output");
  expect(await frame.locator("body").evaluate(decodeEmbeddedModel)).toBe("embedded model data");
  await expect(frame.locator("body")).toHaveCSS("background-color", "rgb(11, 25, 48)");
  await expect(camera).toHaveText("Rotation 0°, zoom 100%");
  async function moveCamera() {
    const box = (await canvas.boundingBox())!;
    await page.mouse.move(box.x + 50, box.y + 50);
    await page.mouse.down();
    await page.mouse.move(box.x + 85, box.y + 50, { steps: 4 });
    await page.mouse.up();
    await page.mouse.wheel(0, -100);
  }
  const initialSize = (await canvas.boundingBox())!;
  await moveCamera();
  await expect(camera).toHaveText("Rotation 35°, zoom 110%");
  const handle = (await dialog.getByTestId("modal-resize-handle-se").boundingBox())!;
  await page.mouse.move(handle.x + handle.width / 2, handle.y + handle.height / 2);
  await page.mouse.down();
  await page.mouse.move(handle.x + 45, handle.y + 40);
  await page.mouse.up();
  await expect.poll(async () => (await canvas.boundingBox())!.height).toBeGreaterThan(initialSize.height);
  const resizedSize = (await canvas.boundingBox())!;
  await dialog.getByRole("button", { name: "Maximize dialog" }).click();
  await expect.poll(async () => (await canvas.boundingBox())!.height).toBeGreaterThan(resizedSize.height);
  await moveCamera();
  await expect(camera).toHaveText("Rotation 70°, zoom 120%");
  await dialog.getByRole("button", { name: "View source" }).click();
  await expect(dialog.locator("pre")).toContainText("<script>");
  await expect(dialog.locator('iframe[title="Interactive HTML preview"]')).toHaveCount(0);
  await dialog.getByRole("button", { name: "View report" }).click();
  await expect(camera).toHaveText("Rotation 0°, zoom 100%");

  const download = page.waitForEvent("download");
  await dialog.getByRole("link", { name: "Download", exact: true }).click();
  expect(await readFile((await (await download).path())!)).toEqual(await fixtureFile("point-cloud.html"));
  expect(manifests).toEqual([]);
  expect(attempted).toEqual([]);
});

test("keeps nested piano controls in the report and a reloadable tab independent of Graph", async ({ page, baseURL }) => {
  const attempted = await blockExternalNetwork(page, baseURL!);
  const { dialog } = await openDirectory(page, "Graph");
  await dialog.getByRole("searchbox").fill("piano");
  await dialog.getByRole("button", { name: pianoPath }).click();
  const frame = reportFrame(page);
  await expect(frame.getByRole("img", { name: "Embedded sprite" })).toHaveJSProperty("naturalWidth", 1);
  const play = frame.getByRole("button", { name: "Play" });
  await play.focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Space");
  await expect(frame.locator("output")).toHaveText("Playing E4");
  await expect(dialog.getByText("1 of 2")).toBeVisible();
  const viewerLink = dialog.getByRole("link", { name: "Open in new tab" });
  await expect(viewerLink).toHaveAttribute("rel", "noopener");
  const [viewer] = await Promise.all([page.context().waitForEvent("page"), viewerLink.click()]);
  await expect(viewer).toHaveURL(url =>
    url.pathname === `${bundleUrl()}/raw` && url.searchParams.get("entry") === pianoPath,
  );
  await expect(viewer.locator("output")).toHaveText("Paused C4");
  await expect(dialog).toBeVisible();
  await expect(frame.locator("output")).toHaveText("Playing E4");
  await viewer.goto(`${bundleUrl()}/view?entry=${encodeURIComponent(pianoPath)}`);
  await viewer.reload();
  const report = streamedReportFrame(viewer);
  await expect(report.locator("output")).toHaveText("Paused C4");

  await dialog.getByRole("button", { name: "Close dialog" }).click();
  await expect(page.getByTestId("node-inspector")).toBeVisible();
  await page.getByRole("tab", { name: "Stepper", exact: true }).click();
  await page.getByRole("button", { name: "Close operation inspector" }).click();
  await expect(page.getByTestId("node-inspector")).toHaveCount(0);
  await page.goto("/");
  expect(await viewer.evaluate(() => window.opener === null)).toBe(true);
  await report.getByRole("button", { name: "Play" }).click();
  await viewer.keyboard.press("ArrowRight");
  await expect(report.locator("output")).toHaveText("Playing E4");

  const isolated = await report.locator("body").evaluate(async (_, origin) => {
    let parentReadable = true;
    try { void parent.document.body; } catch { parentReadable = false; }
    const apiReadable = await fetch(`${origin}/health?report-probe`, { mode: "no-cors" })
      .then(() => true, () => false);
    const externalReadable = await fetch("https://example.invalid/report-probe", { mode: "no-cors" })
      .then(() => true, () => false);
    return { parentReadable, apiReadable, externalReadable, origin: self.origin, opener: window.opener };
  }, new URL(baseURL!).origin);
  expect(isolated).toEqual({
    parentReadable: false, apiReadable: false, externalReadable: false, origin: "null", opener: null,
  });
  expect(attempted).toEqual([]);

  const download = viewer.waitForEvent("download");
  await viewer.getByRole("link", { name: "Download", exact: true }).click();
  expect(await readFile((await (await download).path())!)).toEqual(await fixtureFile("piano-roll.html"));
  const direct = await page.goto(viewer.url());
  expect(direct?.status()).toBe(200);
  await expect(streamedReportFrame(page).locator("output")).toHaveText("Paused C4");

  await report.locator("body").evaluate((body, dest) => {
    const form = document.createElement("form");
    form.action = dest;
    body.append(form);
    form.submit();
    window.open(dest, "_blank");
    try { window.top!.location.href = dest; } catch { /* Sandbox denies navigation. */ }
    window.location.href = dest;
  }, `${new URL(baseURL!).origin}/health?report-probe`);
  await expect.poll(() => viewer.frames().some(frame => frame.url().startsWith("chrome-error:"))).toBe(true);
  expect(attempted).toEqual([]);
  expect(page.context().pages()).toHaveLength(2);
  await expect(viewer).toHaveURL(/\/view\?entry=/);
});

test("raw HTML and SVG use inert responses for standalone files and directory entries", async ({ page }) => {
  for (const url of [
    fileUrl("cloud"),
    `${fileUrl("cloud")}/view/report`,
    `${bundleUrl()}/entries/reports/nested/${encodeURIComponent("piano é #%25.htm")}`,
  ]) {
    const response = await page.goto(url);
    expect(response?.headers()["content-type"]).toContain("text/plain");
    expect(response?.headers()["x-content-type-options"]).toBe("nosniff");
    await expect(page.locator("pre")).toContainText("<script>");
    await expect(page.locator("canvas, button, script")).toHaveCount(0);
  }
  for (const url of [fileUrl("svg"), `${bundleUrl()}/entries/reports/diagram.svg`]) {
    const response = await page.goto(url);
    expect(response?.headers()["content-type"]).toContain("image/svg+xml");
    expect(response?.headers()["content-security-policy"]).toContain("sandbox");
    await expect(page.locator("svg rect")).toBeVisible();
    await expect(page.locator("svg")).not.toHaveAttribute("data-script-ran", "yes");
  }
});

test("the raw endpoint opens original HTML directly as the browser document", async ({ page }) => {
  const requests: string[] = [];
  page.on("request", request => {
    if (["document", "script", "fetch", "xhr"].includes(request.resourceType())) {
      requests.push(new URL(request.url()).pathname);
    }
  });
  for (const [url, fixture, status] of [
    [`${fileUrl("cloud")}/raw`, "point-cloud.html", "Rotation 0°, zoom 100%"],
    [`${bundleUrl()}/raw?entry=${encodeURIComponent(pianoPath)}`, "piano-roll.html", "Paused C4"],
  ]) {
    requests.length = 0;
    const original = await fixtureFile(fixture);
    const head = await page.request.head(url);
    expect(head.status()).toBe(200);
    expect(head.headers()["content-length"]).toBe(String(original.length));

    const response = await page.goto(url);
    expect(response?.headers()["content-type"]).toContain("text/html");
    expect(response?.headers()["content-disposition"]).toMatch(/^inline;/);
    expect(response?.headers()["content-security-policy"]).toContain("sandbox allow-scripts");
    expect(await response?.body()).toEqual(original);
    await expect(page.locator("output")).toHaveText(status);
    expect(await page.evaluate(() => self.origin)).toBe("null");
    expect(requests).toEqual([url.split("?")[0]]);
  }
  expect(await page.evaluate(decodeEmbeddedModel)).toBe("embedded model data");
  const range = await page.request.get(`${fileUrl("pdf")}/raw`, { headers: { Range: "bytes=0-7" } });
  expect(range.status()).toBe(206);
  expect(await range.text()).toBe("%PDF-1.7");
});

test("opens oversized HTML directly from Stepper and Graph outputs", async ({ page }) => {
  const limit = 2_097_152;
  const original = Buffer.alloc(limit + 1, 0x20);
  (await fixtureFile("point-cloud.html")).copy(original);
  const requests: string[] = [];
  page.context().on("request", request => requests.push(`${request.method()} ${new URL(request.url()).pathname}`));
  const url = fileUrl("oversized");
  expect((await page.request.head(url)).headers()["content-length"]).toBe(String(limit + 1));
  await page.goto(`/#/runs/${runId}`);
  for (const view of ["Stepper", "Graph"] as const) {
    await page.getByRole("tab", { name: view, exact: true }).click();
    if (view === "Graph") await page.getByTestId("graph-node-oversized").click();
    const result = view === "Graph" ? page.getByTestId("inspector-output-file") :
      page.getByTestId("stage-output-box-oversized.file");
    await expect(result.getByRole("link", { name: /Download/ })).toBeVisible();
    const link = result.getByRole("link", { name: /Open .* in new tab/ });
    await expect(link).toHaveAttribute("href", `${url}/raw`);
    await expect(page.getByText("File exceeds 2 MiB HTML preview limit.")).toBeVisible();
    expect(requests).not.toContain(`GET ${url}`);
    const streamed = page.context().waitForEvent("response", response => new URL(response.url()).pathname === `${url}/raw`);
    const [viewer] = await Promise.all([page.context().waitForEvent("page"), link.click()]);
    await expect(viewer.locator("output")).toHaveText("Rotation 0°, zoom 100%");
    const response = await streamed;
    expect(response.request().resourceType()).toBe("document");
    expect(response.headers()["content-length"]).toBe(String(limit + 1));
    expect(await response.body()).toEqual(original);
    expect(requests).not.toContain(`GET ${url}`);
    expect(requests).not.toContain(`HEAD ${url}`);
    await expect(viewer.locator("iframe")).toHaveCount(0);
    await viewer.close();
  }
});

test("opens large directory reports and plays directory video in the viewer", async ({ page }) => {
  const { dialog } = await openDirectory(page, "Stepper");
  await dialog.getByRole("searchbox").fill("large é");
  const path = "reports/nested/large é #%25.htm";
  const reportLink = dialog.getByRole("link", { name: `Open ${path} in new tab` });
  const [report] = await Promise.all([page.context().waitForEvent("page"), reportLink.click()]);
  await expect(report).toHaveURL(url =>
    url.pathname === `${bundleUrl()}/raw` && url.searchParams.get("entry") === path,
  );
  await expect(report.locator("output")).toHaveText("Rotation 0°, zoom 100%");
  await report.close();

  await dialog.getByRole("searchbox").fill("video");
  const videoLink = dialog.getByRole("link", { name: "Open video.webm in new tab" });
  const [viewer] = await Promise.all([page.context().waitForEvent("page"), videoLink.click()]);
  const video = viewer.locator("video");
  await expect(video).toHaveJSProperty("videoWidth", 16);
  await expect(video).toHaveJSProperty("controls", true);
  await video.evaluate(element => element.play());
  await expect.poll(() => video.evaluate(element => element.currentTime)).toBeGreaterThan(0);
  await expect(dialog.getByRole("link", { name: "Download video.webm" })).toBeVisible();
});

test("the viewer serves PDF and images directly and opens CSV in the app", async ({ page }) => {
  await page.goto(`${fileUrl("boundary")}/view`);
  await expect(streamedReportFrame(page).locator("output")).toHaveText("Rotation 0°, zoom 100%");
  const pdf = await page.request.get(`${fileUrl("pdf")}/view`, { headers: { Range: "bytes=0-7" } });
  expect(pdf.status()).toBe(206);
  expect(pdf.headers()["content-type"]).toBe("application/pdf");
  expect(await pdf.text()).toBe("%PDF-1.7");
  const url = `${bundleUrl()}/view?entry=`;
  await page.goto(url + encodeURIComponent("test/metrics.csv"));
  await expect(page.getByRole("cell", { name: "0.92" })).toBeVisible();
  const image = await page.goto(url + encodeURIComponent("train/images/image-201.png"));
  expect(image?.headers()["content-type"]).toBe("image/png");
  await expect(page.locator("img")).toHaveJSProperty("naturalWidth", 1);
});

test("reloads a direct HTML viewer in Vite development mode", async ({ page, baseURL }) => {
  const originalOrigin = process.env.PLYNX_DEV_API_ORIGIN;
  process.env.PLYNX_DEV_API_ORIGIN = baseURL;
  const { createServer } = await import("vite");
  const vite = await createServer({ server: { port: 0, host: "127.0.0.1" } });
  try {
    await vite.listen();
    const address = vite.httpServer!.address();
    if (!address || typeof address === "string") throw new Error("Vite did not bind a TCP port");
    const devOrigin = `http://127.0.0.1:${address.port}`;
    const response = await page.goto(`${devOrigin}${fileUrl("roll")}/view`);
    expect(response?.status()).toBe(200);
    expect(response?.headers()["content-security-policy"]).toContain(`frame-src ${devOrigin}${fileUrl("roll")}/view/report`);
    await expect(streamedReportFrame(page).locator("output")).toHaveText("Paused C4");
    await page.reload();
    await streamedReportFrame(page).getByRole("button", { name: "Play" }).click();
    await expect(streamedReportFrame(page).locator("output")).toHaveText("Playing C4");
    await page.goto(`${devOrigin}${bundleUrl()}/view?entry=${encodeURIComponent("test/metrics.csv")}`);
    await expect(page.getByRole("cell", { name: "0.92" })).toBeVisible();
  } finally {
    await vite.close();
    if (originalOrigin === undefined) delete process.env.PLYNX_DEV_API_ORIGIN;
    else process.env.PLYNX_DEV_API_ORIGIN = originalOrigin;
  }
});
