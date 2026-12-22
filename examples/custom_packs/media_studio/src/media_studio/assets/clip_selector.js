(function () {
  "use strict";

  var bridge = window.plynxWidget;
  if (!bridge) return;

  var root = document.getElementById("clip-root");
  if (!root) return;

  var viewMode = root.getAttribute("data-view") || "full";

  function formatMs(ms) {
    var safe = Math.max(0, Math.round(Number(ms) || 0));
    var totalSeconds = Math.floor(safe / 1000);
    var minutes = Math.floor(totalSeconds / 60);
    var seconds = totalSeconds % 60;
    var millis = safe % 1000;
    var mm = String(minutes).padStart(2, "0");
    var ss = String(seconds).padStart(2, "0");
    var mmm = String(millis).padStart(3, "0");
    return mm + ":" + ss + "." + mmm;
  }

  function readClipFromState(state, durationMs) {
    var candidate = state && state.value && typeof state.value === "object" ? state.value : null;
    var fallbackEnd = durationMs > 0 ? durationMs : 1000;
    if (!candidate) {
      return { start_ms: 0, end_ms: fallbackEnd };
    }
    var rawStart = Number(candidate.start_ms);
    var rawEnd = Number(candidate.end_ms);
    var s = Number.isFinite(rawStart) ? Math.trunc(rawStart) : 0;
    var e = Number.isFinite(rawEnd) ? Math.trunc(rawEnd) : fallbackEnd;
    return { start_ms: s, end_ms: e };
  }

  function readDurationMs(state, clip) {
    var ctx = state && state.context ? state.context : {};
    var raw = Number(ctx.duration_ms);
    if (Number.isFinite(raw) && raw > 0) {
      return Math.trunc(raw);
    }
    return Math.max(1000, clip.end_ms, clip.start_ms + 1);
  }

  function previewOffset(durationSeconds, leadInMs, originMs, durationMs) {
    // Browsers can preserve container timestamps or rebase them to zero.
    var delta = durationSeconds * 1000 - durationMs;
    return leadInMs + (originMs > 0 && Math.abs(delta - originMs) < Math.abs(delta) ? originMs : 0);
  }

  if (viewMode === "mini") {
    var miniPoster = document.getElementById("clip-mini-poster");
    var miniVideo = document.getElementById("clip-mini-video");
    var miniVideoUrl = "";
    var miniStartMs = 0;
    var miniContext = {};
    var miniVideoRenewed = false;

    function seekMiniFrame() {
      if (!miniVideoUrl || miniVideo.readyState < 1) return;
      var offset = previewOffset(
        miniVideo.duration,
        Number(miniContext.preview_offset_ms) || 0,
        Number(miniContext.preview_origin_ms) || 0,
        Number(miniContext.preview_duration_ms) || 0
      );
      var target = Math.max(0, Math.min(
        Math.max(0, miniVideo.duration - 0.001), (miniStartMs + offset) / 1000
      ));
      if (Number.isFinite(target) && Math.abs(miniVideo.currentTime - target) >= 0.0005) {
        miniVideo.hidden = true;
        miniVideo.currentTime = target;
      }
    }

    function showMiniFrame() {
      if (!miniVideoUrl || miniVideo.seeking || miniVideo.readyState < 2) return;
      miniVideoRenewed = false;
      miniVideo.hidden = false;
    }

    miniVideo.addEventListener("loadedmetadata", seekMiniFrame);
    miniVideo.addEventListener("loadeddata", showMiniFrame);
    miniVideo.addEventListener("seeked", showMiniFrame);
    miniVideo.addEventListener("error", function () {
      miniVideo.hidden = true;
      if (miniVideoUrl && !miniVideoRenewed && typeof bridge.renewArtifacts === "function") {
        miniVideoRenewed = true;
        bridge.renewArtifacts();
      }
    });

    var miniRange = document.getElementById("clip-mini-range");
    var miniDuration = document.getElementById("clip-mini-duration");
    var miniBadge = document.getElementById("clip-mini-badge");
    var miniFill = document.getElementById("clip-mini-fill");
    var currentPosterUrl = "";
    var miniRenewalRequested = false;

    if (miniPoster) {
      miniPoster.addEventListener("error", function () {
        if (!miniRenewalRequested && typeof bridge.renewArtifacts === "function") {
          miniRenewalRequested = true;
          bridge.renewArtifacts();
        }
      });
    }

    function renderMini(state) {
      var clip = readClipFromState(state, 0);
      var durationMs = readDurationMs(state, clip);
      clip = readClipFromState(state, durationMs);
      var spanMs = Math.max(0, clip.end_ms - clip.start_ms);
      if (miniRange) {
        miniRange.textContent = formatMs(clip.start_ms) + " – " + formatMs(clip.end_ms);
      }
      if (miniDuration) {
        miniDuration.textContent = "(" + (spanMs / 1000).toFixed(3) + " s)";
      }
      if (miniBadge) {
        miniBadge.hidden = Boolean(state.has_value) || !state.has_default;
      }
      if (miniFill && durationMs > 0) {
        var leftPct = Math.max(0, Math.min(100, (clip.start_ms / durationMs) * 100));
        var widthPct = Math.max(1, Math.min(100 - leftPct, (spanMs / durationMs) * 100));
        miniFill.style.left = leftPct.toFixed(2) + "%";
        miniFill.style.width = widthPct.toFixed(2) + "%";
      }
      var posterHandle = state.artifacts && state.artifacts.poster;
      var nextPosterUrl = posterHandle && typeof posterHandle.url === "string" ? posterHandle.url : "";
      miniStartMs = clip.start_ms;
      miniContext = state.context || {};
      var preview = state.artifacts && (state.artifacts.preview || state.artifacts.video);
      var nextVideoUrl = !nextPosterUrl && preview && typeof preview.url === "string" ? preview.url : "";
      if (nextVideoUrl !== miniVideoUrl) {
        miniVideoUrl = nextVideoUrl;
        miniVideo.hidden = true;
        if (miniVideoUrl) miniVideo.src = miniVideoUrl;
        else miniVideo.removeAttribute("src");
        miniVideo.load();
      } else if (miniVideoUrl) {
        seekMiniFrame();
      }
      if (miniPoster) {
        if (nextPosterUrl) {
          miniPoster.hidden = false;
          if (nextPosterUrl !== currentPosterUrl) {
            currentPosterUrl = nextPosterUrl;
            miniRenewalRequested = false;
            miniPoster.src = nextPosterUrl;
          }
        } else {
          miniPoster.hidden = true;
        }
      }
    }

    bridge.onInit(renderMini);
    bridge.onUpdate(renderMini);
    bridge.onTeardown(function () {
      miniVideoUrl = "";
      miniVideo.removeAttribute("src");
      miniVideo.load();
    });
    return;
  }

  // Full view state & controls
  var videoEl = document.getElementById("clip-preview-video");
  var placeholderEl = document.getElementById("clip-video-placeholder");
  var sourceNameEl = document.getElementById("clip-source-name");
  var sourceDurationEl = document.getElementById("clip-source-duration");
  var sourceOffsetEl = document.getElementById("clip-source-offset");
  var suggestionBadgeEl = document.getElementById("clip-suggestion-badge");
  var targetLabelEl = document.getElementById("preview-target-label");
  var displayedTimeEl = document.getElementById("displayed-time-ms");
  var selectionSummaryEl = document.getElementById("clip-selection-summary");
  var trackEl = document.getElementById("clip-timeline-track");
  var suggestedBandEl = document.getElementById("timeline-suggested-band");
  var selectedBandEl = document.getElementById("timeline-selected-band");
  var startHandleEl = document.getElementById("handle-start");
  var endHandleEl = document.getElementById("handle-end");
  var playheadHandleEl = document.getElementById("handle-playhead");
  var playBtnEl = document.getElementById("btn-play-selection");
  var startInputEl = document.getElementById("input-start-ms");
  var endInputEl = document.getElementById("input-end-ms");
  var proposalsEl = document.getElementById("clip-proposals");

  var editable = false;
  var durationMs = 1000;
  var startMs = 0;
  var endMs = 1000;
  var playheadMs = 0;
  var displayedMs = 0;
  var previewTarget = "start"; // "start" | "end" | "playhead" | "playing"
  var hasExplicitDraft = false;
  var defaultClip = null;

  var currentVideoUrl = "";
  var currentExpiresAt = 0;
  var previewOffsetMs = 0;
  var previewLeadInMs = 0;
  var previewOriginMs = 0;
  var previewDurationMs = 0;
  var videoReady = false;
  var playingSelection = false;
  var rafId = 0;

  // Seek coalescing state
  var seekInFlight = false;
  var queuedSeekMs = null;
  var queuedSeekRole = null;
  var lastDispatchedMs = null;
  var settledMs = null;
  var pendingPostLoadSeek = null;
  var dragUpdates = 0;
  var dispatchedSeeks = 0;
  var coalescedSeeks = 0;
  var MAX_RENEWAL_RETRIES = 2;
  var grantRenewals = 0;
  var consecutiveRenewalFailures = 0;
  var renewalPending = false;
  var lastProposalsJson = "";

  function syncAttributes() {
    root.setAttribute("data-editable", editable ? "true" : "false");
    root.setAttribute("data-start-ms", String(startMs));
    root.setAttribute("data-end-ms", String(endMs));
    root.setAttribute("data-playhead-ms", String(playheadMs));
    root.setAttribute("data-displayed-ms", String(displayedMs));
    root.setAttribute("data-drag-updates", String(dragUpdates));
    root.setAttribute("data-dispatched-seeks", String(dispatchedSeeks));
    root.setAttribute("data-coalesced-seeks", String(coalescedSeeks));
    root.setAttribute("data-seeking", seekInFlight ? "true" : "false");
    root.setAttribute("data-video-ready", videoReady ? "true" : "false");
    root.setAttribute("data-grant-renewals", String(grantRenewals));
    root.setAttribute("data-playing-selection", playingSelection ? "true" : "false");
    if (playBtnEl) playBtnEl.disabled = !videoReady;
    if (settledMs !== null) {
      root.setAttribute("data-settled-ms", String(settledMs));
    }
  }

  function mediaSecondsForTarget(targetMs, role) {
    // End of [start_ms, end_ms) is exclusive; preview the last included millisecond.
    var effectiveMs = role === "end"
      ? Math.max(Math.max(0, startMs), targetMs - 1)
      : Math.min(Math.max(0, targetMs), Math.max(0, durationMs - 1));
    var targetSec = (effectiveMs + previewOffsetMs) / 1000;
    var maxSec = videoEl && Number.isFinite(videoEl.duration) && videoEl.duration > 0
      ? Math.max(0, videoEl.duration - 0.001)
      : targetSec;
    return Math.max(0, Math.min(maxSec, targetSec));
  }

  function isGrantExpired() {
    if (!currentExpiresAt) return false;
    return Date.now() / 1000 >= currentExpiresAt - 0.1;
  }

  function requestRenewal(targetMs, role) {
    pendingPostLoadSeek = { ms: targetMs, role: role };
    if (renewalPending || typeof bridge.renewArtifacts !== "function") return;
    if (consecutiveRenewalFailures >= MAX_RENEWAL_RETRIES) {
      if (placeholderEl) {
        placeholderEl.hidden = false;
        placeholderEl.textContent = "Preview unavailable. Enter clip times below.";
      }
      if (videoEl) videoEl.hidden = true;
      return;
    }
    consecutiveRenewalFailures += 1;
    renewalPending = true;
    grantRenewals += 1;
    syncAttributes();
    bridge.renewArtifacts();
  }

  function dispatchSeekNow(targetMs, role) {
    if (!videoEl || !videoReady) {
      pendingPostLoadSeek = { ms: targetMs, role: role };
      return;
    }
    if (isGrantExpired()) {
      requestRenewal(targetMs, role);
      return;
    }
    var sec = mediaSecondsForTarget(targetMs, role);
    lastDispatchedMs = targetMs;
    if (Math.abs(videoEl.currentTime - sec) < 0.0005 && !videoEl.seeking) {
      seekInFlight = false;
      settledMs = targetMs;
      syncAttributes();
      return;
    }
    seekInFlight = true;
    dispatchedSeeks += 1;
    syncAttributes();
    try {
      videoEl.currentTime = sec;
    } catch (_err) {
      seekInFlight = false;
      syncAttributes();
    }
  }

  function requestCoalescedSeek(targetMs, role, settle) {
    displayedMs = targetMs;
    updateReadoutDom();
    if (!videoEl || !currentVideoUrl) {
      syncAttributes();
      return;
    }
    if (isGrantExpired()) {
      requestRenewal(targetMs, role);
      return;
    }
    if (!videoReady) {
      pendingPostLoadSeek = { ms: targetMs, role: role };
      syncAttributes();
      return;
    }
    if (seekInFlight) {
      if (!settle) {
        coalescedSeeks += 1;
      }
      queuedSeekMs = targetMs;
      queuedSeekRole = role;
      syncAttributes();
      return;
    }
    if (settle && lastDispatchedMs === targetMs && settledMs === targetMs) {
      syncAttributes();
      return;
    }
    dispatchSeekNow(targetMs, role);
  }

  function stopSelectionPlayback() {
    if (rafId) {
      window.cancelAnimationFrame(rafId);
      rafId = 0;
    }
    if (playingSelection) {
      playingSelection = false;
      if (videoEl && !videoEl.paused) {
        videoEl.pause();
      }
      if (playBtnEl) {
        playBtnEl.textContent = "Play selection";
      }
      syncAttributes();
    }
  }

  function tickPlayback() {
    if (!playingSelection || !videoEl) return;
    var curMs = Math.round(videoEl.currentTime * 1000 - previewOffsetMs);
    if (curMs >= endMs || videoEl.ended) {
      videoEl.pause();
      playingSelection = false;
      rafId = 0;
      playheadMs = endMs;
      previewTarget = "end";
      if (playBtnEl) {
        playBtnEl.textContent = "Play selection";
      }
      requestCoalescedSeek(endMs, "end", true);
      updateTimelineDom();
      return;
    }
    playheadMs = Math.max(startMs, Math.min(endMs, curMs));
    displayedMs = playheadMs;
    updateReadoutDom();
    updateTimelineDom();
    rafId = window.requestAnimationFrame(tickPlayback);
  }

  function updateReadoutDom() {
    var labels = {
      start: "Start boundary",
      end: "End boundary",
      playhead: "Playhead",
      playing: "Playing selection",
    };
    if (targetLabelEl) {
      targetLabelEl.textContent = labels[previewTarget] || "Preview";
    }
    if (displayedTimeEl) {
      displayedTimeEl.textContent = formatMs(displayedMs) + " (" + displayedMs + " ms)";
    }
    if (selectionSummaryEl) {
      var span = endMs - startMs;
      selectionSummaryEl.textContent =
        "[" + startMs + ", " + endMs + ") ms · " + (span / 1000).toFixed(3) + " s";
    }
  }

  function clampPct(ms) {
    if (durationMs <= 0) return 0;
    return Math.max(0, Math.min(100, (ms / durationMs) * 100));
  }

  function updateTimelineDom() {
    var startPct = clampPct(startMs);
    var endPct = clampPct(endMs);
    var playheadPct = clampPct(playheadMs);

    if (selectedBandEl) {
      selectedBandEl.style.left = startPct.toFixed(3) + "%";
      selectedBandEl.style.width = Math.max(0, endPct - startPct).toFixed(3) + "%";
    }
    if (suggestedBandEl) {
      if (defaultClip && Number.isFinite(defaultClip.start_ms) && Number.isFinite(defaultClip.end_ms)) {
        var sLeft = clampPct(defaultClip.start_ms);
        var sRight = clampPct(defaultClip.end_ms);
        suggestedBandEl.hidden = false;
        suggestedBandEl.style.left = sLeft.toFixed(3) + "%";
        suggestedBandEl.style.width = Math.max(0, sRight - sLeft).toFixed(3) + "%";
      } else {
        suggestedBandEl.hidden = true;
      }
    }
    if (startHandleEl) {
      startHandleEl.style.left = startPct.toFixed(3) + "%";
      startHandleEl.disabled = !editable;
      startHandleEl.setAttribute("aria-valuemax", String(durationMs));
      startHandleEl.setAttribute("aria-valuenow", String(startMs));
    }
    if (endHandleEl) {
      endHandleEl.style.left = endPct.toFixed(3) + "%";
      endHandleEl.disabled = !editable;
      endHandleEl.setAttribute("aria-valuemax", String(durationMs));
      endHandleEl.setAttribute("aria-valuenow", String(endMs));
    }
    if (playheadHandleEl) {
      playheadHandleEl.style.left = playheadPct.toFixed(3) + "%";
      playheadHandleEl.setAttribute("aria-valuemax", String(durationMs));
      playheadHandleEl.setAttribute("aria-valuenow", String(playheadMs));
    }
    if (startInputEl && document.activeElement !== startInputEl) {
      startInputEl.value = String(startMs);
    }
    if (endInputEl && document.activeElement !== endInputEl) {
      endInputEl.value = String(endMs);
    }
    if (startInputEl) startInputEl.disabled = !editable;
    if (endInputEl) endInputEl.disabled = !editable;
    if (suggestionBadgeEl) {
      suggestionBadgeEl.hidden = !editable || hasExplicitDraft || !defaultClip;
    }
    syncAttributes();
  }

  function emitDraft(nextStart, nextEnd) {
    if (!editable) return;
    hasExplicitDraft = true;
    bridge.setDraft({ start_ms: nextStart, end_ms: nextEnd });
  }

  function renderProposals(proposals) {
    if (!proposalsEl) return;
    var serialized = JSON.stringify({ editable: editable, items: proposals || [] });
    if (serialized === lastProposalsJson) return;
    lastProposalsJson = serialized;
    proposalsEl.innerHTML = "";
    if (!Array.isArray(proposals)) return;
    proposals.forEach(function (item, idx) {
      if (!item || typeof item !== "object" || !item.clip) return;
      var s = Math.trunc(Number(item.clip.start_ms));
      var e = Math.trunc(Number(item.clip.end_ms));
      if (!Number.isFinite(s) || !Number.isFinite(e)) return;
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "clip-proposal-chip";
      btn.setAttribute("data-testid", "proposal-chip-" + idx);
      btn.disabled = !editable;
      btn.textContent = String(item.label || ("Clip " + (idx + 1)));
      btn.addEventListener("click", function () {
        if (!editable) return;
        stopSelectionPlayback();
        startMs = s;
        endMs = e;
        playheadMs = s;
        previewTarget = "start";
        emitDraft(startMs, endMs);
        updateTimelineDom();
        requestCoalescedSeek(startMs, "start", true);
      });
      proposalsEl.appendChild(btn);
    });
  }

  function pointerToMs(clientX) {
    if (!trackEl) return 0;
    var rect = trackEl.getBoundingClientRect();
    if (!rect || rect.width <= 0) return 0;
    var ratio = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    return Math.round(ratio * durationMs);
  }

  function bindDragHandle(el, kind) {
    if (!el) return;
    var dragging = false;
    var activePointerId = null;

    function onWindowMove(ev) {
      if (!dragging) return;
      ev.preventDefault();
      applyPointerMove(ev.clientX, false);
    }

    function finishDrag(ev) {
      if (!dragging) return;
      dragging = false;
      window.removeEventListener("pointermove", onWindowMove);
      window.removeEventListener("pointerup", finishDrag);
      window.removeEventListener("pointercancel", finishDrag);
      try {
        var pid = ev && ev.pointerId != null ? ev.pointerId : activePointerId;
        if (pid != null && el.hasPointerCapture && el.hasPointerCapture(pid)) {
          el.releasePointerCapture(pid);
        }
      } catch (_err) {
        // Ignore release errors
      }
      activePointerId = null;
      var finalMs = kind === "start" ? startMs : kind === "end" ? endMs : playheadMs;
      requestCoalescedSeek(finalMs, kind, true);
    }

    el.addEventListener("pointerdown", function (ev) {
      if (ev.button !== 0) return;
      if ((kind === "start" || kind === "end") && !editable) return;
      ev.preventDefault();
      ev.stopPropagation();
      stopSelectionPlayback();
      dragging = true;
      activePointerId = ev.pointerId;
      window.addEventListener("pointermove", onWindowMove);
      window.addEventListener("pointerup", finishDrag);
      window.addEventListener("pointercancel", finishDrag);
      try {
        el.setPointerCapture(ev.pointerId);
      } catch (_err) {
        // Synthetic pointer events may not have an active pointerId
      }
      el.focus();
      applyPointerMove(ev.clientX, false);
    });

    el.addEventListener("keydown", function (ev) {
      if ((kind === "start" || kind === "end") && !editable) return;
      var step = ev.shiftKey ? 100 : 10;
      var delta = 0;
      if (ev.key === "ArrowLeft") delta = -step;
      else if (ev.key === "ArrowRight") delta = step;
      else if (ev.key === "Home") delta = -durationMs;
      else if (ev.key === "End") delta = durationMs;
      else return;
      ev.preventDefault();
      stopSelectionPlayback();
      var base = kind === "start" ? startMs : kind === "end" ? endMs : playheadMs;
      applyTargetMs(base + delta, true);
    });

    function applyPointerMove(clientX, settle) {
      applyTargetMs(pointerToMs(clientX), settle);
    }

    function applyTargetMs(rawMs, settle) {
      dragUpdates += 1;
      if (kind === "start") {
        var nextStart = Math.max(0, Math.min(rawMs, Math.max(0, endMs - 1)));
        startMs = nextStart;
        previewTarget = "start";
        emitDraft(startMs, endMs);
        updateTimelineDom();
        requestCoalescedSeek(startMs, "start", settle);
      } else if (kind === "end") {
        var nextEnd = Math.min(durationMs, Math.max(rawMs, Math.min(durationMs, startMs + 1)));
        endMs = nextEnd;
        previewTarget = "end";
        emitDraft(startMs, endMs);
        updateTimelineDom();
        requestCoalescedSeek(endMs, "end", settle);
      } else {
        var nextHead = Math.max(0, Math.min(durationMs, rawMs));
        playheadMs = nextHead;
        previewTarget = "playhead";
        updateTimelineDom();
        requestCoalescedSeek(playheadMs, "playhead", settle);
      }
    }
  }

  bindDragHandle(startHandleEl, "start");
  bindDragHandle(endHandleEl, "end");
  bindDragHandle(playheadHandleEl, "playhead");

  if (trackEl) {
    trackEl.addEventListener("pointerdown", function (ev) {
      if (ev.target === startHandleEl || ev.target === endHandleEl || ev.target === playheadHandleEl) {
        return;
      }
      if (ev.button !== 0) return;
      stopSelectionPlayback();
      playheadMs = Math.max(0, Math.min(durationMs, pointerToMs(ev.clientX)));
      previewTarget = "playhead";
      updateTimelineDom();
      requestCoalescedSeek(playheadMs, "playhead", true);
    });
  }

  if (startInputEl) {
    startInputEl.addEventListener("input", function () {
      if (!editable) return;
      stopSelectionPlayback();
      var parsed = Math.trunc(startInputEl.valueAsNumber);
      if (!Number.isFinite(parsed)) return;
      startMs = parsed;
      previewTarget = "start";
      emitDraft(startMs, endMs);
      updateTimelineDom();
      if (startMs >= 0 && startMs < durationMs) {
        requestCoalescedSeek(startMs, "start", true);
      }
    });
    startInputEl.addEventListener("blur", function () {
      startInputEl.value = String(startMs);
    });
  }

  if (endInputEl) {
    endInputEl.addEventListener("input", function () {
      if (!editable) return;
      stopSelectionPlayback();
      var parsed = Math.trunc(endInputEl.valueAsNumber);
      if (!Number.isFinite(parsed)) return;
      endMs = parsed;
      previewTarget = "end";
      emitDraft(startMs, endMs);
      updateTimelineDom();
      if (endMs > 0 && endMs <= durationMs) {
        requestCoalescedSeek(endMs, "end", true);
      }
    });
    endInputEl.addEventListener("blur", function () {
      endInputEl.value = String(endMs);
    });
  }

  if (playBtnEl) {
    playBtnEl.addEventListener("click", function () {
      if (!videoEl || !currentVideoUrl || !videoReady) return;
      if (playingSelection) {
        stopSelectionPlayback();
        return;
      }
      if (isGrantExpired()) {
        requestRenewal(startMs, "start");
        return;
      }
      playheadMs = startMs;
      displayedMs = startMs;
      queuedSeekMs = null;
      queuedSeekRole = null;
      seekInFlight = false;
      previewTarget = "playing";
      playingSelection = true;
      playBtnEl.textContent = "Pause";
      updateReadoutDom();
      updateTimelineDom();
      videoEl.currentTime = mediaSecondsForTarget(startMs, "start");
      var playPromise = videoEl.play();
      if (playPromise && typeof playPromise.catch === "function") {
        playPromise.catch(function () {
          stopSelectionPlayback();
          if (isGrantExpired()) {
            requestRenewal(startMs, "start");
          }
        });
      }
      rafId = window.requestAnimationFrame(tickPlayback);
    });
  }

  if (videoEl) {
    videoEl.addEventListener("loadedmetadata", function () {
      previewOffsetMs = previewOffset(
        videoEl.duration, previewLeadInMs, previewOriginMs, previewDurationMs
      );
      videoReady = true;
      renewalPending = false;
      consecutiveRenewalFailures = 0;
      if (placeholderEl) placeholderEl.hidden = true;
      videoEl.hidden = false;
      syncAttributes();
      var target = pendingPostLoadSeek || { ms: startMs, role: "start" };
      pendingPostLoadSeek = null;
      dispatchSeekNow(target.ms, target.role);
    });

    videoEl.addEventListener("seeked", function () {
      seekInFlight = false;
      if (queuedSeekMs !== null) {
        var nextMs = queuedSeekMs;
        var nextRole = queuedSeekRole || "start";
        queuedSeekMs = null;
        queuedSeekRole = null;
        dispatchSeekNow(nextMs, nextRole);
        return;
      }
      settledMs = lastDispatchedMs;
      syncAttributes();
    });

    videoEl.addEventListener("error", function () {
      stopSelectionPlayback();
      seekInFlight = false;
      videoReady = false;
      videoEl.hidden = true;
      if (placeholderEl) {
        placeholderEl.hidden = false;
        placeholderEl.textContent = "This browser could not play the source video. Enter clip times below.";
      }
      syncAttributes();
      var resumeMs = queuedSeekMs !== null ? queuedSeekMs : displayedMs;
      var resumeRole = previewTarget === "end" ? "end" : "start";
      requestRenewal(resumeMs, resumeRole);
    });
  }

  function applyState(state, isInit) {
    editable = Boolean(state.editable);
    var incomingClip = readClipFromState(state, durationMs);
    durationMs = readDurationMs(state, incomingClip);
    incomingClip = readClipFromState(state, durationMs);
    defaultClip =
      state.has_default && state.default_value && typeof state.default_value === "object"
        ? {
            start_ms: Math.trunc(Number(state.default_value.start_ms) || 0),
            end_ms: Math.trunc(Number(state.default_value.end_ms) || durationMs),
          }
        : null;

    if (isInit || state.has_value !== hasExplicitDraft || (incomingClip.start_ms !== startMs || incomingClip.end_ms !== endMs)) {
      startMs = incomingClip.start_ms;
      endMs = incomingClip.end_ms;
      hasExplicitDraft = Boolean(state.has_value);
      if (isInit) {
        playheadMs = startMs;
        displayedMs = startMs;
        previewTarget = "start";
      }
    }

    var ctx = state.context || {};
    previewLeadInMs = Number(ctx.preview_offset_ms) || 0;
    previewOriginMs = Number(ctx.preview_origin_ms) || 0;
    previewDurationMs = Number(ctx.preview_duration_ms) || 0;
    var previewArtifact = state.artifacts && (state.artifacts.preview || state.artifacts.video);
    var filename =
      (typeof ctx.source_filename === "string" && ctx.source_filename) ||
      (previewArtifact && previewArtifact.filename) ||
      "Video clip";
    if (sourceNameEl) sourceNameEl.textContent = filename;
    if (sourceDurationEl) {
      sourceDurationEl.textContent = "Duration " + formatMs(durationMs) + " (" + durationMs + " ms)";
    }
    if (sourceOffsetEl) {
      var offsetMs = Number(ctx.source_offset_ms);
      if (Number.isFinite(offsetMs) && offsetMs !== 0) {
        var sign = offsetMs > 0 ? "+" : "";
        sourceOffsetEl.hidden = false;
        sourceOffsetEl.textContent = "Source offset " + sign + Math.round(offsetMs) + " ms → aligned to 0 ms";
      } else {
        sourceOffsetEl.hidden = true;
      }
    }

    renderProposals(ctx.proposals);
    updateReadoutDom();
    updateTimelineDom();

    var nextUrl = previewArtifact && typeof previewArtifact.url === "string" ? previewArtifact.url : "";
    var nextExpires =
      previewArtifact && typeof previewArtifact.expires_at === "number"
        ? previewArtifact.expires_at
        : 0;
    currentExpiresAt = nextExpires;

    if (videoEl) {
      if (nextUrl && nextUrl !== currentVideoUrl) {
        var preserveTarget = pendingPostLoadSeek || {
          ms: isInit ? startMs : displayedMs,
          role: previewTarget === "end" ? "end" : previewTarget === "playhead" ? "playhead" : "start",
        };
        currentVideoUrl = nextUrl;
        videoReady = false;
        seekInFlight = false;
        renewalPending = false;
        pendingPostLoadSeek = preserveTarget;
        if (placeholderEl) placeholderEl.hidden = true;
        videoEl.hidden = false;
        videoEl.src = nextUrl;
        videoEl.load();
      } else if (!nextUrl) {
        stopSelectionPlayback();
        currentVideoUrl = "";
        videoReady = false;
        renewalPending = false;
        videoEl.hidden = true;
        if (placeholderEl) {
          placeholderEl.hidden = false;
          placeholderEl.textContent = "Preview unavailable. Enter clip times below.";
        }
      }
    }
    syncAttributes();
  }

  bridge.onInit(function (state) {
    applyState(state, true);
  });

  bridge.onUpdate(function (state) {
    applyState(state, false);
  });

  bridge.onTeardown(function () {
    stopSelectionPlayback();
    if (videoEl) {
      videoEl.removeAttribute("src");
      videoEl.load();
    }
  });
})();
