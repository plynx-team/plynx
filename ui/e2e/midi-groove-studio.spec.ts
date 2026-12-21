import { execFileSync, spawn } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "@playwright/test";
import type { RunState, WorkflowDocument } from "../src/api/types.gen";

const repoRoot = fileURLToPath(new URL("../..", import.meta.url));
const binDir = path.join(repoRoot, ".venv", process.platform === "win32" ? "Scripts" : "bin");
const plynx = path.join(binDir, process.platform === "win32" ? "plynx.exe" : "plynx");
const python = path.join(binDir, process.platform === "win32" ? "python.exe" : "python");
const workflowPath = "workflows/midi_groove_studio.yaml";

test.use({ actionTimeout: 10000 });

interface Pattern {
  steps: number;
  tracks: Array<{ instrument_id: string; cells: string[] }>;
}

async function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      server.close(() => {
        if (address && typeof address === "object") resolve(address.port);
        else reject(new Error("Could not allocate a port"));
      });
    });
  });
}

test("saves a mini and full sequencer edit to workflow YAML and runs the edited MIDI", async ({ page }) => {
  test.setTimeout(90000);
  const port = await freePort();
  const url = `http://127.0.0.1:${port}`;
  const workflowUrl = `${url}/api/v1/workflows/${workflowPath}`;
  const workspace = mkdtempSync(path.join(os.tmpdir(), "plynx-midi-groove-"));
  mkdirSync(path.join(workspace, "workflows"));
  copyFileSync(path.join(repoRoot, "examples", workflowPath), path.join(workspace, workflowPath));
  const packs = path.join(repoRoot, "examples", "custom_packs").split(path.sep).join("/");
  writeFileSync(path.join(workspace, "plynx.yaml"), `packs: [${JSON.stringify(packs)}]\n`);
  const server = spawn(plynx, ["ui", "--no-browser", "--port", String(port)], {
    cwd: workspace,
    env: { ...process.env, NO_UPDATE_NOTIFIER: "1" },
    stdio: "ignore",
  });
  try {
    await expect.poll(async () => {
      try {
        return (await page.request.get(`${url}/health`)).ok();
      } catch {
        return false;
      }
    }, { timeout: 15000 }).toBe(true);

    const initial = (await (await page.request.get(workflowUrl)).json()) as WorkflowDocument;
    const pattern = initial.workflow.nodes.drums.inputs.pattern as unknown as Pattern;
    expect(pattern.steps).toBe(16);
    expect(pattern.tracks.map((track) => track.instrument_id)).toContain("snare");
    const edited: Pattern = {
      steps: 8,
      tracks: pattern.tracks
        .filter((track) => track.instrument_id !== "snare")
        .map((track) => ({ ...track, cells: track.cells.slice(0, 8) })),
    };
    edited.tracks[0].cells[1] = "hit";
    edited.tracks.push({
      instrument_id: "rim",
      cells: ["rest", "rest", "rest", "accent", "rest", "rest", "rest", "rest"],
    });

    const mutations: string[] = [];
    page.on("request", (request) => {
      if (["POST", "PUT", "PATCH", "DELETE"].includes(request.method())) {
        mutations.push(new URL(request.url()).pathname);
      }
    });

    await page.goto(`${url}/#/editor/${workflowPath}?view=graph`);
    await page.getByTestId("graph-node-drums").locator(".flow-node-header").click();
    const input = page.getByTestId("inspector-input-pattern");
    const mini = input.locator("iframe").contentFrame();
    await mini.getByRole("button", { name: "Kick, step 2: Rest", exact: true }).click();
    await expect(mini.getByRole("button", { name: "Kick, step 2: Hit", exact: true }))
      .toHaveAttribute("aria-pressed", "true");
    await input.getByRole("button", { name: "Open in full" }).click();

    const dialog = page.getByTestId("widget-full-dialog");
    const full = dialog.locator("iframe").contentFrame();
    await expect(full.getByLabel("Kick, step 2", { exact: true })).toHaveValue("hit");
    const steps = full.getByLabel("Steps per bar");
    await steps.fill("8");
    await steps.press("Tab");
    await expect(full.getByLabel("Kick, step 9", { exact: true })).toHaveCount(0);
    await full.getByRole("button", { name: "Remove Snare" }).click();
    await full.getByRole("combobox", { name: "Instrument", exact: true }).selectOption("rim");
    await full.getByRole("button", { name: "Add track" }).click();
    await full.getByLabel("Rimshot, step 4", { exact: true }).selectOption("accent");
    await dialog.getByTestId("btn-close-widget-full").click();
    await expect(mini.getByRole("button", { name: "Rimshot, step 4: Accent" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    expect(mutations).toEqual([]);

    const save = page.waitForResponse((res) => res.url() === workflowUrl && res.request().method() === "PUT");
    await page.getByTestId("btn-save-workflow").click();
    expect((await save).ok()).toBeTruthy();
    await expect(page.getByTestId("save-status")).toHaveText("Saved");
    expect(mutations).toEqual([`/api/v1/workflows/${workflowPath}`]);
    const reload = page.waitForResponse(
      (res) => decodeURIComponent(res.url()) === workflowUrl && res.request().method() === "GET",
    );
    await page.reload();
    const saved = (await (await reload).json()) as WorkflowDocument;
    expect(saved.workflow.nodes.drums.inputs.pattern).toEqual(edited);

    await page.getByTestId("btn-run-workflow").click();
    const launch = page.getByTestId("run-inputs-modal");
    const launchGrid = launch.locator('[data-widget-id="pedalboard_studio:sequencer"] iframe').contentFrame();
    await expect(launchGrid.getByRole("button", { name: "Snare, step 1: Rest" })).toHaveCount(0);
    await expect(launchGrid.getByRole("button", { name: "Rimshot, step 4: Accent" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    const createRun = page.waitForResponse(
      (res) => res.url() === `${url}/api/v1/runs` && res.request().method() === "POST",
    );
    await launch.getByRole("button", { name: "Start Run" }).click();
    const response = await createRun;
    expect(response.ok()).toBeTruthy();
    const { run_id } = (await response.json()) as { run_id: string };
    const fetchRun = async () => (await (await page.request.get(`${url}/api/v1/runs/${run_id}`)).json()) as RunState;
    await expect.poll(async () => (await fetchRun()).status, { timeout: 55000 }).toBe("SUCCESS");
    expect((await fetchRun()).checkpoints).toEqual([]);

    const midi = await page.request.get(`${url}/api/v1/runs/${run_id}/nodes/drums/outputs/midi?download=true`);
    expect(midi.ok()).toBeTruthy();
    const midiPath = path.join(workspace, "drums.mid");
    writeFileSync(midiPath, await midi.body());
    const notes = JSON.parse(execFileSync(python, ["-c",
      "import json, sys; from pathlib import Path; from pedalboard_studio.midi_io import read_midi; " +
      "print(json.dumps([[n.start_sec, n.pitch, n.velocity] for n in read_midi(Path(sys.argv[1])).notes if n.channel == 9]))",
      midiPath,
    ], { encoding: "utf8" })) as Array<[number, number, number]>;
    const rimshots = notes.filter(([, pitch]) => pitch === 37);
    expect(rimshots).toHaveLength(4);
    const stepSeconds = (60 / 112) * 4 / 8;
    expect(rimshots[0][0]).toBeCloseTo((3 + 0.12) * stepSeconds, 3);
    expect(rimshots[0][2]).toBe(120);
    expect(notes.some(([, pitch]) => pitch === 38)).toBe(false);
    const kicks = notes.filter(([, pitch]) => pitch === 36);
    expect(kicks[1][0]).toBeCloseTo((1 + 0.12) * stepSeconds, 3);
    expect(kicks[1][2]).toBe(96);
    expect(mutations).toEqual([`/api/v1/workflows/${workflowPath}`, "/api/v1/runs"]);
  } finally {
    const exited = new Promise<void>((resolve) => server.once("exit", () => resolve()));
    if (server.exitCode === null && server.signalCode === null && server.pid) {
      server.kill();
      const timeout = setTimeout(() => server.kill("SIGKILL"), 4000);
      await exited;
      clearTimeout(timeout);
    }
    rmSync(workspace, { recursive: true, force: true });
  }
});
