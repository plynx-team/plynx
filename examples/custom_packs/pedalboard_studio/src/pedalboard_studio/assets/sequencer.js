/* global plynxWidget */

const root = document.querySelector("#pattern-editor");
const controls = document.querySelector("#pattern-controls");
const stepsInput = document.querySelector("#steps");
const instrumentInput = document.querySelector("#instrument");
const addButton = document.querySelector("#add-track");
const table = document.querySelector("#pattern");
const empty = document.querySelector("#empty");
let pattern;
let context;
let editable;
let full;
let lastValue;

function publish() {
  lastValue = JSON.stringify(pattern);
  plynxWidget.setDraft(pattern);
}

function appendTrack(body, track, rowIndex) {
  const id = track.instrument_id;
  const label = context.instruments[id].label;
  const row = body.insertRow();
  const heading = document.createElement("th");
  heading.scope = "row";
  const trackLabel = document.createElement("div");
  trackLabel.className = "track-label";
  const name = document.createElement("span");
  name.textContent = label;
  name.title = label;
  trackLabel.append(name);
  heading.append(trackLabel);
  row.append(heading);
  if (full && editable) {
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "remove-track";
    remove.textContent = "×";
    remove.title = `Remove ${label}`;
    remove.setAttribute("aria-label", remove.title);
    trackLabel.append(remove);
    remove.addEventListener("click", () => {
      pattern.tracks.splice(rowIndex, 1);
      render();
      instrumentInput.value = id;
      addButton.focus();
      publish();
    });
  }
  const beatSize = pattern.steps / 4;
  track.cells.forEach((active, step) => {
    const cell = document.createElement("button");
    cell.type = "button";
    cell.className = "cell";
    cell.classList.toggle("beat", step > 0 && step % beatSize === 0);
    cell.disabled = !editable;
    cell.title = `${label}, step ${step + 1}`;
    cell.setAttribute("aria-label", cell.title);
    cell.setAttribute("aria-pressed", String(active));
    cell.addEventListener("click", () => {
      track.cells[step] = !track.cells[step];
      cell.setAttribute("aria-pressed", String(track.cells[step]));
      publish();
    });
    row.insertCell().append(cell);
  });
}

function render() {
  root.dataset.view = full ? "full" : "mini";
  root.dataset.editable = String(editable);
  controls.hidden = !full || !editable;
  table.replaceChildren();
  empty.hidden = pattern.tracks.length > 0;
  if (full && editable) {
    stepsInput.min = context.min_steps;
    stepsInput.max = context.max_steps;
    stepsInput.value = pattern.steps;
    const selected = instrumentInput.value;
    const used = new Set(pattern.tracks.map((track) => track.instrument_id));
    instrumentInput.replaceChildren();
    for (const [id, instrument] of Object.entries(context.instruments)) {
      if (!used.has(id)) instrumentInput.add(new Option(instrument.label, id));
    }
    if (selected && !used.has(selected)) instrumentInput.value = selected;
    addButton.disabled = instrumentInput.disabled = !instrumentInput.options.length;
  }
  if (full && pattern.tracks.length > 0) {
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
  pattern.tracks.forEach((track, index) => appendTrack(body, track, index));
}

stepsInput.addEventListener("change", () => {
  if (!stepsInput.value || !stepsInput.validity.valid) {
    stepsInput.value = pattern.steps;
    return;
  }
  pattern.steps = stepsInput.valueAsNumber;
  for (const track of pattern.tracks) {
    track.cells = Array.from({ length: pattern.steps }, (_, step) => track.cells[step] ?? false);
  }
  render();
  publish();
});

addButton.addEventListener("click", () => {
  const instrumentId = instrumentInput.value;
  if (!instrumentId) return;
  pattern.tracks.push({
    instrument_id: instrumentId,
    cells: Array(pattern.steps).fill(false),
  });
  render();
  publish();
});

function receive(state) {
  const serialized = JSON.stringify(state.value);
  if (serialized === lastValue && state.editable === editable &&
      (state.view === "full") === full && JSON.stringify(state.context) === JSON.stringify(context)) {
    return;
  }
  pattern = state.value ?? { steps: state.context.min_steps, tracks: [] };
  context = state.context;
  editable = state.editable;
  full = state.view === "full";
  lastValue = serialized;
  render();
}

plynxWidget.onInit(receive);
plynxWidget.onUpdate(receive);
