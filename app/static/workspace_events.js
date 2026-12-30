// Workspace DOM event bindings and IME-safe keyboard shortcuts

import { clearLocalDraft } from "./drafts.js";
import { tokenizeSearchQuery } from "./taxonomy_search.js";
import { setSelectedRadio } from "./taxonomy_ui.js";
import { storageSet } from "./theme.js";
import { getEnabledTabOrder } from "./workspace_nav.js";

function stepEnabledTab(state, actions, delta) {
  const order = getEnabledTabOrder(state);
  if (order.length === 0) return;
  if (state.activeTab === "all") {
    actions.selectTab(delta > 0 ? "summary" : order[order.length - 2] || "stage0");
    return;
  }
  const pos = order.indexOf(state.activeTab);
  const nextPos = pos + delta;
  if (pos >= 0 && nextPos >= 0 && nextPos < order.length) {
    actions.selectTab(order[nextPos]);
  }
}

function bindViewerAndFilterControls(state, els, actions) {
  els.openRulesBtn.addEventListener("click", () => els.rulesDialog.showModal());
  els.prevBtn.addEventListener("click", () => actions.moveImage(-1));
  els.nextBtn.addEventListener("click", () => actions.moveImage(1));

  els.statusFilter.addEventListener("change", async () => {
    if (!(await actions.confirmLeaveOrFlush())) {
      els.statusFilter.value = state.statusFilter;
      return;
    }
    actions.rebuildQueue(null);
  });
}

export function syncDisplayDensity(state, els) {
  const exCount = Math.max(0, Math.min(3, state.examplesCount));
  const cols = Math.max(1, Math.min(10, state.cardsPerRow));
  if (els.examplesCountInput && document.activeElement !== els.examplesCountInput) {
    els.examplesCountInput.value = String(exCount);
  }
  if (els.cardsPerRowInput && document.activeElement !== els.cardsPerRowInput) {
    els.cardsPerRowInput.value = String(cols);
  }
  els.annotationForm.dataset.exampleCount = String(exCount);
  els.annotationForm.classList.toggle("hide-examples", exCount === 0);
  els.annotationForm.style.setProperty("--cards-per-row", String(cols));
  els.annotationForm.style.setProperty("--stage0-subcols", String(Math.max(1, Math.floor(cols / 2))));
  els.annotationForm.dataset.cardDensity = cols >= 6 ? "ultra" : cols >= 3 ? "compact" : "normal";
}

function bindClampedNumberInput(input, min, max, getVal, onCommit) {
  if (!input) return;
  const apply = (finalize) => {
    const raw = (input.value || "").trim();
    if (!raw) {
      if (finalize) {
        input.value = String(getVal());
        input.setAttribute("aria-invalid", "false");
      }
      return;
    }
    const num = Number(raw);
    if (!Number.isFinite(num)) {
      if (finalize) {
        input.value = String(getVal());
        input.setAttribute("aria-invalid", "false");
      }
      return;
    }
    const clamped = Math.max(min, Math.min(max, Math.trunc(num)));
    if (finalize) {
      input.value = String(clamped);
      input.setAttribute("aria-invalid", "false");
    }
    onCommit(clamped);
  };
  input.addEventListener("input", () => apply(false));
  input.addEventListener("change", () => apply(true), { capture: true });
  input.addEventListener("blur", () => apply(true), { capture: true });
  input.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.keyCode !== 229 && e.key === "Enter") {
      e.preventDefault();
      apply(true);
    }
  });
}

function bindDisplayDensityControls(state, els) {
  bindClampedNumberInput(
    els.cardsPerRowInput,
    1,
    10,
    () => state.cardsPerRow,
    (val) => {
      state.cardsPerRow = val;
      storageSet("local", "rl_cards_per_row", String(val));
      syncDisplayDensity(state, els);
    }
  );
  bindClampedNumberInput(
    els.examplesCountInput,
    0,
    3,
    () => state.examplesCount,
    (val) => {
      state.examplesCount = val;
      storageSet("local", "rl_examples_count", String(val));
      syncDisplayDensity(state, els);
    }
  );
}

const DISMISS_EXEMPT_SELECTOR =
  "#subtypeDrawer, .tax-card.is-drawer-active, .left-pane, #panelSplitter, #lightboxDialog, #classHovercard, #toastRegion, .display-density-control, #saveStayBtn, #saveNextBtn, .js-theme-toggle";

function isSubtypeDismissExempt(target, clientX, els) {
  if (!(target instanceof Element)) return true;
  if (target.closest(DISMISS_EXEMPT_SELECTOR)) return true;
  if (target === els.layer1ScrollArea) {
    const rect = els.layer1ScrollArea.getBoundingClientRect();
    if (clientX >= rect.left + els.layer1ScrollArea.clientWidth) return true;
  }
  return false;
}

function bindSubtypeBackdropDismiss(state, els, actions) {
  let dismissArmed = false;
  document.addEventListener(
    "pointerdown",
    (e) => {
      const spotlightOn =
        e.button === 0 &&
        Boolean(state.expandedCardCode) &&
        Boolean(els.layer1ScrollArea?.classList.contains("is-subtype-focus"));
      dismissArmed = spotlightOn && !isSubtypeDismissExempt(e.target, e.clientX, els);
    },
    true
  );
  const disarm = () => {
    dismissArmed = false;
  };
  document.addEventListener("pointercancel", disarm, true);
  window.addEventListener("blur", disarm);

  document.addEventListener("click", (e) => {
    const armed = dismissArmed;
    dismissArmed = false;
    if (!armed || e.detail === 0 || !state.expandedCardCode) return;
    if (isSubtypeDismissExempt(e.target, e.clientX, els)) return;
    actions.closeSubtypeDrawer(false);
  });
}

function bindFormAndTaxonomyControls(state, els, actions) {
  bindDisplayDensityControls(state, els);

  els.prevAxisBtn.addEventListener("click", () => stepEnabledTab(state, actions, -1));
  els.nextAxisBtn.addEventListener("click", () => stepEnabledTab(state, actions, 1));

  els.taxonomySearch.addEventListener("input", () => {
    const hasQuery = tokenizeSearchQuery(els.taxonomySearch.value).length > 0;
    if (state.expandedCardCode) state.expandedCardCode = null;
    actions.refreshTaxonomyViews();
    const allDisabled = Boolean(document.getElementById("tab-all")?.disabled);
    if (!allDisabled && hasQuery && state.activeTab !== "all") {
      state.tabBeforeSearch = state.activeTab;
      actions.selectTab("all", false);
    } else if (!hasQuery) {
      const prev = state.tabBeforeSearch;
      state.tabBeforeSearch = null;
      if (state.activeTab === "all" && prev) actions.selectTab(prev, false);
    }
  });
  els.taxonomySearch.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.keyCode !== 229 && e.key === "Enter") e.preventDefault();
  });

  els.resetBtn.addEventListener("click", () => {
    if (state.saving || state.tutorialMode || state.conflicted || state.operations.length) return;
    const item = state.filtered[state.currentIndex];
    if (state.dirty && !window.confirm("Discard your unsaved edits and clear this form?")) return;
    if (item && state.session) {
      clearLocalDraft(state.localId);
      state.localId = null;
    }
    state.selected.clear();
    state.expandedCardCode = null;
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
    state.visitedTabs = new Set(["stage0"]);
    state.omissionNudgeDismissedFor = null;
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    if (els.historicArchival) els.historicArchival.checked = false;
    if (els.flagUncertain) els.flagUncertain.checked = false;
    if (els.unmappedFeature) els.unmappedFeature.checked = false;
    if (els.notesInput) els.notesInput.value = "";
    actions.markClearedNotSaved();
    actions.applyStage0Locking();
    actions.showBanner("Cleared current form (not saved yet).", "info");
  });

  els.saveStayBtn.addEventListener("click", () => actions.saveAnnotation(false));
  els.saveNextBtn.addEventListener("click", () => actions.saveAnnotation(true));
  els.annotationForm.addEventListener("submit", (e) => e.preventDefault());
  bindSubtypeBackdropDismiss(state, els, actions);
}

function isTextEditingControl(el) {
  if (!el) return false;
  if (el.isContentEditable || el.tagName === "TEXTAREA" || el.tagName === "SELECT") return true;
  return el.tagName === "INPUT" && !["checkbox", "radio", "button", "submit", "reset"].includes(el.type);
}

function isNativeEnterControl(el) {
  if (!el) return false;
  if (isTextEditingControl(el)) return true;
  return ["BUTTON", "A", "SUMMARY"].includes(el.tagName);
}

function handleAltShortcut(e, state, actions) {
  if (!e.altKey || e.ctrlKey || e.metaKey) return false;
  if (e.key === "ArrowLeft") {
    e.preventDefault();
    actions.moveImage(-1);
    return true;
  }
  if (e.key === "ArrowRight") {
    e.preventDefault();
    actions.moveImage(1);
    return true;
  }
  if (e.code === "Digit0" || e.key === "0") {
    e.preventDefault();
    actions.selectTab("stage0");
    return true;
  }
  const digit = /^Digit([1-5])$/.exec(e.code)?.[1] ?? (["1", "2", "3", "4", "5"].includes(e.key) ? e.key : null);
  if (digit) {
    const idx = Number(digit) - 1;
    if (state.taxonomy && idx < state.taxonomy.axes.length) {
      e.preventDefault();
      actions.selectTab(String(idx));
    }
    return true;
  }
  if (e.code === "KeyS" || e.key.toLowerCase() === "s") {
    e.preventDefault();
    actions.selectTab("summary");
    return true;
  }
  return false;
}

function handleGlobalKeydown(e, state, els, photoStage, actions) {
  const active = document.activeElement;
  const inTextInput = isTextEditingControl(active);

  if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !state.tutorialMode) {
    e.preventDefault();
    actions.saveAnnotation(true);
  } else if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s" && !state.tutorialMode) {
    e.preventDefault();
    actions.saveAnnotation(false);
  } else if (e.key === "Escape") {
    const hoveredCards = window.matchMedia("(hover: none)").matches
      ? []
      : [
          ...document.querySelectorAll(
            ".tax-card.has-extra:not(.is-locked, .is-hover-suppressed):is(:hover, :has(:focus-visible))"
          ),
        ];
    if (hoveredCards.length > 0) {
      e.preventDefault();
      for (const card of hoveredCards) {
        card.classList.add("is-hover-suppressed");
        if (card.querySelector(".tax-card-extra")?.contains(document.activeElement)) {
          card.querySelector('input[type="checkbox"]')?.focus({ preventScroll: true });
        }
      }
    } else if (state.expandedCardCode) {
      e.preventDefault();
      actions.closeSubtypeDrawer();
    }
  } else if (
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    e.key === "Enter" &&
    !isNativeEnterControl(active)
  ) {
    e.preventDefault();
    stepEnabledTab(state, actions, e.shiftKey ? -1 : 1);
  } else if (!inTextInput && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === "/") {
    if (!els.taxonomySearchBar?.inert) {
      e.preventDefault();
      els.taxonomySearch.focus();
    }
  } else if (!inTextInput && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "+" || e.key === "=")) {
    e.preventDefault();
    photoStage?.step(0.5);
  } else if (!inTextInput && !e.ctrlKey && !e.metaKey && !e.altKey && (e.key === "-" || e.key === "_")) {
    e.preventDefault();
    photoStage?.step(-0.5);
  } else if (!inTextInput && !e.ctrlKey && !e.metaKey && !e.altKey && e.key === "0") {
    e.preventDefault();
    photoStage?.reset();
  } else if (!inTextInput) {
    handleAltShortcut(e, state, actions);
  }
}

function bindGlobalShortcuts(state, els, photoStage, actions) {
  let lastCompositionEndAt = null;
  document.addEventListener("compositionend", (e) => {
    lastCompositionEndAt = e.timeStamp;
  });

  const isImeEvent = (e) =>
    e.isComposing ||
    e.keyCode === 229 ||
    (lastCompositionEndAt !== null && Math.abs(e.timeStamp - lastCompositionEndAt) < 50);

  document.addEventListener("keydown", (e) => {
    if (
      isImeEvent(e) || els.workspaceView.inert || els.layer1ScrollArea?.inert ||
      els.workspaceView.hidden ||
      els.lightboxDialog.open ||
      els.rulesDialog.open ||
      els.queueSettingsDialog.open
    ) {
      return;
    }
    handleGlobalKeydown(e, state, els, photoStage, actions);
  });

  window.addEventListener("beforeunload", (e) => {
    if ((state.dirty || state.saving || state.operations.length) && !els.workspaceView.hidden && !state.tutorialMode) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

export function bindWorkspaceEvents(state, els, photoStage, actions) {
  bindViewerAndFilterControls(state, els, actions);
  bindFormAndTaxonomyControls(state, els, actions);
  bindGlobalShortcuts(state, els, photoStage, actions);
}
