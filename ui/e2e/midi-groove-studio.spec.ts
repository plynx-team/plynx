import { execFileSync, spawn } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type FrameLocator } from "@playwright/test";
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
  rows: Array<{ pitch: number; cells: Array<boolean | number> }>;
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
  await page.setViewportSize({ width: 1280, height: 740 });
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
    editedBass.rows.push({ pitch: 48, cells: Array.from({ length: bass.steps }, (_, step) => step === 4 ? 3 : false) });

    const mutations: string[] = [];
    page.on("request", (request) => {
      if (["POST", "PUT", "PATCH", "DELETE"].includes(request.method())) {
        mutations.push(new URL(request.url()).pathname);
      }
    });

    await page.goto(`${url}/#/editor/${workflowPath}?view=graph`);
    const dialog = page.getByTestId("widget-full-dialog");
    const full = dialog.locator("iframe").contentFrame();
    const expectContentFit = async (frame: FrameLocator, padding: number) => {
      await expect(frame.locator("html")).toHaveCSS("padding", `${padding}px`);
      await expect.poll(() => frame.locator("body").evaluate((body, inset) => ({
        extraHeight: document.documentElement.clientHeight - Math.ceil(body.getBoundingClientRect().height + 2 * inset),
        verticalOverflow: document.documentElement.scrollHeight > document.documentElement.clientHeight,
      }), padding)).toEqual({ extraHeight: 0, verticalOverflow: false });
    };
    const expectBeatDivider = async () => {
      const row = full.locator("tbody tr").first();
      const regular = row.locator(".cell").first();
      const beat = row.locator(".cell.beat").first();
      await expect(beat).toHaveCSS("border-left-width", "0px");
      await expect(beat).not.toHaveCSS("box-shadow", await regular.evaluate((cell) => getComputedStyle(cell).boxShadow));
    };
    const expectAlignedGrid = async (frame: FrameLocator, header: boolean) => {
      const firstRow = frame.locator("tbody tr").first();
      const bounds = await firstRow.getByRole("rowheader").boundingBox();
      const cell = await firstRow.locator(".cell").first().boundingBox();
      expect(bounds!.y).toBe(cell!.y);
      expect(bounds!.height).toBe(cell!.height);
      expect(bounds!.x + bounds!.width).toBe(cell!.x);
      const corner = header ? frame.locator("thead td").first() : firstRow.getByRole("rowheader");
      const lines = await corner.evaluate((element) => getComputedStyle(element).boxShadow);
      expect(lines).toMatch(/rgb\([^)]+\) 1px 0px 0px 0px inset/);
      expect(lines).toMatch(/rgb\([^)]+\) 0px 1px 0px 0px inset/);
    };
    const bassStep = (note: string, step: number) => full.getByRole("button", { name: `${note}, step ${step}`, exact: true });
    const dragBassNote = async (sourceNote: string, sourceStep: number, targetNote: string, targetStep: number) => {
      const source = bassStep(sourceNote, sourceStep);
      const target = bassStep(targetNote, targetStep);
      await source.scrollIntoViewIfNeeded();
      await target.scrollIntoViewIfNeeded();
      const from = (await source.boundingBox())!;
      const to = (await target.boundingBox())!;
      await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
      await page.mouse.down();
      await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, { steps: 5 });
      await page.mouse.up();
    };
    await page.getByTestId("graph-node-chords").locator(".flow-node-header").click();
    const chordInput = page.getByTestId("inspector-input-chord_sequence");
    const chordMini = chordInput.locator("iframe").contentFrame();
    await chordMini.getByRole("button", { name: "Bar 1: vi", exact: true }).click();
    await chordMini.getByLabel("Choose chord").selectOption("ii");
    await expectContentFit(chordMini, 6);
    expect(await chordMini.locator("html").evaluate(() => window.innerHeight)).toBeLessThan(56);
    await chordInput.getByRole("button", { name: "Open in full" }).click();
    await expect(full.getByRole("button", { name: "Bar 1: ii", exact: true })).toBeVisible();
    await expectContentFit(full, 12);
    const removeChord = full.getByRole("button", { name: "Remove chord", exact: true });
    const paletteChord = full.getByRole("button", { name: "I C", exact: true });
    expect((await removeChord.boundingBox())!.height).toBe((await paletteChord.boundingBox())!.height);
    await expect(removeChord.locator("svg")).toBeVisible();
    await full.getByRole("combobox", { name: "Key", exact: true }).selectOption("Cm");
    await full.getByRole("button", { name: "i Cm", exact: true }).click();
    const appended = full.getByRole("button", { name: "Bar 5: i", exact: true });
    await appended.click();
    await removeChord.click();
    await expect(appended).toHaveCount(0);
    const text = full.getByLabel("Progression text");
    await text.fill("i - invalid");
    await full.getByRole("button", { name: "Apply text" }).click();
    await expect(full.getByRole("alert")).toHaveText("Unrecognized chord: invalid");
    await expectContentFit(full, 12);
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
    await expectContentFit(mini, 6);
    await expectAlignedGrid(mini, false);
    await input.getByRole("button", { name: "Open in full" }).click();

    await expect(full.getByRole("button", { name: "Kick, step 2", exact: true }))
      .toHaveAttribute("aria-pressed", "true");
    await expectContentFit(full, 12);
    await expectBeatDivider();
    await expectAlignedGrid(full, true);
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
    await expect(bassInput).toContainText("Inline preview is unavailable");
    await expect(bassInput.locator("iframe")).toHaveCount(0);
    await bassInput.getByRole("button", { name: "Open in full" }).click();
    await expect(full.getByRole("rowheader")).toHaveCount(24);
    await expectContentFit(full, 12);
    await expectBeatDivider();
    await expectAlignedGrid(full, true);
    const twoOctaveHeight = (await dialog.locator("iframe").boundingBox())!.height;
    const bassCell = bassStep("C2", 2);
    await bassCell.press("Space");
    await expect(bassCell).toHaveAttribute("aria-pressed", "true");
    await dragBassNote("C2", 10, "C2", 8);
    await expect(bassStep("C2", 8)).toHaveAttribute("data-note-start", "");
    await expect(bassStep("C2", 10)).toHaveAttribute("data-note-end", "");
    await bassStep("C2", 9).click();
    await expect(bassStep("C2", 8)).toHaveAttribute("aria-pressed", "false");
    await expect(bassStep("C2", 10)).toHaveAttribute("aria-pressed", "false");
    const bassLabelWidth = await full.getByRole("rowheader").first()
      .evaluate((label) => label.getBoundingClientRect().width);
    expect(bassLabelWidth).toBe(drumLabelWidth);
    const octaves = full.getByLabel("Octaves");
    await octaves.fill("3");
    await octaves.press("Tab");
    await expect(full.getByRole("rowheader")).toHaveCount(36);
    await expect.poll(async () => (await dialog.locator("iframe").boundingBox())!.height)
      .toBeGreaterThan(twoOctaveHeight);
    await expect.poll(() => full.locator("html").evaluate((root) => root.scrollHeight))
      .toBeGreaterThan((await dialog.locator("iframe").boundingBox())!.height);
    await dragBassNote("C3", 4, "C3", 5);
    await dragBassNote("D3", 8, "D3", 6);
    await dragBassNote("D3", 7, "C3", 6);
    await expect(bassStep("C3", 4)).toHaveAttribute("aria-pressed", "false");
    await expect(bassStep("C3", 5)).toHaveAttribute("data-note-start", "");
    await expect(bassStep("C3", 7)).toHaveAttribute("data-note-end", "");
    await expect(bassStep("D3", 7)).toHaveAttribute("aria-pressed", "false");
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

    await page.setViewportSize({ width: 1280, height: 460 });
    await page.getByTestId("btn-run-workflow").click();
    const launch = page.getByTestId("run-inputs-modal");
    await launch.getByRole("button", { name: "Maximize dialog" }).click();
    expect(await launch.getByTestId("run-inputs-modal-window").evaluate((dialog) => {
      const { x, y, width } = dialog.getBoundingClientRect();
      const header = document.querySelector(".Header")!.getBoundingClientRect();
      return y + 4 < header.bottom && dialog.contains(document.elementFromPoint(x + width / 2, y + 4));
    })).toBe(true);
    await launch.getByRole("button", { name: "Restore dialog size" }).click();
    const launchChords = launch.locator('[data-widget-id="pedalboard_studio:chord_picker"] iframe').contentFrame();
    await expect(launchChords.getByRole("button", { name: "Bar 3: Fmaj7", exact: true })).toBeVisible();
    const launchGrid = launch.locator('[data-widget-id="pedalboard_studio:sequencer"] iframe').contentFrame();
    await expect(launchGrid.getByRole("button", { name: "Snare, step 1", exact: true })).toHaveCount(0);
    await expect(launchGrid.getByRole("button", { name: "Rimshot, step 4", exact: true })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    const launchBass = launch.getByTestId("port-input-bass_pattern");
    const startRun = launch.getByRole("button", { name: "Start Run" });
    const header = launch.getByText("Run Workflow", { exact: true });
    const footer = launch.getByRole("textbox", { name: "Run title" });
    await expect(startRun).toBeInViewport();
    const headerBounds = await header.boundingBox();
    const footerBounds = await footer.boundingBox();
    const launchBody = launch.getByTestId("run-inputs-body");
    await launchBody.evaluate((body) => { body.scrollTop = body.scrollHeight; });
    await expect.poll(() => launchBody.evaluate((body) => body.scrollTop)).toBeGreaterThan(0);
    expect(await header.boundingBox()).toEqual(headerBounds);
    expect(await footer.boundingBox()).toEqual(footerBounds);
    await launchBass.getByRole("button", { name: "Open in full" }).click();
    await expect(full.getByRole("button", { name: "C3, step 6", exact: true }))
      .toHaveAttribute("aria-pressed", "true");
    await dialog.getByTestId("btn-close-widget-full").click();
    const createRun = page.waitForResponse(
      (res) => res.url() === `${url}/api/v1/runs` && res.request().method() === "POST",
    );
    await startRun.click();
    const response = await createRun;
    expect(response.ok()).toBeTruthy();
    const { run_id } = (await response.json()) as { run_id: string };
    const fetchRun = async () => (await (await page.request.get(`${url}/api/v1/runs/${run_id}`)).json()) as RunState;
    await expect.poll(async () => (await fetchRun()).status, { timeout: 55000 }).toBe("SUCCESS");
    expect((await fetchRun()).checkpoints).toEqual([]);

    async function readNotes(node: string): Promise<Array<[number, number, number, number, number]>> {
      const midi = await page.request.get(`${url}/api/v1/runs/${run_id}/nodes/${node}/outputs/midi?download=true`);
      expect(midi.ok()).toBeTruthy();
      const midiPath = path.join(workspace, `${node}.mid`);
      writeFileSync(midiPath, await midi.body());
      return JSON.parse(execFileSync(python, ["-c",
        "import json, sys; from pathlib import Path; from pedalboard_studio.midi_io import read_midi; " +
        "print(json.dumps([[n.start_sec, n.pitch, n.velocity, n.channel, n.duration_sec] for n in read_midi(Path(sys.argv[1])).notes]))",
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
    expect(highBass[0][0]).toBeCloseTo(4 * (60 / 112) * 4 / 16, 3);
    expect(highBass[0][2]).toBe(92);
    expect(highBass[0][4]).toBeCloseTo(2.92 * (60 / 112) * 4 / 16, 3);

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
      if (port === "pattern") {
        const recordedMini = recorded.locator("iframe").contentFrame();
        await expect(recordedMini.getByRole("table")).toHaveCSS("opacity", "0.65");
        const cell = recordedMini.getByRole("button", { name: activeCell, exact: true });
        await expect(cell).toBeDisabled();
        await expect(cell).toHaveAttribute("aria-pressed", "true");
      } else {
        await expect(recorded).toContainText("Inline preview is unavailable");
      }
      await recorded.getByRole("button", { name: "Open in full" }).click();
      await expect(full.getByRole("table")).toHaveCSS("opacity", "0.65");
      await expect(full.getByRole("button", { name: activeCell, exact: true })).toBeDisabled();
      await expect(full.getByRole("button", { name: activeCell, exact: true })).toHaveAttribute("aria-pressed", "true");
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
