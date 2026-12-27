import { expect as baseExpect, test, type Page } from "@playwright/test";
import type { RunState } from "../src/api/types.gen";

const expect = baseExpect.configure({ timeout: 15000 });
const workflowPath = "examples/workflows/foo_or_woo.yaml";
const echo = "standard_io/demo:Echo";
const ask = "standard_io/interactive:AskChoice";

async function launch(page: Page, title: string, nodes: NonNullable<RunState["workflow_snapshot"]>["nodes"]) {
  const response = await page.request.post("/api/v1/runs", { data: {
    workflow_path: workflowPath, title, workflow: { nodes },
  } });
  expect(response.status(), await response.text()).toBe(201);
  return (await response.json()).run_id as string;
}

async function state(page: Page, id: string): Promise<RunState> {
  return (await page.request.get(`/api/v1/runs/${id}`)).json();
}

function item(page: Page, name: string) {
  return page.getByRole("menuitem", { name, exact: true });
}

async function clipboard(page: Page, value: string) {
  await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe(value);
}

test("graph and Stepper actions use the target operation and its recorded outputs", async ({ page, context }) => {
  test.setTimeout(60000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const id = await launch(page, "Operation menu fixture", {
    alpha: { op: echo, inputs: { text: "selected A" } },
    beta: { op: "standard_io/demo:WriteText", inputs: { text: "downloaded B", filename: "beta.txt" } },
  });
  await expect.poll(async () => (await state(page, id)).status).toBe("SUCCESS");
  const completed = await state(page, id);
  const writes: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && request.url().includes(`/runs/${id}/`)) writes.push(request.url());
  });
  await page.goto(`/#/runs/${id}?view=graph`);
  await page.getByRole("tab", { name: "Graph" }).click();
  await page.getByTestId("graph-node-alpha").click();
  const beta = page.getByTestId("graph-node-beta");
  const trigger = beta.getByRole("button", { name: "Actions for operation beta" });
  await beta.locator(".flow-title-text").click({ button: "right" });
  const menu = page.getByRole("menu", { name: "Operation beta" });
  await expect(menu).toBeVisible();
  await expect(item(page, "Delete")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Canvas actions" })).toHaveCount(0);
  await expect(menu).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Open reset preview")).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Copy node ID")).toBeFocused();
  await page.keyboard.press("Enter");
  await clipboard(page, "beta");
  await expect(trigger).toBeFocused();

  await trigger.press("Shift+F10");
  await item(page, "Copy operation name").click();
  await clipboard(page, "standard_io/demo:WriteText");
  await trigger.click();
  await item(page, "Copy reset preview command").click();
  await clipboard(page, `plynx reset ${id} beta --preview --json`);
  await expect(page.getByRole("region", { name: "Reset draft" })).toHaveCount(0);
  expect((await state(page, id)).status).toBe("SUCCESS");
  expect(writes).toEqual([]);

  await trigger.click();
  await item(page, "Preview file").click();
  const preview = page.getByTestId("artifact-preview-dialog");
  await expect(preview).toContainText("downloaded B");
  await page.keyboard.press("Escape");
  await trigger.click();
  const downloading = page.waitForEvent("download");
  await item(page, "Download file").click();
  expect((await downloading).suggestedFilename()).toBe("beta.txt");

  await trigger.click();
  await item(page, "Open reset preview").click();
  const draft = page.getByRole("region", { name: "Reset draft" });
  await expect(draft.getByRole("listitem")).toHaveText("beta");
  await expect(beta).toHaveClass(/selected/);
  await expect(page.getByTestId("graph-node-status-alpha")).toHaveText("SUCCESS");
  await expect(page.getByTestId("graph-node-status-beta")).toHaveText("PENDING");
  await expect(page.getByRole("region", { name: "Reset parameters" }).getByLabel("filename")).toHaveValue("beta.txt");
  await expect(page.getByTestId("node-output-preview-beta-file")).toHaveCount(0);
  await page.getByRole("tab", { name: "Stepper" }).click();
  await page.getByText("Technical details", { exact: true }).click();
  const stepperTrigger = page.getByRole("button", { name: "Actions for operation beta" });
  await stepperTrigger.click();
  await expect(item(page, "Preview file")).toHaveCount(0);
  await expect(item(page, "Download file")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(stepperTrigger).toBeFocused();
  await expect(draft.getByRole("listitem")).toHaveText("beta");
  await page.getByRole("button", { name: "Discard", exact: true }).click();
  const inspector = page.getByTestId("node-inspector");
  await inspector.getByRole("button", { name: "Outputs", exact: true }).click();
  await page.getByRole("button", { name: "Reset Operation" }).click();
  await expect(inspector.getByRole("button", { name: "Inputs", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(inspector.getByLabel("filename", { exact: true })).toHaveValue("beta.txt");
  const saving = page.waitForResponse(response => response.url().endsWith(`/runs/${id}/reset/apply`));
  await page.getByRole("button", { name: "Save", exact: true }).click();
  const applied = await saving;
  expect(applied.status(), await applied.text()).toBe(200);
  const pending = await state(page, id);
  expect(pending.status).toBe("PENDING");
  await expect(draft).toHaveCount(0);
  await stepperTrigger.click();
  await expect(item(page, "Preview file")).toHaveCount(0);
  await expect(item(page, "Download file")).toHaveCount(0);

  await page.route(`**/api/v1/runs/${id}`, route => route.fulfill({ json: {
    ...completed,
    event_seq: pending.event_seq,
    status: "RUNNING",
    recorded_ports: (completed.recorded_ports ?? []).map(port => port.node_id === "beta" && port.direction === "output"
      ? { ...port, status: "cleaned_up" } : port),
  } }));
  await page.reload();
  await page.getByRole("tab", { name: "Graph" }).click();
  await trigger.click();
  await expect(item(page, "Open reset preview")).toBeDisabled();
  await expect(item(page, "Preview file")).toHaveCount(0);
  await expect(item(page, "Download file")).toHaveCount(0);
});

test("both history views manage B while preserving the current location", async ({ page, context }) => {
  test.setTimeout(60000);
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  const b = await launch(page, "History B", { pick: { op: ask, inputs: { question: "Continue?", options_csv: "yes,no" } } });
  const a = await launch(page, "History A", { echo: { op: echo, inputs: { text: "A result" } } });
  await expect.poll(async () => (await state(page, a)).status).toBe("SUCCESS");
  await expect.poll(async () => (await state(page, b)).status).toBe("WAITING_FOR_USER");
  const inspected = `/#/editor/${workflowPath}?view=stepper&run_id=${a}`;
  await page.goto(inspected);
  const bCard = page.getByTestId(`run-history-item-${b}`);
  await bCard.click({ button: "right" });
  const bRow = bCard.locator("..");
  const bTrigger = bRow.getByRole("button", { name: "Actions for run History B" });
  const [card, trigger] = await Promise.all([bCard.boundingBox(), bTrigger.boundingBox()]);
  if (!card || !trigger) throw new Error("Expected a visible run card and actions button");
  expect(trigger.x + trigger.width).toBeLessThanOrEqual(card.x + card.width);
  expect(trigger.x).toBeGreaterThan(card.x + card.width / 2);
  expect(trigger.y).toBeGreaterThanOrEqual(card.y);
  expect(trigger.y + trigger.height / 2).toBeLessThan(card.y + card.height / 2);
  await expect(page.getByTestId(`run-history-item-${a}`).getByRole("button", { name: "Rename run" })).toHaveCount(0);
  await expect(page.getByTestId("run-mode-hud").getByRole("button", { name: "Rename run" })).toBeVisible();
  await expect(item(page, "Rename run")).toBeEnabled();
  await expect(page.getByRole("menu", { name: "Run History B" })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(bTrigger).toBeFocused();
  const resumeRequests: string[] = [];
  page.on("request", request => {
    if (request.url().endsWith(`/runs/${b}/resume`)) resumeRequests.push(request.url());
  });
  await bTrigger.press("Shift+F10");
  await item(page, "Copy resume command").click();
  await clipboard(page, `plynx resume ${b}`);
  expect((await state(page, b)).status).toBe("WAITING_FOR_USER");
  expect(resumeRequests).toEqual([]);
  await bTrigger.click();
  await item(page, "Copy run URL").click();
  await clipboard(page, new URL(`/#/runs/${b}`, page.url()).href);
  await bTrigger.click();
  await item(page, "Rename run").click();
  const rename = page.getByRole("dialog", { name: "Rename run History B" });
  await rename.getByRole("textbox", { name: "Run title" }).fill("Renamed B");
  await rename.getByRole("button", { name: "Save title" }).click();
  await expect(bCard).toContainText("Renamed B");
  await expect(page).toHaveURL(url => `${url.pathname}${url.hash}` === inspected);
  await expect(page.getByTestId("run-mode-hud")).toContainText("History A");

  await bRow.getByRole("button", { name: "Actions for run Renamed B" }).click();
  const duplicating = page.waitForResponse(response => response.url().endsWith(`/runs/${b}/duplicate`));
  await item(page, "Duplicate run").click();
  const duplicated = await duplicating;
  expect(duplicated.status(), await duplicated.text()).toBe(201);
  const { run_id: child } = await duplicated.json();
  await expect(page.getByTestId(`run-history-item-${child}`)).toBeVisible();
  expect((await state(page, child)).parent_run_id).toBe(b);
  await expect(page).toHaveURL(url => `${url.pathname}${url.hash}` === inspected);
  await expect(page).toHaveTitle("History A · PLynx");

  await page.goto("/#/runs");
  const link = page.getByTestId(`run-card-${b}`);
  const listTrigger = link.locator("..").getByRole("button", { name: "Actions for run Renamed B" });
  await expect(link.getByRole("button")).toHaveCount(0);
  await link.press("Shift+F10");
  await item(page, "Copy run ID").click();
  await clipboard(page, b);
  await expect(listTrigger).toBeFocused();
  await listTrigger.click();
  const cancelling = page.waitForResponse(response => response.url().endsWith(`/runs/${b}/cancel`));
  await item(page, "Cancel run").click();
  const cancelled = await cancelling;
  expect(cancelled.status(), await cancelled.text()).toBe(200);
  expect((await state(page, b)).cancel_requested).toBe(true);
  await listTrigger.click();
  await expect(item(page, "Cancel run")).toBeDisabled();
  await expect(item(page, "Duplicate run")).toBeDisabled();
  await page.keyboard.press("Escape");

  const live = await launch(page, "Live cancellation fixture", {
    pick: { op: ask, inputs: { question: "Continue?", options_csv: "yes,no" } },
  });
  await expect.poll(async () => (await state(page, live)).status).toBe("WAITING_FOR_USER");
  await page.getByRole("button", { name: "Refresh", exact: true }).click();
  const liveCard = page.getByTestId(`run-card-${live}`);
  await liveCard.click({ button: "right" });
  await item(page, "Cancel run").click();
  await expect(liveCard).toContainText("CANCELED");
  await expect(page).toHaveURL(/#\/runs$/);
  expect((await state(page, a)).title).toBe("History A");
});

test("a duplicate stays visible when only its parent matches the title search", async ({ page }) => {
  const id = await launch(page, "Filtered parent", { echo: { op: echo, inputs: { text: "done" } } });
  await expect.poll(async () => (await state(page, id)).status).toBe("SUCCESS");
  await page.goto("/#/runs");
  const search = page.getByPlaceholder("Filter by title, run ID or workflow...");
  await search.fill("Filtered parent");
  const status = page.getByRole("combobox");
  await status.selectOption("SUCCESS");
  await page.getByTestId(`run-card-${id}`).click({ button: "right" });
  const response = page.waitForResponse(r => r.url().endsWith(`/runs/${id}/duplicate`));
  await item(page, "Duplicate run").click();
  const { run_id: child } = await (await response).json();
  await expect(page.getByTestId(`run-card-${child}`)).toBeVisible();
  await expect(search).toHaveValue("");
  await expect(status).toHaveValue("SUCCESS");
  await expect(page).toHaveURL(/#\/runs$/);
});

test("history actions recheck the target and display mutation conflicts", async ({ page }) => {
  const id = await launch(page, "Changing eligibility", { echo: { op: echo, inputs: { text: "finished" } } });
  await expect.poll(async () => (await state(page, id)).status).toBe("SUCCESS");
  await page.goto("/#/runs");
  const trigger = page.getByTestId(`run-card-${id}`).locator("..")
    .getByRole("button", { name: "Actions for run Changing eligibility" });
  const route = `**/api/v1/runs/${id}`;
  const saved = await state(page, id);
  const active = { ...saved, nodes: { echo: { ...saved.nodes.echo, status: "BUILDING_ENVIRONMENT" } } };
  await page.route(route, request => request.fulfill({ json: active }));
  await trigger.click();
  await expect(page.getByRole("menu", { name: "Run Changing eligibility" })).toBeFocused();
  await page.keyboard.press("ArrowDown");
  await expect(item(page, "Copy run ID")).toBeFocused();
  await expect(item(page, "Rename run")).toBeDisabled();
  await expect(item(page, "Duplicate run")).toBeDisabled();
  await page.keyboard.press("Escape");

  await page.unroute(route);
  await trigger.click();
  await expect(item(page, "Duplicate run")).toBeEnabled();
  await page.route(route, request => request.fulfill({ json: active }));
  await item(page, "Duplicate run").click();
  await expect(page.getByRole("alert")).toContainText(`Run ${id} is no longer eligible for duplication`);

  await page.unroute(route);
  await trigger.click();
  await page.route(`**/api/v1/runs/${id}/duplicate`, request => request.fulfill({
    status: 409, json: { error: { code: "duplication_conflict", message: "Run is now owned by another process" } },
  }));
  await item(page, "Duplicate run").click();
  await expect(page.getByRole("alert")).toContainText("Run is now owned by another process");
  await expect(page).toHaveURL(/#\/runs$/);
});
