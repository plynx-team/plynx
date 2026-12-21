/* global plynxWidget */

const root = document.querySelector("#sequencer");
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

const cellLabels = { rest: "Rest", hit: "Hit", ghost: "Ghost", accent: "Accent", hold: "Hold" };
const cellMarks = { rest: "·", hit: "●", ghost: "○", accent: "◆", hold: "–" };

function instrumentKind(id) {
  return "drum_pitch" in context.instruments[id] ? "drum" : "bass";
}

function publish() {
  lastValue = JSON.stringify(pattern);
  plynxWidget.setDraft(pattern);
}

function syncRow(row, track) {
  const label = context.instruments[track.instrument_id].label;
  row.querySelectorAll(".cell").forEach((control, step) => {
    const cell = track.cells[step];
    const slot = `${label}, step ${step + 1}`;
    control.dataset.active = String(cell !== "rest");
    control.dataset.cell = cell;
    if (control instanceof HTMLSelectElement) {
      control.value = cell;
      control.setAttribute("aria-label", slot);
      const hold = control.querySelector('option[value="hold"]');
      if (hold) hold.disabled = step === 0 || track.cells[step - 1] === "rest";
    } else {
      const name = `${slot}: ${cellLabels[cell] ?? cell}`;
      control.setAttribute("aria-label", name);
      control.title = name;
      control.setAttribute("aria-pressed", String(cell !== "rest"));
      control.textContent = cellMarks[cell] ?? cell;
    }
  });
}

function appendTrack(body, track, rowIndex) {
  const id = track.instrument_id;
  const label = context.instruments[id].label;
  const kind = instrumentKind(id);
  const row = body.insertRow();
  const heading = document.createElement("th");
  heading.scope = "row";
  heading.textContent = label;
  row.append(heading);
  if (full && editable) {
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Remove";
    remove.setAttribute("aria-label", `Remove ${label}`);
    row.insertCell().append(remove);
    remove.addEventListener("click", () => {
      pattern.tracks.splice(rowIndex, 1);
      render();
      instrumentInput.value = id;
      addButton.focus();
      publish();
    });
  }
  for (let step = 0; step < pattern.steps; step++) {
    const change = (cell) => {
      track.cells[step] = cell;
      if (cell === "rest") {
        for (let next = step + 1; track.cells[next] === "hold"; next++) {
          track.cells[next] = "rest";
        }
      }
      syncRow(row, track);
      publish();
    };
    let control;
    if (full && editable) {
      control = document.createElement("select");
      const choices = kind === "drum" ? context.drum_velocities : context.bass_pitches;
      for (const cell of Object.keys(choices)) {
        control.add(new Option(cellLabels[cell] ?? cell, cell));
      }
      control.addEventListener("change", () => change(control.value));
    } else {
      control = document.createElement("button");
      control.type = "button";
      control.disabled = !editable;
      control.addEventListener("click", () => {
        change(track.cells[step] === "rest" ? context.toggle[kind] : "rest");
      });
    }
    control.className = "cell";
    row.insertCell().append(control);
  }
  syncRow(row, track);
}

function render() {
  root.dataset.view = full ? "full" : "mini";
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
    header.append(document.createElement("td"));
    if (editable) header.append(document.createElement("td"));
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
    track.cells = Array.from({ length: pattern.steps }, (_, step) => track.cells[step] ?? "rest");
  }
  render();
  publish();
});

addButton.addEventListener("click", () => {
  const instrumentId = instrumentInput.value;
  if (!instrumentId) return;
  pattern.tracks.push({
    instrument_id: instrumentId,
    cells: Array(pattern.steps).fill("rest"),
  });
  render();
  publish();
});

function receive(state) {
  const value = state.has_value ? state.value : state.default_value;
  const serialized = JSON.stringify(value);
  const hasChanged = serialized !== lastValue || state.editable !== editable ||
    (state.view === "full") !== full || JSON.stringify(state.context) !== JSON.stringify(context);
  if (!hasChanged) return;
  pattern = value ?? { steps: state.context.min_steps, tracks: [] };
  context = state.context;
  editable = state.editable;
  full = state.view === "full";
  lastValue = serialized;
  render();
}

plynxWidget.onInit(receive);
plynxWidget.onUpdate(receive);
