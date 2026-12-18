// Draggable panel splitters with pointer capture, keyboard support, double-click reset, and persistence

import { storageGet, storageSet } from "/static/theme.js";

function bindSplitterInteractions(containerEl, handleEl, ctrl) {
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
    ctrl.applyPct(((e.clientX - rect.left) / rect.width) * 100, false);
  });

  const endDrag = (e) => {
    if (!dragging || e.pointerId !== activePointerId) return;
    dragging = false;
    activePointerId = null;
    handleEl.classList.remove("is-dragging");
    document.body.classList.remove("is-resizing-col");
    ctrl.applyPct(ctrl.getPct(), true);
  };

  handleEl.addEventListener("pointerup", endDrag);
  handleEl.addEventListener("pointercancel", endDrag);
  handleEl.addEventListener("lostpointercapture", endDrag);
  handleEl.addEventListener("dblclick", () => ctrl.applyPct(ctrl.defaultPct, true));

  handleEl.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      ctrl.applyPct(ctrl.getPct() - 2, true);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      ctrl.applyPct(ctrl.getPct() + 2, true);
    } else if (e.key === "Home") {
      e.preventDefault();
      ctrl.applyPct(ctrl.defaultPct, true);
    }
  });
}

export function initVerticalSplitter(containerEl, handleEl, options = {}) {
  if (!containerEl || !handleEl) return;
  const {
    storageKey = "rl_split_ratio",
    cssVar = "--left-pane-pct",
    defaultPct = 42,
    minPct = 24,
    maxPct = 68,
    minRightPx = 0,
  } = options;

  let currentPct = defaultPct;
  const saved = Number.parseFloat(storageGet(localStorage, storageKey) || "");
  if (Number.isFinite(saved) && saved >= minPct && saved <= maxPct) {
    currentPct = saved;
  }

  function effectiveMaxPct() {
    if (!minRightPx) return maxPct;
    const width = containerEl.getBoundingClientRect().width;
    if (width <= 0) return maxPct;
    return Math.max(minPct, Math.min(maxPct, ((width - minRightPx) / width) * 100));
  }

  function applyPct(pct, persist = false) {
    const ceiling = effectiveMaxPct();
    currentPct = Math.max(minPct, Math.min(ceiling, pct));
    containerEl.style.setProperty(cssVar, `${currentPct.toFixed(2)}%`);
    handleEl.setAttribute("aria-valuenow", String(Math.round(currentPct)));
    handleEl.setAttribute("aria-valuemin", String(minPct));
    handleEl.setAttribute("aria-valuemax", String(Math.round(ceiling)));
    if (persist) storageSet(localStorage, storageKey, currentPct.toFixed(2));
  }

  applyPct(currentPct, false);
  bindSplitterInteractions(containerEl, handleEl, {
    defaultPct,
    getPct: () => currentPct,
    applyPct,
  });
}
