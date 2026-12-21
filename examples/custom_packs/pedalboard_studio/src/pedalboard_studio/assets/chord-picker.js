/* global plynxWidget */

const root = document.querySelector("#chord-editor");
const slots = document.querySelector("#slots");
const keyField = document.querySelector("#key-field");
const keyInput = document.querySelector("#key");
const palette = document.querySelector("#palette");
const compactPicker = document.querySelector("#compact-picker");
const fullPicker = document.querySelector("#full-picker");
const removeButton = document.querySelector("#remove-chord");
const textEditor = document.querySelector("#text-editor");
const applyText = document.querySelector("#apply-text");
const textInput = document.querySelector("#progression-text");
const textError = document.querySelector("#text-error");
const letters = ["C", "D", "E", "F", "G", "A", "B"];
let sequence;
let context;
let full;
let editable;
let selected = null;
let lastValue;

function selectSlot(index) {
  selected = index;
  Array.from(slots.children).forEach((slot, position) => {
    slot.setAttribute("aria-pressed", String(position === (index ?? sequence.chords.length)));
  });
  const chord = sequence.chords[index] ?? "";
  compactPicker.value = Array.from(compactPicker.options).some((option) => option.value === chord) ? chord : "";
  for (const option of palette.children) {
    option.setAttribute("aria-pressed", String(option.dataset.chord === chord));
  }
  removeButton.disabled = index === null || sequence.chords.length <= 1;
}

function renderSlots() {
  slots.replaceChildren();
  sequence.chords.forEach((chord, index) => {
    const slot = document.createElement("button");
    slot.type = "button";
    slot.textContent = chord;
    slot.title = `Bar ${index + 1}: ${chord}`;
    slot.setAttribute("aria-label", slot.title);
    slot.disabled = !editable;
    slot.addEventListener("click", () => selectSlot(index));
    slots.append(slot);
  });
  if (editable) {
    const add = document.createElement("button");
    add.type = "button";
    add.textContent = "+";
    add.title = "Add chord";
    add.setAttribute("aria-label", add.title);
    add.addEventListener("click", () => selectSlot(null));
    slots.append(add);
  }
  selectSlot(selected);
}

function renderPicker() {
  compactPicker.replaceChildren(new Option("Choose chord", ""));
  compactPicker.options[0].disabled = true;
  palette.replaceChildren();
  const validKey = context.keys.includes(sequence.key);
  compactPicker.disabled = !editable || !validKey;
  if (!validKey) return;

  const minor = sequence.key.endsWith("m");
  const scale = minor ? context.minor : context.major;
  const tonic = letters.indexOf(sequence.key[0]);
  const accidental = sequence.key.includes("#") ? 1 : sequence.key.includes("b") ? -1 : 0;
  const natural = context.major.intervals;
  scale.degrees.forEach((degree, index) => {
    const pitch = natural[tonic] + accidental + scale.intervals[index];
    const position = tonic + index;
    const letter = position % letters.length;
    const difference = pitch - (natural[letter] + (position >= letters.length ? 12 : 0));
    const rootName = letters[letter] + (difference > 0 ? "#".repeat(difference) : "b".repeat(-difference));
    const suffix = degree.endsWith("°") ? "dim" : degree === degree.toLowerCase() ? "m" : "";
    const name = rootName + suffix;
    compactPicker.add(new Option(`${degree} · ${name}`, degree));
    const option = document.createElement("button");
    option.type = "button";
    option.dataset.chord = degree;
    const numeral = document.createElement("strong");
    numeral.textContent = degree;
    const chordName = document.createElement("span");
    chordName.textContent = name;
    option.append(numeral, chordName);
    option.addEventListener("click", () => chooseChord(degree));
    palette.append(option);
  });
}

function clearTextError() {
  textInput.removeAttribute("aria-invalid");
  textError.textContent = "";
}

function syncText() {
  textInput.value = sequence.chords.join(" - ");
  clearTextError();
}

function publish() {
  lastValue = JSON.stringify(sequence);
  plynxWidget.setDraft(sequence);
}

function chooseChord(chord) {
  if (selected === null) {
    sequence.chords.push(chord);
  } else {
    sequence.chords[selected] = chord;
  }
  renderSlots();
  if (selected === null) slots.scrollLeft = slots.scrollWidth;
  syncText();
  publish();
}

keyInput.addEventListener("change", () => {
  sequence.key = keyInput.value;
  renderPicker();
  selectSlot(selected);
  if (sequence.chords.length) publish();
});

compactPicker.addEventListener("change", () => chooseChord(compactPicker.value));

removeButton.addEventListener("click", () => {
  sequence.chords.splice(selected, 1);
  selected = Math.min(selected, sequence.chords.length - 1);
  renderSlots();
  if (removeButton.disabled) slots.children[selected].focus();
  syncText();
  publish();
});

textInput.addEventListener("input", clearTextError);
applyText.addEventListener("click", () => {
  const tokens = textInput.value.trim().split(new RegExp(context.separator_pattern)).filter(Boolean);
  const roman = new RegExp(context.roman_pattern);
  const named = new RegExp(context.named_pattern);
  const invalid = tokens.find((token) => !roman.test(token) && !named.test(token));
  if (invalid || !tokens.length) {
    textInput.setAttribute("aria-invalid", "true");
    textError.textContent = invalid ? `Unrecognized chord: ${invalid}` : "Enter at least one chord.";
    textInput.focus();
    return;
  }
  sequence.chords = tokens;
  selected = null;
  renderSlots();
  syncText();
  publish();
});

function receive(state) {
  const serialized = JSON.stringify(state.value);
  if (serialized === lastValue && state.editable === editable &&
      (state.view === "full") === full && JSON.stringify(state.context) === JSON.stringify(context)) {
    return;
  }
  sequence = state.value ?? { key: state.context.keys[0], chords: [] };
  context = state.context;
  editable = state.editable;
  full = state.view === "full";
  selected = null;
  lastValue = serialized;
  root.dataset.view = state.view;
  root.dataset.editable = String(editable);
  keyField.hidden = !full;
  keyInput.disabled = !editable;
  keyInput.replaceChildren(...context.keys.map((key) => new Option(key, key)));
  keyInput.value = sequence.key;
  compactPicker.hidden = full || !editable;
  fullPicker.hidden = !full || !editable;
  textEditor.hidden = !full || !editable;
  renderPicker();
  renderSlots();
  syncText();
}

plynxWidget.onInit((state) => {
  receive(state);
  plynxWidget.fitContent(root);
});
plynxWidget.onUpdate(receive);
