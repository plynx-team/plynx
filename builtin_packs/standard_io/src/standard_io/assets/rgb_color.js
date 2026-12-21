"use strict";

(function () {
  var root = document.querySelector("[data-testid='rgb-widget-root']");
  var swatch = document.querySelector("[data-testid='color-swatch']");
  var hexNode = document.querySelector("[data-testid='color-hex']");
  var ctxNode = document.querySelector("[data-testid='color-context']");
  var pulseBtn = document.querySelector("[data-testid='toggle-preview-pulse']");
  var referenceImage = document.querySelector(".color-reference");
  var numberInputs = Array.prototype.slice.call(document.querySelectorAll("[data-channel]"));
  var sliderInputs = Array.prototype.slice.call(document.querySelectorAll("[data-slider]"));

  var current = { r: 0, g: 0, b: 0 };
  var editable = false;
  var maxChannel = 255;

  function clampByte(n) {
    if (!Number.isFinite(n)) return 0;
    return Math.max(0, Math.min(255, Math.round(n)));
  }

  function formatColor(c) {
    if (
      Number.isInteger(c.r) && c.r >= 0 && c.r <= 255 &&
      Number.isInteger(c.g) && c.g >= 0 && c.g <= 255 &&
      Number.isInteger(c.b) && c.b >= 0 && c.b <= 255
    ) {
      return (
        "#" +
        c.r.toString(16).padStart(2, "0").toUpperCase() +
        c.g.toString(16).padStart(2, "0").toUpperCase() +
        c.b.toString(16).padStart(2, "0").toUpperCase()
      );
    }
    return "rgb(" + c.r + ", " + c.g + ", " + c.b + ")";
  }

  function renderVisuals() {
    if (swatch) {
      swatch.style.backgroundColor =
        "rgb(" + clampByte(current.r) + ", " + clampByte(current.g) + ", " + clampByte(current.b) + ")";
    }
    if (hexNode) {
      hexNode.textContent = formatColor(current);
    }
    numberInputs.forEach(function (input) {
      var ch = input.getAttribute("data-channel");
      var next = String(current[ch]);
      input.max = String(maxChannel);
      if (document.activeElement !== input || input.value !== next) {
        input.value = next;
      }
      input.disabled = !editable;
    });
    sliderInputs.forEach(function (slider) {
      var ch = slider.getAttribute("data-slider");
      slider.max = String(maxChannel);
      slider.value = String(clampByte(current[ch]));
      slider.disabled = !editable;
    });
  }

  function applyState(state) {
    editable = Boolean(state.editable);
    var maxCh = state.context && state.context.max_channel;
    maxChannel = Number.isInteger(maxCh) ? clampByte(maxCh) : 255;
    var v = state.value;
    if (v && typeof v === "object") {
      current = {
        r: typeof v.r === "number" ? v.r : 0,
        g: typeof v.g === "number" ? v.g : 0,
        b: typeof v.b === "number" ? v.b : 0,
      };
    }
    if (root) {
      root.setAttribute("data-editable", String(editable));
      root.setAttribute("data-has-value", String(Boolean(state.has_value)));
    }
    if (ctxNode) {
      ctxNode.textContent = typeof maxCh === "number" ? "Max channel: " + maxCh : "";
    }
    if (referenceImage) {
      var reference = state.artifacts.reference;
      var url = reference && reference.url;
      referenceImage.hidden = !url;
      if (url && referenceImage.getAttribute("src") !== url) {
        referenceImage.src = url;
      } else if (!url) {
        referenceImage.removeAttribute("src");
      }
    }
    renderVisuals();
  }

  function emitChannelChange(channel, value) {
    if (!editable || !Number.isFinite(value)) return;
    var next = { r: current.r, g: current.g, b: current.b };
    next[channel] = value;
    current = {
      r: Math.min(maxChannel, clampByte(next.r)),
      g: Math.min(maxChannel, clampByte(next.g)),
      b: Math.min(maxChannel, clampByte(next.b)),
    };
    renderVisuals();
    window.plynxWidget.setDraft({ r: current.r, g: current.g, b: current.b });
  }

  numberInputs.forEach(function (input) {
    input.addEventListener("input", function (event) {
      emitChannelChange(input.getAttribute("data-channel"), event.target.valueAsNumber);
    });
    input.addEventListener("blur", function () {
      input.value = String(current[input.getAttribute("data-channel")]);
    });
  });

  sliderInputs.forEach(function (slider) {
    slider.addEventListener("input", function (event) {
      emitChannelChange(slider.getAttribute("data-slider"), event.target.valueAsNumber);
    });
  });

  if (pulseBtn && root) {
    pulseBtn.addEventListener("click", function () {
      var next = root.getAttribute("data-preview-pulse") !== "true";
      root.setAttribute("data-preview-pulse", String(next));
    });
  }

  window.plynxWidget.onInit(applyState);
  window.plynxWidget.onUpdate(applyState);
  if (referenceImage) {
    window.plynxWidget.onTeardown(function () {
      referenceImage.removeAttribute("src");
    });
  }
})();
