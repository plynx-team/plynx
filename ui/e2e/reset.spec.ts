import { spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { once } from "node:events";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect as baseExpect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import type { RunState } from "../src/api/types.gen";

const expect = baseExpect.configure({ timeout: 25000 });

async function saveAcknowledged(page: Page, runId: string) {
  const dialog = page.getByRole("dialog", { name: "Acknowledge external writes" });
  const save = dialog.getByRole("button", { name: "Save", exact: true });
  await expect(save).toBeDisabled();
  await dialog.getByRole("checkbox", { name: "Acknowledge external writes" }).check();
  const applied = page.waitForResponse(response => response.url().endsWith(`/runs/${runId}/reset/apply`));
  await save.click();
  const response = await applied;
  expect(response.status(), await response.text()).toBe(200);
}

async function preview(page: Page, downstream: string) {
  await page.getByRole("tab", { name: "Graph" }).click();
  await page.getByRole("button", { name: "Actions for operation pick" }).click();
  await page.getByRole("menuitem", { name: "Open reset preview" }).click();
  const affected = page.getByRole("region", { name: "Reset draft" }).getByRole("list", { name: "Operations to reset" });
  await expect(affected.getByRole("listitem")).toHaveText(["pick", downstream]);
}

test("reset confirms writes, refreshes two inspectors and invalidates a delayed answer", async ({ page, context }) => {
  test.setTimeout(120000);
  const writes: string[] = [];
  const sink = createServer((req, res) => {
    writes.push(req.url!);
    req.resume();
    res.end("{}");
  });
  await new Promise<void>(resolve => sink.listen(0, "127.0.0.1", resolve));
  try {
    const address = sink.address();
    if (!address || typeof address === "string") throw new Error("Expected a TCP listener");
    const url = `http://127.0.0.1:${address.port}`;
    const create = await page.request.post("/api/v1/runs", { data: {
      workflow_path: "workflows/reset-test.yaml",
      workflow: { nodes: {
        pick: { op: "standard_io/interactive:AskChoice", inputs: { options_csv: `${url}/old,${url}/new` } },
        deliver: { op: "standard_io/http:HttpPostJson", inputs: { url: "$pick.choice", payload: {} } },
      } },
    } });
    expect(await create.text()).toContain("run_id");
    const { run_id: id } = await create.json();
    const snapshot = async (): Promise<RunState> => (await page.request.get(`/api/v1/runs/${id}`)).json();
    await page.goto(`/#/runs/${id}`);
    const second = await context.newPage();
    await second.goto(`/#/runs/${id}`);
    await expect(page.getByTestId("run-status-badge")).toHaveText("WAITING_FOR_USER");
    const oldForm = second.getByTestId("checkpoint-card-cp_0");
    await oldForm.getByRole("radio", { name: `${url}/old` }).check();
    const before = await snapshot();

    await preview(page, "deliver");
    await page.getByRole("button", { name: "Discard", exact: true }).click();
    expect(await snapshot()).toEqual(before);
    await preview(page, "deliver");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(page.getByText("Resuming can repeat these external writes.")).toBeVisible();
    await expect(page.getByText("deliver (standard_io/http:HttpPostJson)")).toBeVisible();
    await page.getByRole("dialog").getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(page.getByRole("region", { name: "Reset draft" })).toBeVisible();
    await page.getByRole("button", { name: "Discard", exact: true }).click();
    expect(await snapshot()).toEqual(before);

    // Hold the old form submission in transit across reset and the next occurrence.
    const held = second.waitForEvent("request", request => request.url().endsWith("/cp_0/answer"));
    let releaseAnswer!: () => void;
    const released = new Promise<void>(resolve => { releaseAnswer = resolve; });
    await second.route("**/checkpoints/pick/cp_0/answer", async route => {
      await released;
      await route.continue();
    });
    await oldForm.getByRole("button", { name: "Submit Answers" }).click();
    const oldRequest = await held;
    expect(oldRequest.postDataJSON().occurrence_id).toBe(before.checkpoints[0].occurrence_id);
    await preview(page, "deliver");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await saveAcknowledged(page, id);
    for (const inspector of [page, second]) {
      await expect(inspector.getByTestId("run-status-badge")).toHaveText("PENDING");
      await expect(inspector.getByTestId("checkpoint-card-cp_0")).toHaveCount(0);
    }
    await page.getByTestId("graph-node-pick").locator(".flow-node-header").click();
    await expect(page.getByTestId("node-inspector").getByText(/Reset applied · decision/)).toBeVisible();
    const pending = await snapshot();
    expect(pending.decisions.filter(d => d.kind === "node_reset")).toHaveLength(1);
    expect(writes).toEqual([]);
    await page.getByRole("button", { name: "Resume Run" }).click();
    await page.getByRole("tab", { name: "Stepper" }).click();
    const fresh = page.getByTestId("checkpoint-card-cp_0");
    await expect(fresh).toBeVisible();
    const waiting = await snapshot();
    expect(waiting.checkpoints[0].occurrence_id).not.toBe(before.checkpoints[0].occurrence_id);
    const rejection = second.waitForResponse(response => response.url().endsWith("/cp_0/answer"));
    releaseAnswer();
    expect((await rejection).status()).toBe(409);
    expect((await snapshot()).checkpoints[0].answer).toBeNull();

    await fresh.getByRole("radio", { name: `${url}/new` }).check();
    await fresh.getByRole("button", { name: "Submit Answers" }).click();
    await expect(second.getByTestId("run-status-badge")).toHaveText("SUCCESS");
    expect(writes).toEqual(["/new"]);

    // An inspector that opens on a terminal result also follows a later reset.
    await second.reload();
    await expect(second.getByTestId("run-status-badge")).toHaveText("SUCCESS");
    await preview(page, "deliver");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await saveAcknowledged(page, id);
    await expect(second.getByTestId("run-status-badge")).toHaveText("PENDING");
    expect(writes).toEqual(["/new"]);
    await page.getByRole("button", { name: "Resume Run" }).click();
    await page.getByRole("tab", { name: "Stepper" }).click();
    await fresh.getByRole("radio", { name: `${url}/old` }).check();
    await fresh.getByRole("button", { name: "Submit Answers" }).click();
    await expect(second.getByTestId("run-status-badge")).toHaveText("SUCCESS");
    expect(writes).toEqual(["/new", "/old"]);
  } finally {
    sink.close();
  }
});

for (const initialStatus of ["FAILED", "CANCELED"] as const) {
  test(`duplicate, reset and resume a ${initialStatus} run from a selected operation`, async ({ page }) => {
    const response = await page.request.post("/api/v1/runs", { data: {
      workflow_path: "workflows/reset-filename.yaml",
      workflow: { nodes: {
        pick: { op: "standard_io/interactive:AskChoice", inputs: { options_csv: "sub/bad.txt,ok.txt" } },
        write: { op: "standard_io/demo:WriteText", inputs: { text: "report", filename: "$pick.choice" } },
        keep: { op: "standard_io/demo:Echo", inputs: { text: "unchanged" } },
      } },
    } });
    expect(response.ok()).toBeTruthy();
    const { run_id: id } = await response.json();
    const state = async (runId: string): Promise<RunState> => (await page.request.get(`/api/v1/runs/${runId}`)).json();
    await page.goto(`/#/runs/${id}`);
    const status = page.getByTestId("run-status-badge");
    const form = page.getByTestId("checkpoint-card-cp_0");
    await expect(status).toHaveText("WAITING_FOR_USER");
    if (initialStatus === "FAILED") {
      await form.getByRole("radio", { name: "sub/bad.txt" }).check();
      await form.getByRole("button", { name: "Submit Answers" }).click();
    } else {
      await page.getByRole("button", { name: "Cancel Run" }).click();
    }
    await expect(status).toHaveText(initialStatus);
    const before = await state(id);
    const duplication = page.waitForResponse(r => r.url().endsWith(`/runs/${id}/duplicate`));
    await page.getByRole("button", { name: "Duplicate run" }).click();
    const duplicated = await duplication;
    expect(duplicated.status()).toBe(201);
    const { run_id: childId } = await duplicated.json();
    await expect(page).toHaveURL(url => url.hash === `#/runs/${childId}`);
    await expect(status).toHaveText(initialStatus);
    expect(before.nodes.keep.status).toBe("SUCCESS");

    await page.getByRole("tab", { name: "Graph" }).click();
    await page.getByTestId("graph-node-keep").click();
    await page.getByRole("button", { name: "Reset Operation" }).click();
    const keepPreview = page.getByRole("region", { name: "Reset draft" });
    await expect(keepPreview.getByRole("listitem")).toHaveText(["keep"]);
    await keepPreview.getByRole("button", { name: "Remove reset for keep" }).click();
    await expect(keepPreview).toHaveCount(0);

    await preview(page, "write");
    await page.getByRole("button", { name: "Save", exact: true }).click();
    await expect(status).toHaveText("PENDING");
    await page.getByRole("button", { name: "Resume Run" }).click();
    await page.getByRole("tab", { name: "Stepper" }).click();
    await form.getByRole("radio", { name: "ok.txt" }).check();
    await form.getByRole("button", { name: "Submit Answers" }).click();
    await expect(status).toHaveText("SUCCESS");
    const after = await state(childId);
    expect(await state(id)).toEqual(before);
    expect(after.nodes.keep).toEqual(before.nodes.keep);
    expect(after.decisions.filter(d => d.kind === "node_reset").map(d => d.reset?.affected_nodes))
      .toEqual([["pick", "write"]]);
  });
}

test("saves typed pending inputs without selecting a reset root", async ({ page }) => {
  test.setTimeout(60000);
  const created = await page.request.post("/api/v1/runs", { data: {
    workflow_path: "workflows/reset-pending.yaml",
    workflow: { nodes: {
      pick: { op: "standard_io/interactive:AskChoice", inputs: { options_csv: "http://localhost/one,http://localhost/two" } },
      deliver: { op: "standard_io/http:HttpPostJson", inputs: { url: "$pick.choice", payload: {} } },
    } },
  } });
  expect(created.status()).toBe(201);
  const { run_id: id } = await created.json();
  const api = `/api/v1/runs/${id}`;
  const snapshot = async (): Promise<RunState> => (await page.request.get(api)).json();
  await page.goto(`/#/runs/${id}`);
  await expect(page.getByTestId("run-status-badge")).toHaveText("WAITING_FOR_USER");
  const before = await snapshot();
  await page.getByRole("tab", { name: "Graph" }).click();
  await page.getByTestId("graph-node-deliver").locator(".flow-node-header").click();
  await page.getByRole("button", { name: "Edit Parameters" }).click();
  const parameters = page.getByRole("region", { name: "Reset parameters" });
  await expect(parameters.getByText("Null", { exact: true })).toBeVisible();
  await expect(parameters.getByLabel("url", { exact: true })).toHaveCount(0);
  await parameters.getByRole("spinbutton", { name: "timeout_seconds", exact: true }).fill("5");
  const toolbar = page.getByRole("group", { name: "Run actions" });
  await expect(toolbar.getByRole("button", { name: "Reset Operation" })).toHaveAttribute("aria-pressed", "false");
  await toolbar.getByRole("button", { name: "Save", exact: true }).click();
  await saveAcknowledged(page, id);
  await expect(page.getByTestId("run-status-badge")).toHaveText("PENDING");
  const saved = await snapshot();
  expect(saved.checkpoints).toEqual(before.checkpoints);
  expect(saved.decisions.at(-1)?.reset).toMatchObject({
    roots: [], overrides: { "deliver.timeout_seconds": 5 },
  });
});

const repoRoot = fileURLToPath(new URL("../..", import.meta.url));
const workflowPath = "workflows/reset_speed.yaml";
const speedWorkflow = `version: 1
name: reset_speed
stages:
  review:
    require_approval: true
    inputs:
      - ref: $render.speed
        label: Speed
    outputs:
      - ref: $render.report
        label: Rendered speed
  finish: {}
nodes:
  render:
    op: reset_fixture/render:Render
    stage: review
  finish:
    op: standard_io/demo:Echo
    stage: finish
    inputs:
      text: $render.report
`;

function renderOperation(updated = false) {
  return `from typing import TypedDict
from plynx_sdk import Op

class Render(Op):
    TITLE = "Report speed"

    class Outputs(TypedDict):
        report: str

    def run(self, ${updated ? "quality: int, " : ""}speed: float = 1.0${updated ? ", mute: bool = False" : ""}) -> Outputs:
        return {"report": str(speed)}
`;
}

const isolated = test.extend<{ workspace: { url: string; opPath: string; yamlPath: string } }>({
  workspace: async ({ request }, provide) => {
    const root = mkdtempSync(path.join(tmpdir(), "plynx-reset-ui-"));
    const pack = path.join(root, "custom_packs", "reset_fixture");
    mkdirSync(path.join(pack, "src", "reset_fixture"), { recursive: true });
    writeFileSync(path.join(pack, "src", "reset_fixture", "__init__.py"), "");
    mkdirSync(path.join(root, "workflows"));
    const yamlPath = path.join(root, workflowPath);
    writeFileSync(yamlPath, speedWorkflow);
    writeFileSync(path.join(root, "plynx.yaml"), "workflows: [workflows]\npacks: [custom_packs]\n");
    const opPath = path.join(pack, "src", "reset_fixture", "render.py");
    writeFileSync(opPath, renderOperation());
    const sdk = JSON.stringify(path.join(repoRoot, "packages", "plynx-sdk").split(path.sep).join("/"));
    writeFileSync(path.join(pack, "pyproject.toml"), `[project]
name = "reset-fixture"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["plynx-sdk"]

[build-system]
requires = ["uv_build>=0.9.0,<0.10"]
build-backend = "uv_build"

[tool.uv.sources]
plynx-sdk = { path = ${sdk}, editable = true }
`);
    const listener = createServer();
    listener.listen(0, "127.0.0.1");
    await once(listener, "listening");
    const address = listener.address();
    if (!address || typeof address === "string") throw new Error("Expected a TCP listener");
    const port = address.port;
    listener.close();
    await once(listener, "close");
    const url = `http://127.0.0.1:${port}`;
    const executable = process.platform === "win32" ? "Scripts/plynx.exe" : "bin/plynx";
    const server = spawn(path.join(repoRoot, ".venv", executable), ["ui", "--no-browser", "--port", String(port)], {
      cwd: root, env: { ...process.env, NO_UPDATE_NOTIFIER: "1" }, stdio: ["ignore", "ignore", "inherit"],
    });
    try {
      await expect.poll(async () => (await request.get(`${url}/health`).catch(() => null))?.ok(),
        { timeout: 15000 }).toBe(true);
      await provide({ url, opPath, yamlPath });
    } finally {
      if (server.exitCode === null && server.pid) {
        const exited = once(server, "exit");
        server.kill();
        await exited;
      }
      rmSync(root, { recursive: true, force: true });
    }
  },
});

for (const entry of ["runs", "editor"] as const) {
  isolated(`shares the reset and parameter draft across views in the ${entry} inspector`, async ({ page, workspace }) => {
    test.setTimeout(90000);
    const created = await page.request.post(`${workspace.url}/api/v1/runs`, { data: { workflow_path: workflowPath } });
    expect(created.status(), await created.text()).toBe(201);
    let { run_id: id } = await created.json();
    const runUrl = () => `${workspace.url}/api/v1/runs/${id}`;
    const snapshot = async (): Promise<RunState> => (await page.request.get(runUrl())).json();
    const openRun = () => page.goto(`${workspace.url}/#${entry === "runs" ? `/runs/${id}` : `/editor/${workflowPath}?view=stepper&run_id=${id}`}`);
    await openRun();
    const approval = page.getByRole("button", { name: "Approve & Continue" });
    await approval.click({ timeout: 25000 });
    await expect.poll(async () => (await snapshot()).status).toBe("SUCCESS");
    if (entry === "editor") {
      const duplicated = await page.request.post(`${runUrl()}/duplicate`);
      expect(duplicated.status()).toBe(201);
      id = (await duplicated.json()).run_id;
      await openRun();
    }
    const api = runUrl();
    const before = await snapshot();
    const output = { node_id: "render", port: "report", direction: "output", status: "produced" };
    const beforeOutput = before.recorded_ports?.find(p => p.node_id === "render" && p.direction === "output");
    expect(beforeOutput).toMatchObject({ ...output, value: { value: "1.0" } });
    writeFileSync(workspace.opPath, renderOperation(true));

    const graph = page.getByRole("tab", { name: "Graph" });
    const stepper = page.getByRole("tab", { name: "Stepper" });
    const toolbar = page.getByRole("group", { name: entry === "runs" ? "Run actions" : "Workflow actions" });
    const reset = toolbar.getByRole("button", { name: "Reset Operation" });
    const save = toolbar.getByRole("button", { name: "Save", exact: true });
    const resume = toolbar.getByRole("button", { name: "Resume Run", exact: true });
    const draft = page.getByRole("region", { name: "Reset draft" });
    const params = page.getByRole("region", { name: "Reset parameters" });
    const speed = params.getByLabel("Speed", { exact: true });
    const prompt = page.getByRole("dialog", { name: "Resume Run with unsaved changes?" });
    const confirm = prompt.getByRole("button", { name: "Save & Resume" });
    const openGraphNode = async (node: string) => {
      await page.getByTestId(`graph-node-status-${node}`).click();
      await expect(page.getByTestId("node-inspector")).toHaveAttribute("aria-label", new RegExp(`\\(${node}\\)$`));
    };
    const draftSpeed = async () => {
      await openGraphNode("render");
      await reset.click();
      await expect(speed).toHaveValue("1");
      await expect(page.getByTestId("graph-node-status-render")).toHaveText("PENDING");
      await expect(page.getByTestId("graph-node-status-finish")).toHaveText("PENDING");
      await expect(page.getByTestId("node-output-preview-render-report")).toHaveCount(0);
      await expect(page.getByText("Reset planned")).toHaveCount(0);
      await expect(page.getByTestId("stage-group-review")).not.toContainText("APPROVED");
      await speed.fill("0.8");
      await expect(save).toBeEnabled();
    };

    await graph.click();
    await draftSpeed();
    await openGraphNode("finish");
    await reset.click();
    await expect(draft.getByRole("list", { name: "Operations to reset" }).getByRole("listitem")).toHaveText(["render", "finish"]);
    await expect(draft.getByText("Stage approvals to reopen: review")).toBeVisible();
    await openGraphNode("render");
    await stepper.click();
    await expect(page.getByText("0 of 2 nodes completed (0%)")).toBeVisible();
    await expect(page.getByTestId("stage-run-content-review")).not.toContainText("1.0");
    await expect(speed).toHaveValue("0.8");
    await expect(params.getByLabel("quality", { exact: true })).toHaveValue("");
    await expect(params.getByLabel("mute", { exact: true })).not.toBeChecked();
    await resume.click();
    await prompt.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(speed).toHaveValue("0.8");
    await resume.click();
    await prompt.press("Escape");
    await expect(prompt).toHaveCount(0);
    await expect(resume).toBeFocused();
    await expect(speed).toHaveValue("0.8");
    await resume.click();
    await prompt.getByRole("button", { name: "Discard", exact: true }).click();
    await expect(draft).toHaveCount(0);
    await expect(page.getByText("2 of 2 nodes completed (100%)")).toBeVisible();
    await expect(page.getByTestId("stage-run-content-review")).toContainText("1.0");
    expect(await snapshot()).toEqual(before);

    await graph.click();
    await draftSpeed();
    await page.reload();
    await expect(draft).toHaveCount(0);
    expect(await snapshot()).toEqual(before);
    await draftSpeed();

    let resumes = 0;
    page.on("request", request => { if (request.url() === `${api}/resume`) resumes += 1; });
    if (entry === "editor") {
      // Rename after preview to make the server reject the confirmation.
      const stale = await page.request.patch(api, { data: { title: "Changed elsewhere" } });
      expect(stale.ok()).toBe(true);
      await resume.click();
      await confirm.click();
      await expect(draft.getByRole("alert")).toHaveText(/Reset plan changed/);
      await expect(speed).toHaveValue("0.8");
      expect(resumes).toBe(0);
      expect((await snapshot()).recorded_ports).toContainEqual(beforeOutput);
      await draft.getByRole("button", { name: "Refresh preview" }).click();
      await expect(save).toBeEnabled();
      await resume.click();
      await confirm.click();
    } else {
      // Lose the response after the server commits. Retrying the same plan returns its receipt.
      await page.route(`${api}/reset/apply`, async route => {
        const committed = await route.fetch();
        expect(committed.ok()).toBe(true);
        await route.abort();
      }, { times: 1 });
      await save.click();
      await expect(draft.getByRole("alert")).toBeVisible();
      await expect(speed).toHaveValue("0.8");
      await expect(save).toBeEnabled();
      await save.click();
      await expect(draft).toHaveCount(0);
      const saved = await snapshot();
      expect(saved.status).toBe("PENDING");
      expect(saved.run_inputs["render.speed"]).toBe(0.8);
      expect(saved.decisions.filter(decision => decision.kind === "node_reset")).toHaveLength(1);
      expect(resumes).toBe(0);
      await resume.click();
    }
    const review = page.getByTestId("stage-approval-card-review");
    if (entry === "editor") {
      await expect(review).toBeVisible();
      await openGraphNode("finish");
      await page.getByRole("button", { name: "Open inputs for review" }).click();
    } else await stepper.click();
    await expect(review.getByLabel("Speed", { exact: true })).toHaveValue("0.8");
    await review.getByLabel("quality", { exact: false }).fill("0");
    await review.getByRole("button", { name: "Start stage" }).click();
    if (entry === "editor") {
      await openGraphNode("render");
      await page.getByRole("button", { name: "Open approval for review" }).click();
    }
    await approval.click();
    await expect.poll(async () => (await snapshot()).status).toBe("SUCCESS");
    const after = await snapshot();
    expect(after.recorded_ports).toContainEqual(expect.objectContaining({ ...output, value: { kind: "scalar", value: "0.8" } }));
    const receipts = after.decisions.filter(decision => decision.kind === "node_reset");
    expect(receipts).toHaveLength(1);
    expect(receipts[0].reset).toMatchObject({ roots: ["render"], overrides: { "render.speed": 0.8 } });
    expect(resumes).toBe(1);

    await graph.click();
    await openGraphNode("render");
    await reset.click();
    await expect(speed).toHaveValue("0.8");
    await toolbar.getByRole("button", { name: "Discard", exact: true }).click();
    await expect(draft).toHaveCount(0);
    expect(readFileSync(workspace.yamlPath, "utf8")).toBe(speedWorkflow);
  });
}
