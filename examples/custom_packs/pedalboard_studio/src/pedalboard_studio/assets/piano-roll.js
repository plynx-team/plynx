/* global plynxWidget */

const root = document.querySelector("#pattern-editor");
const controls = document.querySelector("#pattern-controls");
const stepsInput = document.querySelector("#steps");
const octavesInput = document.querySelector("#octaves");
const table = document.querySelector("#pattern");
const scroll = document.querySelector(".grid-scroll");
const pitchNames = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
let pattern;
let context;
let editable;
let full;
let lastValue;

function publish() {
  lastValue = JSON.stringify(pattern);
  plynxWidget.setDraft(pattern);
}

function appendPitch(body, pitch, cells) {
  const name = pitchNames[pitch % 12];
  const label = `${name}${Math.floor(pitch / 12) - 1}`;
  const row = body.insertRow();
  row.classList.toggle("sharp", name.endsWith("♯"));
  const heading = document.createElement("th");
  heading.scope = "row";
  heading.textContent = label;
  row.append(heading);
  const beatSize = pattern.steps / 4;
  cells.forEach((active, step) => {
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "cell";
    cell.classList.toggle("beat", step > 0 && step % beatSize === 0);
    cell.disabled = !editable;
    cell.title = `${label}, step ${step + 1}`;
    cell.setAttribute("aria-label", cell.title);
    cell.setAttribute("aria-pressed", String(active));
    cell.addEventListener("click", () => {
      cells[step] = !cells[step];
      cell.setAttribute("aria-pressed", String(cells[step]));
      const index = pattern.rows.findIndex((lane) => lane.pitch === pitch);
      if (index < 0) {
        pattern.rows.push({ pitch, cells });
        pattern.rows.sort((a, b) => a.pitch - b.pitch);
      } else if (!cells.includes(true)) {
        pattern.rows.splice(index, 1);
      }
      publish();
    });
    row.insertCell().append(cell);
  });
}

function render() {
  root.dataset.view = full ? "full" : "mini";
  root.dataset.editable = String(editable);
  controls.hidden = !full || !editable;
  stepsInput.min = context.min_steps;
  stepsInput.max = context.max_steps;
  stepsInput.value = pattern.steps;
  octavesInput.min = context.min_octaves;
  octavesInput.max = context.max_octaves;
  octavesInput.value = pattern.octaves;

  table.replaceChildren();
  if (full) {
    const header = table.createTHead().insertRow();
    header.insertCell();
    for (let step = 1; step <= pattern.steps; step++) {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = step;
      header.append(heading);
    }
  }
  const body = table.createTBody();
  const rowsByPitch = new Map(pattern.rows.map(({ pitch, cells }) => [pitch, cells]));
  const topPitch = context.lowest_pitch + 12 * pattern.octaves - 1;
  for (let pitch = topPitch; pitch >= context.lowest_pitch; pitch--) {
    appendPitch(body, pitch, rowsByPitch.get(pitch) ?? Array(pattern.steps).fill(false));
  }
}

stepsInput.addEventListener("change", () => {
  if (!stepsInput.value || !stepsInput.validity.valid) {
    stepsInput.value = pattern.steps;
    return;
  }
  pattern.steps = stepsInput.valueAsNumber;
  for (const row of pattern.rows) {
    row.cells = Array.from({ length: pattern.steps }, (_, step) => row.cells[step] ?? false);
  }
  pattern.rows = pattern.rows.filter(({ cells }) => cells.includes(true));
  render();
  publish();
});

octavesInput.addEventListener("change", () => {
  if (!octavesInput.value || !octavesInput.validity.valid) {
    octavesInput.value = pattern.octaves;
    return;
  }
  pattern.octaves = octavesInput.valueAsNumber;
  const pitchLimit = context.lowest_pitch + 12 * pattern.octaves;
  pattern.rows = pattern.rows.filter(({ pitch }) => pitch < pitchLimit);
  render();
  publish();
});

function receive(state) {
  const serialized = JSON.stringify(state.value);
  if (serialized === lastValue && state.editable === editable &&
      (state.view === "full") === full && JSON.stringify(state.context) === JSON.stringify(context)) {
    return;
  }
  const initial = pattern === undefined;
  pattern = state.value ?? { steps: state.context.min_steps, octaves: 2, rows: [] };
  context = state.context;
  editable = state.editable;
  full = state.view === "full";
  lastValue = serialized;
  render();
  if (initial) {
    const active = table.querySelector('[aria-pressed="true"]');
    if (active) {
      scroll.scrollTop = active.closest("tr").offsetTop - (table.tHead?.offsetHeight ?? 0);
    }
  }
}

plynxWidget.onInit(receive);
plynxWidget.onUpdate(receive);
