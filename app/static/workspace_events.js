// Workspace DOM event bindings and IME-safe keyboard shortcuts

import { clearLocalDraft } from "/static/drafts.js";
import { setSelectedRadio } from "/static/taxonomy_ui.js";
import { storageSet } from "/static/theme.js";
import { getEnabledTabOrder } from "/static/workspace_nav.js";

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

function bindFormAndTaxonomyControls(state, els, actions) {
  els.examplesSwitch.addEventListener("change", () => {
    state.showExamples = els.examplesSwitch.checked;
    storageSet(localStorage, "rl_show_examples", String(state.showExamples));
    els.annotationForm.classList.toggle("hide-examples", !state.showExamples);
  });

  els.prevAxisBtn.addEventListener("click", () => stepEnabledTab(state, actions, -1));
  els.nextAxisBtn.addEventListener("click", () => stepEnabledTab(state, actions, 1));

  els.taxonomySearch.addEventListener("input", () => {
    const q = els.taxonomySearch.value.trim();
    actions.refreshTaxonomyViews();
    const allDisabled = Boolean(document.getElementById("tab-all")?.disabled);
    if (!allDisabled && q.length > 0 && state.activeTab !== "all") {
      state.tabBeforeSearch = state.activeTab;
      actions.selectTab("all", false);
    } else if (q.length === 0) {
      const prev = state.tabBeforeSearch;
      state.tabBeforeSearch = null;
      if (state.activeTab === "all" && prev) actions.selectTab(prev, false);
    }
  });
  els.taxonomySearch.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.keyCode !== 229 && e.key === "Enter") e.preventDefault();
  });

  els.resetBtn.addEventListener("click", () => {
    if (state.saving || state.tutorialMode) return;
    const item = state.filtered[state.currentIndex];
    if (item && state.session) clearLocalDraft(state.session.session_id, item.image_id);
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
  } else if (e.key === "Escape" && actions.isBoundariesOpen?.()) {
    e.preventDefault();
    actions.hideBoundaries(true);
  } else if (e.key === "Escape" && state.expandedCardCode) {
    e.preventDefault();
    actions.closeSubtypeDrawer();
  } else if (
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    e.key === "Enter" &&
    !actions.isBoundariesOpen?.() &&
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
      isImeEvent(e) ||
      els.workspaceView.hidden ||
      els.lightboxDialog.open ||
      els.rulesDialog.open ||
      els.queueSettingsDialog.open
    ) {
      return;
    }
    handleGlobalKeydown(e, state, els, photoStage, actions);
  });

  window.addEventListener("pagehide", () => {
    if (!els.workspaceView.hidden && !state.tutorialMode) actions.flushBeacon();
  });
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty && !els.workspaceView.hidden && !state.tutorialMode) {
      actions.flushBeacon();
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
