/* global plynxWidget */

const root = document.querySelector("#pattern-editor");
const controls = document.querySelector("#pattern-controls");
const stepsInput = document.querySelector("#steps");
const octavesInput = document.querySelector("#octaves");
const instrumentInput = document.querySelector("#instrument");
const addButton = document.querySelector("#add-track");
const table = document.querySelector("#pattern");
const empty = document.querySelector("#empty");
const pianoRoll = root.dataset.grid === "piano-roll";
const pitchNames = ["C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B"];
const pitchButtons = new Map();
let pattern;
let context;
let editable;
let full;
let lastValue;
let drag;

function publish() {
  lastValue = JSON.stringify(pattern);
  plynxWidget.setDraft(pattern);
}

function isBeatStart(step) {
  return step > 0 && step % (pattern.steps / 4) === 0;
}

function appendRow(body, label) {
  const row = body.insertRow();
  const heading = document.createElement("th");
  heading.scope = "row";
  heading.textContent = label;
  row.append(heading);
  const buttons = Array.from({ length: pattern.steps }, (_, step) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "cell";
    button.classList.toggle("beat", isBeatStart(step));
    button.disabled = !editable;
    button.title = `${label}, step ${step + 1}`;
    button.setAttribute("aria-label", button.title);
    row.insertCell().append(button);
    return button;
  });
  return { row, heading, buttons };
}

function renderDrums(body) {
  empty.hidden = pattern.tracks.length > 0;
  if (full && editable) {
    const selected = instrumentInput.value;
    const used = new Set(pattern.tracks.map((track) => track.instrument_id));
    instrumentInput.replaceChildren();
    for (const [id, instrument] of Object.entries(context.instruments)) {
      if (!used.has(id)) instrumentInput.add(new Option(instrument.label, id));
    }
    if (selected && !used.has(selected)) {
      instrumentInput.value = selected;
    }
    addButton.disabled = instrumentInput.disabled = !instrumentInput.options.length;
  }
  pattern.tracks.forEach((track, index) => {
    const id = track.instrument_id;
    const label = context.instruments[id].label;
    const { heading, buttons } = appendRow(body, label);
    const trackLabel = document.createElement("div");
    trackLabel.className = "track-label";
    const name = document.createElement("span");
    name.textContent = name.title = label;
    trackLabel.append(name);
    if (full && editable) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "remove-track";
      remove.textContent = "×";
      remove.title = `Remove ${label}`;
      remove.setAttribute("aria-label", remove.title);
      remove.addEventListener("click", () => {
        pattern.tracks.splice(index, 1);
        render();
        instrumentInput.value = id;
        addButton.focus();
        publish();
      });
      trackLabel.append(remove);
    }
    heading.replaceChildren(trackLabel);
    buttons.forEach((button, step) => {
      button.setAttribute("aria-pressed", String(track.cells[step]));
      button.addEventListener("click", () => {
        track.cells[step] = !track.cells[step];
        button.setAttribute("aria-pressed", String(track.cells[step]));
        publish();
      });
    });
  });
}

function notesOnPitch(pitch) {
  const cells = pattern.rows.find((row) => row.pitch === pitch)?.cells ?? [];
  return cells.flatMap((cell, start) => cell ? [{ pitch, start, length: Number(cell) }] : []);
}

function overlaps(first, second) {
  return first.start < second.start + second.length && second.start < first.start + first.length;
}

function paintPitch(pitch) {
  const buttons = pitchButtons.get(pitch);
  if (!buttons) return;
  const preview = drag?.preview;
  const origin = preview ? drag.origin : null;
  const destination = preview?.pitch === pitch ? preview : null;
  const notes = notesOnPitch(pitch).filter((note) =>
    !(origin?.pitch === pitch && origin.start === note.start) &&
    !(destination && overlaps(destination, note)),
  );
  if (destination) notes.push(destination);

  for (const [step, button] of buttons.entries()) {
    const note = notes.find((item) => item.start <= step && step < item.start + item.length);
    const start = note?.start === step;
    const end = note && note.start + note.length - 1 === step;
    button.setAttribute("aria-pressed", String(Boolean(note)));
    button.toggleAttribute("data-note-start", start);
    button.toggleAttribute("data-note-end", Boolean(end));
    button.toggleAttribute("data-note-preview", Boolean(note && note === destination));
    const label = button.getAttribute("aria-label");
    button.title = note?.length > 1 ? `${label} · ${note.length} steps` : label;
  }
}

function renderPitches(body) {
  octavesInput.min = context.min_octaves;
  octavesInput.max = context.max_octaves;
  octavesInput.value = pattern.octaves;
  pitchButtons.clear();
  const top = context.lowest_pitch + 12 * pattern.octaves - 1;
  for (let pitch = top; pitch >= context.lowest_pitch; pitch--) {
    const name = pitchNames[pitch % 12];
    const label = `${name}${Math.floor(pitch / 12) - 1}`;
    const { row, buttons } = appendRow(body, label);
    row.classList.toggle("sharp", name.endsWith("♯"));
    buttons.forEach((button, step) => {
      button.dataset.pitch = pitch;
      button.dataset.step = step;
    });
    pitchButtons.set(pitch, buttons);
    paintPitch(pitch);
  }
}

function render() {
  drag = null;
  root.dataset.view = full ? "full" : "mini";
  root.dataset.editable = String(editable);
  root.style.setProperty("--steps", pattern.steps);
  controls.hidden = !full || !editable;
  stepsInput.min = context.min_steps;
  stepsInput.max = context.max_steps;
  stepsInput.value = pattern.steps;
  table.replaceChildren();
  table.hidden = !pianoRoll && pattern.tracks.length === 0;
  if (full && !table.hidden) {
    const header = table.createTHead().insertRow();
    header.insertCell();
    for (let step = 0; step < pattern.steps; step++) {
      const heading = document.createElement("th");
      heading.scope = "col";
      heading.textContent = step + 1;
      heading.classList.toggle("beat", isBeatStart(step));
      header.append(heading);
    }
  }
  const body = table.createTBody();
  if (pianoRoll) renderPitches(body);
  else renderDrums(body);
}

function cellPosition(target) {
  const cell = target?.closest(".cell[data-pitch]");
  return cell ? { pitch: Number(cell.dataset.pitch), step: Number(cell.dataset.step) } : null;
}

function noteAt(position) {
  return notesOnPitch(position.pitch).find((note) =>
    note.start <= position.step && position.step < note.start + note.length,
  );
}

function replaceNote(origin, destination) {
  if (origin) {
    const source = pattern.rows.find(({ pitch }) => pitch === origin.pitch);
    source.cells[origin.start] = false;
  }
  if (destination) {
    let row = pattern.rows.find(({ pitch }) => pitch === destination.pitch);
    if (!row) {
      row = { pitch: destination.pitch, cells: Array(pattern.steps).fill(false) };
      pattern.rows.push(row);
    }
    for (const note of notesOnPitch(destination.pitch)) {
      if (overlaps(destination, note)) row.cells[note.start] = false;
    }
    row.cells[destination.start] = destination.length === 1 ? true : destination.length;
  }
  pattern.rows = pattern.rows.filter(({ cells }) => cells.some(Boolean)).sort((a, b) => a.pitch - b.pitch);
  paintPitch(origin?.pitch);
  paintPitch(destination?.pitch);
  publish();
}

function clickNote(position) {
  const note = noteAt(position);
  replaceNote(note, note ? null : { pitch: position.pitch, start: position.step, length: 1 });
}

function placement(target) {
  const { origin, anchor } = drag;
  if (origin) {
    const offset = anchor.step - origin.start;
    return {
      pitch: target.pitch,
      start: Math.max(0, Math.min(pattern.steps - origin.length, target.step - offset)),
      length: origin.length,
    };
  }
  return {
    pitch: anchor.pitch,
    start: Math.min(anchor.step, target.step),
    length: Math.abs(target.step - anchor.step) + 1,
  };
}

function clearDrag() {
  const previous = drag;
  drag = null;
  paintPitch(previous.anchor.pitch);
  paintPitch(previous.preview?.pitch);
  return previous;
}

if (pianoRoll) {
  table.addEventListener("pointerdown", (event) => {
    const anchor = cellPosition(event.target);
    if (!editable || !anchor || !event.isPrimary || event.button !== 0 || drag) return;
    drag = { pointerId: event.pointerId, anchor, origin: noteAt(anchor), moved: false, preview: null };
    event.target.focus({ preventScroll: true });
    table.setPointerCapture(event.pointerId);
  });
  table.addEventListener("pointermove", (event) => {
    if (drag?.pointerId !== event.pointerId) return;
    const target = cellPosition(document.elementFromPoint(event.clientX, event.clientY));
    const oldPreview = drag.preview;
    if (!target || target.pitch !== drag.anchor.pitch || target.step !== drag.anchor.step) drag.moved = true;
    drag.preview = drag.moved && target ? placement(target) : null;
    paintPitch(drag.anchor.pitch);
    paintPitch(oldPreview?.pitch);
    paintPitch(drag.preview?.pitch);
  });
  table.addEventListener("pointerup", (event) => {
    if (drag?.pointerId !== event.pointerId) return;
    const target = cellPosition(document.elementFromPoint(event.clientX, event.clientY));
    const destination = target ? placement(target) : null;
    const { anchor, origin, moved } = clearDrag();
    if (!target) return;
    if (moved || target.pitch !== anchor.pitch || target.step !== anchor.step) replaceNote(origin, destination);
    else clickNote(anchor);
  });
  table.addEventListener("lostpointercapture", (event) => {
    if (drag?.pointerId === event.pointerId) clearDrag();
  });
  table.addEventListener("click", (event) => {
    // Keyboard activation has no pointer events.
    const target = cellPosition(event.target);
    if (editable && event.detail === 0 && target) clickNote(target);
  });
}

stepsInput.addEventListener("change", () => {
  if (!stepsInput.value || !stepsInput.validity.valid) {
    stepsInput.value = pattern.steps;
    return;
  }
  pattern.steps = stepsInput.valueAsNumber;
  for (const row of pianoRoll ? pattern.rows : pattern.tracks) {
    row.cells = Array.from({ length: pattern.steps }, (_, step) => {
      const cell = row.cells[step] ?? false;
      if (typeof cell !== "number") return cell;
      const length = Math.min(cell, pattern.steps - step);
      return length === 1 ? true : length;
    });
  }
  if (pianoRoll) pattern.rows = pattern.rows.filter(({ cells }) => cells.some(Boolean));
  render();
  publish();
});

octavesInput?.addEventListener("change", () => {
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

addButton?.addEventListener("click", () => {
  const instrumentId = instrumentInput.value;
  if (!instrumentId) return;
  pattern.tracks.push({ instrument_id: instrumentId, cells: Array(pattern.steps).fill(false) });
  render();
  publish();
});

function receive(state) {
  const serialized = JSON.stringify(state.value);
  if (serialized === lastValue && state.editable === editable &&
      (state.view === "full") === full && JSON.stringify(state.context) === JSON.stringify(context)) {
    return;
  }
  const steps = state.context.min_steps;
  pattern = state.value ?? (pianoRoll ? { steps, octaves: 2, rows: [] } : { steps, tracks: [] });
  context = state.context;
  editable = state.editable;
  full = state.view === "full";
  lastValue = serialized;
  render();
}

plynxWidget.onInit((state) => {
  receive(state);
  plynxWidget.fitContent(root);
});
plynxWidget.onUpdate(receive);
