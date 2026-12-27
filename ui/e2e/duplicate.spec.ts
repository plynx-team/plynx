import { expect as baseExpect, test } from "@playwright/test";
import type { RunState } from "../src/api/types.gen";

const expect = baseExpect.configure({ timeout: 15000 });

for (const host of ["runs", "editor"]) {
  test(`duplicate and reset a paused run in the ${host} inspector`, async ({ page }) => {
    test.setTimeout(60000);
    const workflowPath = "examples/workflows/foo_or_woo.yaml";
    const create = await page.request.post("/api/v1/runs", { data: {
      workflow_path: workflowPath,
      workflow: { nodes: {
        pick: { op: "standard_io/interactive:AskChoice", inputs: { question: "Color?", options_csv: "red,blue" } },
        finish: { op: "standard_io/interactive:AskChoice", inputs: { question: "$pick.choice", options_csv: "small,large" } },
      } },
    } });
    expect(create.status()).toBe(201);
    const { run_id: parent } = await create.json();
    const path = (id: string) => host === "runs"
      ? `/#/runs/${id}` : `/#/editor/${workflowPath}?view=stepper&run_id=${id}`;
    const state = async (id: string): Promise<RunState> => (await page.request.get(`/api/v1/runs/${id}`)).json();
    const answer = async (value: string) => {
      const form = page.getByTestId("checkpoint-card-cp_0");
      await form.getByRole("radio", { name: value, exact: true }).check();
      await form.getByRole("button", { name: "Submit Answers" }).click();
    };
    await page.goto(path(parent));
    await answer("red");
    await expect(page.getByRole("radio", { name: "large" })).toBeVisible();
    const before = await state(parent);

    const toolbar = page.getByRole("group", { name: host === "runs" ? "Run actions" : "Workflow actions" });
    if (host === "editor") {
      const banner = page.getByTestId("run-mode-hud");
      await expect(banner.getByText("Inspecting Run")).toBeVisible();
      await expect(banner.getByRole("button", { name: "Duplicate run" })).toHaveCount(0);
    }
    const duplication = page.waitForResponse(response => response.url().endsWith(`/runs/${parent}/duplicate`));
    await toolbar.getByRole("button", { name: "Duplicate run", exact: true }).click();
    const response = await duplication;
    expect(response.status()).toBe(201);
    const child = await response.json();
    expect(child.parent_run_id).toBe(parent);
    expect(child.run_id).not.toBe(parent);
    await expect(page).toHaveURL(url => `${url.pathname}${url.hash}` === path(child.run_id));
    await expect(page.getByText(`Duplicated from ${parent}`)).toBeVisible();
    await expect(page.getByRole("radio", { name: "small" })).toBeVisible();

    await expect(page.getByRole("button", { name: "Reset Operation" })).toHaveCount(0);
    await page.getByText("Technical details", { exact: true }).click();
    await page.getByRole("button", { name: /^pick •/ }).click();
    const resetButton = toolbar.getByRole("button", { name: "Reset Operation" });
    await expect(resetButton).toBeVisible();
    await page.getByRole("button", { name: "Close operation inspector" }).click();
    await expect(resetButton).toHaveCount(0);
    await page.getByRole("button", { name: /^pick •/ }).click();
    await resetButton.click();
    const affected = page.getByRole("region", { name: "Reset draft" }).getByRole("list", { name: "Operations to reset" });
    await expect(affected.getByRole("listitem")).toHaveText(["pick", "finish"]);
    const reset = page.waitForResponse(response => response.url().endsWith(`/runs/${child.run_id}/reset/apply`));
    await page.getByRole("button", { name: "Save", exact: true }).click();
    expect((await reset).status()).toBe(200);
    await expect(page.getByText(/Reset applied · decision/)).toBeVisible();
    await page.getByRole("button", { name: "Resume Run" }).click();
    await answer("blue");
    await answer("small");
    await expect.poll(async () => (await state(child.run_id)).status).toBe("SUCCESS");
    const unchanged = await state(parent);
    expect(unchanged.decisions).toEqual(before.decisions);
    expect(unchanged.checkpoints).toEqual(before.checkpoints);
    expect(unchanged.recorded_ports).toEqual(before.recorded_ports);

    await page.goto(path(parent));
    await answer("large");
    await expect.poll(async () => (await state(parent)).status).toBe("SUCCESS");
    await expect.poll(async () => (await state(parent)).owner_pid).toBeNull();
    const finalParent = await state(parent);
    const finalChild = await state(child.run_id);
    expect(finalParent.checkpoints.map(cp => cp.answer)).toEqual(["red", "large"]);
    expect(finalChild.checkpoints.map(cp => cp.answer)).toEqual(["blue", "small"]);
    expect(finalChild.decisions[0].kind).toBe("duplicated_from");
    expect(finalChild.decisions.filter(d => d.kind === "node_reset")).toHaveLength(1);
    const completedCopy = page.waitForResponse(response => response.url().endsWith(`/runs/${parent}/duplicate`));
    await toolbar.getByRole("button", { name: "Duplicate run", exact: true }).click();
    const result = await completedCopy;
    expect(result.status()).toBe(201);
    const { run_id: copyId } = await result.json();
    await expect(page).toHaveURL(url => `${url.pathname}${url.hash}` === path(copyId));
    const copy = await state(copyId);
    expect(copy.status).toBe("SUCCESS");
    expect(copy.parent_run_id).toBe(parent);
    expect(copy.finished_at).toBe(copy.created_at);
    expect(copy.nodes).toEqual(finalParent.nodes);
    expect(copy.checkpoints.map(cp => cp.answer)).toEqual(["red", "large"]);
    expect(await state(parent)).toEqual(finalParent);
  });
}
