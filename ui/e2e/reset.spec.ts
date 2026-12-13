import { createServer } from "node:http";
import { expect, test } from "@playwright/test";
import type { Page } from "@playwright/test";
import type { RunState } from "../src/api/types.gen";

async function preview(page: Page, downstream: string) {
  await page.getByRole("tab", { name: "Graph" }).click();
  await page.getByTestId("graph-node-pick").click();
  await page.getByRole("group", { name: "Run actions" }).getByRole("button", { name: "Reset Operation" }).click();
  const affected = page.getByRole("dialog", { name: "Reset pick?" }).getByRole("list", { name: "Operations to reset" });
  await expect(affected.getByRole("listitem")).toHaveText(["pick", downstream]);
}

test("reset confirms writes, refreshes two inspectors and invalidates a delayed answer", async ({ page, context }) => {
  test.setTimeout(90000);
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
    await page.getByRole("button", { name: "Cancel reset" }).click();
    expect(await snapshot()).toEqual(before);
    await preview(page, "deliver");
    await page.getByRole("button", { name: "Confirm reset" }).click();
    await expect(page.getByText("Resuming can repeat these external writes.")).toBeVisible();
    await expect(page.getByText("deliver (standard_io/http:HttpPostJson)")).toBeVisible();
    await page.getByRole("button", { name: "Cancel reset" }).click();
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
    await page.getByRole("button", { name: "Confirm reset" }).click();
    await page.getByRole("button", { name: "Acknowledge writes and reset" }).click();
    for (const inspector of [page, second]) {
      await expect(inspector.getByTestId("run-status-badge")).toHaveText("PENDING");
      await expect(inspector.getByTestId("checkpoint-card-cp_0")).toHaveCount(0);
    }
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
    await page.getByRole("button", { name: "Confirm reset" }).click();
    await page.getByRole("button", { name: "Acknowledge writes and reset" }).click();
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
    const keepPreview = page.getByRole("dialog", { name: "Reset keep?" });
    await expect(keepPreview.getByRole("listitem")).toHaveText(["keep"]);
    await keepPreview.press("Escape");
    await expect(keepPreview).toHaveCount(0);
    await expect(page.getByRole("button", { name: "Reset Operation" })).toBeFocused();

    await preview(page, "write");
    await page.getByRole("button", { name: "Confirm reset" }).click();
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
