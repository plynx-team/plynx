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
  tracks: Array<{ instrument_id: string; cells: boolean[] }>;
}

interface PianoRoll {
  steps: number;
  octaves: number;
  rows: Array<{ pitch: number; cells: boolean[] }>;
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

test("saves chord, drum, and bass edits and runs the edited MIDI", async ({ page }) => {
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
    edited.tracks[0].cells[1] = true;
    edited.tracks.push({
      instrument_id: "rim",
      cells: [false, false, false, true, false, false, false, false],
    });

    const bass = initial.workflow.nodes.drums.inputs.bass_pattern as unknown as PianoRoll;
    expect(bass.octaves).toBe(2);
    const editedBass: PianoRoll = {
      ...bass,
      octaves: 3,
      rows: bass.rows.map((row) => ({ ...row, cells: [...row.cells] })),
    };
    editedBass.rows.find((row) => row.pitch === 36)!.cells[1] = true;
    editedBass.rows.push({ pitch: 48, cells: Array.from({ length: bass.steps }, (_, step) => step === 5) });

    const mutations: string[] = [];
    page.on("request", (request) => {
      if (["POST", "PUT", "PATCH", "DELETE"].includes(request.method())) {
        mutations.push(new URL(request.url()).pathname);
      }
    });

    await page.goto(`${url}/#/editor/${workflowPath}?view=graph`);
    const dialog = page.getByTestId("widget-full-dialog");
    const full = dialog.locator("iframe").contentFrame();
    await page.getByTestId("graph-node-chords").locator(".flow-node-header").click();
    const chordInput = page.getByTestId("inspector-input-chord_sequence");
    const chordMini = chordInput.locator("iframe").contentFrame();
    await chordMini.getByRole("button", { name: "Bar 1: vi", exact: true }).click();
    await chordMini.getByLabel("Choose chord").selectOption("ii");
    await chordInput.getByRole("button", { name: "Open in full" }).click();
    await expect(full.getByRole("button", { name: "Bar 1: ii", exact: true })).toBeVisible();
    await full.getByRole("combobox", { name: "Key", exact: true }).selectOption("Cm");
    await full.getByRole("button", { name: "i Cm", exact: true }).click();
    const appended = full.getByRole("button", { name: "Bar 5: i", exact: true });
    await appended.click();
    await full.getByRole("button", { name: "Remove chord", exact: true }).click();
    await expect(appended).toHaveCount(0);
    const text = full.getByLabel("Progression text");
    await text.fill("i - invalid");
    await full.getByRole("button", { name: "Apply text" }).click();
    await expect(full.getByRole("alert")).toHaveText("Unrecognized chord: invalid");
    await expect(full.getByRole("button", { name: "Bar 1: ii", exact: true })).toBeVisible();
    const editedChords = { key: "Cm", chords: ["i", "VI", "Fmaj7", "V7"] };
    await text.fill(editedChords.chords.join("\n"));
    await full.getByRole("button", { name: "Apply text" }).click();
    await expect(full.getByRole("button", { name: "Bar 3: Fmaj7", exact: true })).toBeVisible();
    await dialog.getByTestId("btn-close-widget-full").click();

    await page.getByTestId("graph-node-drums").locator(".flow-node-header").click();
    const input = page.getByTestId("inspector-input-pattern");
    const mini = input.locator("iframe").contentFrame();
    await mini.getByRole("button", { name: "Kick, step 2", exact: true }).click();
    await expect(mini.getByRole("button", { name: "Kick, step 2", exact: true }))
      .toHaveAttribute("aria-pressed", "true");
    await input.getByRole("button", { name: "Open in full" }).click();

    await expect(full.getByRole("button", { name: "Kick, step 2", exact: true }))
      .toHaveAttribute("aria-pressed", "true");
    const kick1 = await full.getByRole("button", { name: "Kick, step 1", exact: true }).boundingBox();
    const kick2 = await full.getByRole("button", { name: "Kick, step 2", exact: true }).boundingBox();
    expect(kick1).not.toBeNull();
    expect(kick2).not.toBeNull();
    expect(kick1!.width).toBe(kick1!.height);
    expect(kick2!.x).toBe(kick1!.x + kick1!.width);
    const drumLabelWidth = await full.getByRole("rowheader").first()
      .evaluate((label) => label.getBoundingClientRect().width);
    const steps = full.getByLabel("Steps per bar");
    await steps.fill("8");
    await steps.press("Tab");
    await expect(full.getByLabel("Kick, step 9", { exact: true })).toHaveCount(0);
    await full.getByRole("button", { name: "Remove Snare" }).click();
    await full.getByRole("combobox", { name: "Instrument", exact: true }).selectOption("rim");
    await full.getByRole("button", { name: "Add track" }).click();
    await full.getByRole("button", { name: "Rimshot, step 4", exact: true }).click();
    await dialog.getByTestId("btn-close-widget-full").click();
    await expect(mini.getByRole("button", { name: "Rimshot, step 4", exact: true })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    const bassInput = page.getByTestId("inspector-input-bass_pattern");
    const bassMini = bassInput.locator("iframe").contentFrame();
    const bassCell = bassMini.getByRole("button", { name: "C2, step 2", exact: true });
    await bassCell.click();
    await expect(bassCell).toHaveAttribute("aria-pressed", "true");
    await bassInput.getByRole("button", { name: "Open in full" }).click();
    await expect(full.getByRole("rowheader")).toHaveCount(24);
    const bassLabelWidth = await full.getByRole("rowheader").first()
      .evaluate((label) => label.getBoundingClientRect().width);
    expect(bassLabelWidth).toBe(drumLabelWidth);
    const octaves = full.getByLabel("Octaves");
    await octaves.fill("3");
    await octaves.press("Tab");
    await expect(full.getByRole("rowheader")).toHaveCount(36);
    const highNote = full.getByRole("button", { name: "C3, step 6", exact: true });
    await highNote.click();
    await expect(highNote).toHaveAttribute("aria-pressed", "true");
    await dialog.getByTestId("btn-close-widget-full").click();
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
    expect(saved.workflow.nodes.chords.inputs.chord_sequence).toEqual(editedChords);
    expect(saved.workflow.nodes.drums.inputs.pattern).toEqual(edited);
    expect(saved.workflow.nodes.drums.inputs.bass_pattern).toEqual(editedBass);

    await page.getByTestId("btn-run-workflow").click();
    const launch = page.getByTestId("run-inputs-modal");
    const launchChords = launch.locator('[data-widget-id="pedalboard_studio:chord_picker"] iframe').contentFrame();
    await expect(launchChords.getByRole("button", { name: "Bar 3: Fmaj7", exact: true })).toBeVisible();
    const launchGrid = launch.locator('[data-widget-id="pedalboard_studio:sequencer"] iframe').contentFrame();
    await expect(launchGrid.getByRole("button", { name: "Snare, step 1", exact: true })).toHaveCount(0);
    await expect(launchGrid.getByRole("button", { name: "Rimshot, step 4", exact: true })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    const launchBass = launch.locator('[data-widget-id="pedalboard_studio:piano_roll"] iframe').contentFrame();
    await expect(launchBass.getByRole("button", { name: "C3, step 6", exact: true }))
      .toHaveAttribute("aria-pressed", "true");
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

    async function readNotes(node: string): Promise<Array<[number, number, number, number]>> {
      const midi = await page.request.get(`${url}/api/v1/runs/${run_id}/nodes/${node}/outputs/midi?download=true`);
      expect(midi.ok()).toBeTruthy();
      const midiPath = path.join(workspace, `${node}.mid`);
      writeFileSync(midiPath, await midi.body());
      return JSON.parse(execFileSync(python, ["-c",
        "import json, sys; from pathlib import Path; from pedalboard_studio.midi_io import read_midi; " +
        "print(json.dumps([[n.start_sec, n.pitch, n.velocity, n.channel] for n in read_midi(Path(sys.argv[1])).notes]))",
        midiPath,
      ], { encoding: "utf8" }));
    }
    const harmony = await readNotes("chords");
    expect(harmony.filter(([, pitch]) => pitch < 60).map(([, pitch]) => pitch)).toEqual([48, 56, 53, 55]);
    const notes = await readNotes("drums");
    const rimshots = notes.filter(([, pitch, , channel]) => pitch === 37 && channel === 9);
    expect(rimshots).toHaveLength(4);
    const stepSeconds = (60 / 112) * 4 / 8;
    expect(rimshots[0][0]).toBeCloseTo((3 + 0.12) * stepSeconds, 3);
    expect(rimshots[0][2]).toBe(96);
    expect(notes.some(([, pitch]) => pitch === 38)).toBe(false);
    const kicks = notes.filter(([, pitch, , channel]) => pitch === 36 && channel === 9);
    expect(kicks[1][0]).toBeCloseTo((1 + 0.12) * stepSeconds, 3);
    expect(kicks[1][2]).toBe(96);
    const highBass = notes.filter(([, pitch, , channel]) => pitch === 48 && channel === 0);
    expect(highBass).toHaveLength(4);
    expect(highBass[0][0]).toBeCloseTo((5 + 0.12) * (60 / 112) * 4 / 16, 3);
    expect(highBass[0][2]).toBe(92);

    await page.goto(`${url}/#/editor/${workflowPath}?view=stepper&run_id=${run_id}`);
    const composition = page.getByTestId("stage-card-score_composition");
    await expect(composition).toBeVisible();
    if ((await composition.getAttribute("open")) === null) {
      await composition.locator(":scope > summary").click();
    }
    const recordedChords = composition.getByTestId("submitted-input-typed-chords.chord_sequence");
    const recordedChordMini = recordedChords.locator("iframe").contentFrame();
    await expect(recordedChordMini.getByRole("button", { name: "Bar 3: Fmaj7", exact: true })).toBeDisabled();
    for (const [port, activeCell] of [["pattern", "Kick, step 2"], ["bass_pattern", "C2, step 2"]]) {
      const recorded = composition.getByTestId(`submitted-input-typed-drums.${port}`);
      const recordedMini = recorded.locator("iframe").contentFrame();
      await expect(recordedMini.getByRole("table")).toHaveCSS("opacity", "0.65");
      const cell = recordedMini.getByRole("button", { name: activeCell, exact: true });
      await expect(cell).toBeDisabled();
      await expect(cell).toHaveAttribute("aria-pressed", "true");
      await recorded.getByRole("button", { name: "Open in full" }).click();
      await expect(full.getByRole("table")).toHaveCSS("opacity", "0.65");
      await expect(full.getByRole("button", { name: activeCell, exact: true })).toBeDisabled();
      await dialog.getByTestId("btn-close-widget-full").click();
    }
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
