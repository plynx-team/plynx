import { randomUUID } from "node:crypto";
import { rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { expect, test as base, type Page } from "@playwright/test";

const echoOp = "standard_io/demo:Echo";
const fixture = {
  version: 1,
  name: "Graph menu fixture",
  stages: {
    collect: { title: "Collect" },
    deliver: { title: "Deliver", outputs: [{ ref: "$beta.text", label: "Delivery" }] },
  },
  nodes: {
    alpha: { op: echoOp, title: "Alpha", stage: "collect", inputs: { text: "alpha" } },
    beta: { op: echoOp, title: "Beta", stage: "deliver", inputs: { text: "$alpha.text" } },
    gamma: { op: echoOp, title: "Gamma", stage: "deliver", inputs: { text: "gamma" } },
  },
};

const test = base.extend<{ openDraft: (singleStage?: boolean) => Promise<void> }>({
  openDraft: async ({ page }, provide) => {
    const name = `__graph_menus_${randomUUID()}`;
    const directory = path.resolve("..", "examples", "workflows");
    const workflow = path.join(directory, `${name}.yaml`);
    const sidecar = path.join(directory, `.${name}.layout.json`);
    try {
      await provide(async (singleStage = false) => {
        const document = singleStage ? {
          ...fixture, stages: { collect: fixture.stages.collect }, nodes: { alpha: fixture.nodes.alpha },
        } : fixture;
        // JSON is valid YAML and keeps this fixture close to the saved document.
        await writeFile(workflow, JSON.stringify(document, null, 2), { flag: "wx" });
        await page.goto(`/#/editor/examples/workflows/${name}.yaml`);
        await expect(page.getByTestId("graph-node-alpha")).toBeVisible();
      });
    } finally {
      await Promise.all([rm(workflow, { force: true }), rm(sidecar, { force: true })]);
    }
  },
});

function operation(page: Page, id: string) {
  return page.getByRole("button", { name: `Actions for operation ${id}` });
}

function stage(page: Page, id: string) {
  return page.getByRole("button", { name: `Actions for stage ${id}` });
}

function item(page: Page, name: string) {
  return page.getByRole("menuitem", { name, exact: true });
}

async function undo(page: Page) {
  await page.getByTestId("btn-undo").click();
}

async function edgeMidpoint(page: Page) {
  const edge = page.locator('[data-id="alpha.text->beta.text"]').locator(".react-flow__edge-path");
  await expect(edge).toHaveCount(1);
  return edge.evaluate((element: SVGPathElement) => {
    const point = element.getPointAtLength(element.getTotalLength() / 2).matrixTransform(element.getScreenCTM()!);
    return { x: point.x, y: point.y };
  });
}

async function canvasPoint(page: Page) {
  return page.getByTestId("graph-view").evaluate((element) => {
    const { left, bottom, right } = element.getBoundingClientRect();
    for (let y = Math.floor(bottom - 18); y > bottom - 180; y -= 20) {
      for (let x = Math.floor(right - 22); x > left + 80; x -= 20) {
        if (document.elementFromPoint(x, y)?.classList.contains("react-flow__pane")) return { x, y };
      }
    }
    throw new Error("No free graph canvas point");
  });
}

test("operation actions target the clicked node and undo its edits", async ({ openDraft, page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openDraft();
  await page.getByText("Alpha", { exact: true }).click();
  const title = page.getByTestId("inspector-node-title");
  await expect(title).toHaveValue("Alpha");

  await page.getByTestId("graph-node-beta").getByText("Beta", { exact: true }).click({ button: "right" });
  await expect(page.getByRole("menu")).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(item(page, "Delete operation")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Rename operation")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("menu")).toHaveCount(0);
  await expect(operation(page, "beta")).toBeFocused();
  await expect(title).toHaveValue("Alpha");

  await operation(page, "beta").click();
  const outside = await canvasPoint(page);
  await page.mouse.click(outside.x, outside.y);
  await expect(page.getByRole("menu")).toHaveCount(0);
  await expect(title).toHaveValue("Alpha");

  await operation(page, "beta").press("Shift+F10");
  await expect(page.getByRole("menu")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Rename operation")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Duplicate operation")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("graph-node-beta_copy")).toBeVisible();
  await expect(page.getByTestId("graph-node-alpha_copy")).toHaveCount(0);
  await undo(page);
  await expect(page.getByTestId("graph-node-beta_copy")).toHaveCount(0);

  await operation(page, "beta").click();
  await item(page, "Rename operation").click();
  await expect(title).toBeFocused();
  await expect(title).toHaveValue("Beta");
  await title.fill("Renamed");
  await undo(page);
  await expect(title).toHaveValue("Beta");

  for (const [label, value] of [["Copy node ID", "beta"], ["Copy operation name", "Echo"]]) {
    await operation(page, "beta").click();
    await item(page, label).click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(value);
  }

  await page.getByText("Alpha", { exact: true }).click();
  await operation(page, "beta").click();
  await item(page, "Delete operation").click();
  await expect(page.getByTestId("graph-node-beta")).toHaveCount(0);
  await expect(title).toHaveValue("Alpha");
  await expect(page.getByRole("button", { name: "Canvas actions" })).toBeFocused();
  await undo(page);
  await expect(page.getByTestId("graph-node-beta")).toBeVisible();

  const betaTitle = page.getByTestId("graph-node-beta").getByText("Beta", { exact: true });
  // Selecting an operation can resize the canvas as Properties changes.
  await betaTitle.click();
  await expect(title).toHaveValue("Beta");
  await betaTitle.dblclick();
  await expect.poll(() => page.evaluate(() => window.getSelection()?.toString())).toMatch(/^beta$/i);
  const nativeTextMenu = await betaTitle.evaluate((element) => {
    const { x, y, width, height } = window.getSelection()!.getRangeAt(0).getBoundingClientRect();
    return element.dispatchEvent(new MouseEvent("contextmenu", {
      bubbles: true, cancelable: true, button: 2,
      clientX: x + width / 2, clientY: y + height / 2,
    }));
  });
  expect(nativeTextMenu).toBe(true);
  await expect(page.getByRole("menu")).toHaveCount(0);
  const canvas = await canvasPoint(page);
  await page.mouse.click(canvas.x, canvas.y, { button: "right" });
  await expect(page.getByRole("menu")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Search and add operation here")).toBeFocused();
  await page.keyboard.press("Escape");
  for (const input of [page.getByTestId("node-input-alpha-text"), title]) {
    expect(await input.evaluate((element) => element.dispatchEvent(new MouseEvent("contextmenu", {
      bubbles: true, cancelable: true, button: 2,
    })))).toBe(true);
  }
  await expect(page.getByRole("menu")).toHaveCount(0);
});

test("stage menus keep pin ownership, dependency order, and the last stage", async ({ openDraft, page }) => {
  await openDraft();
  await operation(page, "gamma").click();
  await item(page, "Move to Collect (collect)").click();
  await page.getByText("Gamma", { exact: true }).click();
  await expect(page.getByTestId("inspector-node-stage")).toHaveValue("collect");
  await undo(page);

  await operation(page, "gamma").click();
  await item(page, "Move to new stage…").click();
  await page.getByTestId("modal-input-stage-title").fill("Late work");
  await page.getByTestId("modal-btn-create-stage").click();
  await expect(page.getByTestId("stage-group-late_work")).toBeVisible();
  await expect(page.getByTestId("inspector-node-stage")).toHaveValue("late_work");
  await undo(page);
  await expect(page.getByTestId("stage-group-late_work")).toHaveCount(0);
  await expect(page.getByTestId("inspector-node-stage")).toHaveValue("deliver");

  await stage(page, "collect").click();
  await item(page, "Move later").click();
  await expect(page.getByRole("alert")).toContainText("Cannot reorder stages");
  await page.getByRole("button", { name: "Dismiss graph action error" }).click();

  await stage(page, "deliver").click();
  await item(page, "Rename stage").click();
  await expect(page.getByTestId("inspector-stage-title")).toBeFocused();
  await expect(page.getByTestId("inspector-stage-title")).toHaveValue("Deliver");
  await stage(page, "deliver").click();
  const approval = page.getByRole("menuitemcheckbox", { name: "Require approval" });
  await expect(approval).toHaveAttribute("aria-checked", "false");
  await approval.click();
  await stage(page, "deliver").click();
  await expect(approval).toHaveAttribute("aria-checked", "true");
  await page.keyboard.press("Escape");
  await undo(page);

  await stage(page, "deliver").click();
  await item(page, "Configure validator").click();
  await expect(page.getByTestId("btn-attach-stage-validator")).toBeFocused();

  await stage(page, "deliver").click();
  await item(page, "Delete stage").click();
  await expect(page.getByTestId("modal-delete-stage")).toContainText("Keep operations and move to Collect");
  await page.getByTestId("btn-confirm-delete-stage").click();
  await expect(page.getByTestId("stage-group-deliver")).toHaveCount(0);
  await expect(page.getByTestId("graph-node-beta").getByText("Delivery")).toBeVisible();
  await expect(page.locator('[data-id="alpha.text->beta.text"]')).toHaveCount(1);
  await stage(page, "collect").click();
  await expect(item(page, "Delete stage")).toBeDisabled();
  await expect(item(page, "Move earlier")).toBeDisabled();
  await expect(item(page, "Move later")).toBeDisabled();
  await page.keyboard.press("Escape");
  await undo(page);
  await expect(page.getByTestId("stage-group-deliver")).toBeVisible();
});

test("edge and output menus copy references and undo wiring as one edit", async ({ openDraft, page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await openDraft();
  const initialEdge = page.locator('[data-id="alpha.text->beta.text"]');
  const point = await edgeMidpoint(page);
  await page.mouse.click(point.x, point.y, { button: "right" });
  await item(page, "Copy source reference").click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("$alpha.text");

  await page.mouse.click(point.x, point.y);
  await page.getByRole("button", { name: "Selected connection actions" }).click();
  await item(page, "Focus destination").click();
  await expect(page.getByTestId("inspector-node-title")).toHaveValue("Beta");
  await initialEdge.focus();
  await page.keyboard.press("Shift+F10");
  await item(page, "Disconnect").click();
  await expect(initialEdge).toHaveCount(0);
  await undo(page);
  await expect(initialEdge).toHaveCount(1);

  const output = page.getByRole("button", { name: "Actions for output beta.text" });
  await output.click();
  await item(page, "Unpin stage output").click();
  await expect(page.getByTestId("graph-node-beta").getByText("Delivery", { exact: true })).toHaveCount(0);
  await output.click();
  await item(page, "Pin stage output").click();

  await output.click();
  await item(page, "Copy port name").click();
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe("text");

  await output.click();
  await item(page, "Connect to compatible new operation").click();
  const picker = page.getByTestId("quick-connect-popover");
  await picker.getByRole("textbox").fill("Echo");
  await picker.getByTestId(`quick-connect-item-${echoOp}-text`).click();
  await expect(page.getByTestId("graph-node-echo")).toBeVisible();
  await expect(page.locator('[data-id="beta.text->echo.text"]')).toHaveCount(1);
  await expect(initialEdge).toHaveCount(1);
  await undo(page);
  await expect(page.getByTestId("graph-node-echo")).toHaveCount(0);
  await expect(initialEdge).toHaveCount(1);
});

test("canvas actions use the panned and zoomed pointer position in both themes", async ({ openDraft, page }) => {
  await openDraft(true);
  const viewport = page.locator(".react-flow__viewport");
  const initial = await viewport.evaluate((element) => getComputedStyle(element).transform);
  const start = await canvasPoint(page);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  await page.mouse.move(start.x - 60, start.y - 60, { steps: 6 });
  await page.mouse.up();
  const panned = await viewport.evaluate((element) => getComputedStyle(element).transform);
  expect(panned).not.toBe(initial);
  await page.locator(".react-flow__controls-zoomout").click();
  await expect.poll(() => viewport.evaluate((element) => getComputedStyle(element).transform)).not.toBe(panned);

  const menu = page.getByRole("menu");
  for (const scheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme: scheme });
    const point = await canvasPoint(page);
    await page.mouse.click(point.x, point.y, { button: "right" });
    await expect(menu).toBeVisible();
    const bounds = (await menu.boundingBox())!;
    const size = page.viewportSize()!;
    expect(bounds.x + bounds.width).toBeLessThan(size.width - 1);
    expect(bounds.y + bounds.height).toBeLessThan(size.height - 1);
    const panel = await page.locator("html").evaluate((element) => getComputedStyle(element).getPropertyValue("--bg-panel").trim());
    await expect(menu).toHaveCSS("background-color", panel.length === 7
      ? `rgb(${parseInt(panel.slice(1, 3), 16)}, ${parseInt(panel.slice(3, 5), 16)}, ${parseInt(panel.slice(5, 7), 16)})`
      : panel);
    await page.keyboard.press("Escape");
    await expect(page.getByRole("button", { name: "Canvas actions" })).toBeFocused();
  }

  let point = await canvasPoint(page);
  await page.mouse.click(point.x, point.y, { button: "right" });
  await item(page, "Search and add operation here").click();
  const picker = page.getByTestId("quick-connect-popover");
  await picker.getByRole("textbox").fill("Echo");
  await picker.getByTestId(`operation-picker-item-${echoOp}`).click();
  const node = (await page.getByTestId("graph-node-echo").boundingBox())!;
  expect(Math.abs(node.x - point.x)).toBeLessThan(3);
  expect(Math.abs(node.y - point.y)).toBeLessThan(3);
  await undo(page);

  point = await canvasPoint(page);
  await page.mouse.click(point.x, point.y, { button: "right" });
  await item(page, "Add stage here").click();
  await page.getByTestId("modal-input-stage-title").fill("Follow Up");
  await page.getByTestId("modal-btn-create-stage").click();
  const frame = page.getByTestId("stage-group-follow_up");
  const stageBox = (await frame.boundingBox())!;
  expect(Math.abs(stageBox.x - point.x)).toBeLessThan(3);
  expect(Math.abs(stageBox.y - point.y)).toBeLessThan(3);

  const saved = page.waitForResponse((response) => response.request().method() === "PUT");
  await page.getByTestId("btn-save-workflow").click();
  const result = await saved;
  expect(result.ok(), await result.text()).toBeTruthy();
  const { layout } = await result.json();
  expect(layout.stage_positions.follow_up).toEqual({ x: expect.any(Number), y: expect.any(Number) });
  await page.reload();
  await expect(frame).toBeVisible();

  await page.getByRole("button", { name: "Canvas actions" }).click();
  await item(page, "Auto layout").click();
  await undo(page);
  await page.getByRole("button", { name: "Canvas actions" }).click();
  await item(page, "Fit view").click();
  await expect(page.getByTestId("graph-node-alpha")).toBeInViewport();
});

test("copies both authored video references without launching the workflow", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/#/editor/examples/workflows/video_clip_review.yaml");
  for (const reference of ["review.clip", "extract.images"]) {
    await page.getByRole("button", { name: `Actions for output ${reference}` }).click();
    await item(page, "Copy reference").click();
    await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(`$${reference}`);
  }
  await page.getByRole("button", { name: "Actions for output review.clip" }).click();
  await item(page, "Connect to compatible new operation").click();
  const picker = page.getByTestId("quick-connect-popover");
  await expect(picker.getByTestId("quick-connect-item-media_studio/video:extract_source_frames-clip")).toBeVisible();
  await expect(picker.getByTestId("quick-connect-item-standard_io/color:RgbToHex-color")).toHaveCount(0);
});
