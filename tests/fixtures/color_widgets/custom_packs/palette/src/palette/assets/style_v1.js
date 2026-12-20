const caption = document.querySelector("#caption");
const clear = document.querySelector("button");
const audio = document.querySelector("audio");
const bridge = window.plynxWidget;
const fixture = window.styleV1Fixture = {
  startup: {
    scheme: getComputedStyle(document.documentElement).colorScheme,
    fontSize: getComputedStyle(caption).fontSize,
    gridGap: getComputedStyle(document.querySelector(".caption-grid")).gap,
  },
  state: null,
};

function applyState(state) {
  fixture.state = state;
  caption.readOnly = clear.disabled = !state.editable;
  const text = state.value?.text ?? "";
  if (caption.value !== text) caption.value = text;
}
bridge.onInit(applyState);
bridge.onUpdate(applyState);
caption.addEventListener("input", () => bridge.setDraft({ text: caption.value }));
clear.addEventListener("click", () => {
  caption.value = "";
  bridge.setDraft({ text: "" });
});

// Four seconds of PCM silence exercise native seeking with no external media.
const sampleRate = 8000;
const samples = 4 * sampleRate;
const wav = new Uint8Array(44 + samples);
const header = new DataView(wav.buffer);
wav.set(new TextEncoder().encode("RIFF"), 0);
header.setUint32(4, wav.length - 8, true);
wav.set(new TextEncoder().encode("WAVEfmt "), 8);
header.setUint32(16, 16, true);
header.setUint16(20, 1, true);
header.setUint16(22, 1, true);
header.setUint32(24, sampleRate, true);
header.setUint32(28, sampleRate, true);
header.setUint16(32, 1, true);
header.setUint16(34, 8, true);
wav.set(new TextEncoder().encode("data"), 36);
header.setUint32(40, samples, true);
wav.fill(128, 44);
const audioUrl = URL.createObjectURL(new Blob([wav], { type: "audio/wav" }));
audio.src = audioUrl;
bridge.onTeardown(() => URL.revokeObjectURL(audioUrl));
