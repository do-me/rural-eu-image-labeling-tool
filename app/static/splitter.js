// Draggable panel splitters with pointer capture, keyboard support, double-click reset, and persistence

import { storageGet, storageSet } from "/static/theme.js";

export function initVerticalSplitter(containerEl, handleEl, options = {}) {
  if (!containerEl || !handleEl) return;
  const {
    storageKey = "rl_split_ratio",
    cssVar = "--left-pane-pct",
    defaultPct = 42,
    minPct = 24,
    maxPct = 68,
  } = options;

  let currentPct = defaultPct;
  const saved = Number.parseFloat(storageGet(localStorage, storageKey) || "");
  if (Number.isFinite(saved) && saved >= minPct && saved <= maxPct) {
    currentPct = saved;
  }

  function applyPct(pct, persist = false) {
    currentPct = Math.max(minPct, Math.min(maxPct, pct));
    containerEl.style.setProperty(cssVar, `${currentPct.toFixed(2)}%`);
    handleEl.setAttribute("aria-valuenow", String(Math.round(currentPct)));
    handleEl.setAttribute("aria-valuemin", String(minPct));
    handleEl.setAttribute("aria-valuemax", String(maxPct));
    if (persist) storageSet(localStorage, storageKey, currentPct.toFixed(2));
  }

  applyPct(currentPct, false);

  let dragging = false;
  let activePointerId = null;

  handleEl.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    dragging = true;
    activePointerId = e.pointerId;
    handleEl.classList.add("is-dragging");
    document.body.classList.add("is-resizing-col");
    try {
      handleEl.setPointerCapture(e.pointerId);
    } catch {
      // Ignore synthetic pointer events
    }
    e.preventDefault();
  });

  handleEl.addEventListener("pointermove", (e) => {
    if (!dragging || e.pointerId !== activePointerId) return;
    const rect = containerEl.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = ((e.clientX - rect.left) / rect.width) * 100;
    applyPct(pct, false);
  });

  const endDrag = (e) => {
    if (!dragging || e.pointerId !== activePointerId) return;
    dragging = false;
    activePointerId = null;
    handleEl.classList.remove("is-dragging");
    document.body.classList.remove("is-resizing-col");
    applyPct(currentPct, true);
  };

  handleEl.addEventListener("pointerup", endDrag);
  handleEl.addEventListener("pointercancel", endDrag);
  handleEl.addEventListener("lostpointercapture", endDrag);

  handleEl.addEventListener("dblclick", () => applyPct(defaultPct, true));

  handleEl.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      applyPct(currentPct - 2, true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      applyPct(currentPct + 2, true);
    } else if (e.key === "Home") {
      e.preventDefault();
      applyPct(defaultPct, true);
    }
  });
}
