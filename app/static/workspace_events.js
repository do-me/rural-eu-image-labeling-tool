// Workspace DOM event bindings and keyboard shortcuts

import { clearLocalDraft } from "/static/drafts.js";
import { setSelectedRadio } from "/static/taxonomy_ui.js";
import { storageSet } from "/static/theme.js";
import { getEnabledTabOrder } from "/static/workspace_nav.js";

function bindViewerAndFilterControls(state, els, zoomCtrl, actions) {
  const openZoom = () => {
    const item = state.filtered[state.currentIndex];
    if (item) zoomCtrl.open(item.url, item.blind_id);
  };
  els.zoomBtn.addEventListener("click", openZoom);
  els.activePhotoBtn.addEventListener("click", openZoom);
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

  els.prevAxisBtn.addEventListener("click", () => {
    const order = getEnabledTabOrder(state);
    if (state.activeTab === "all") {
      actions.selectTab(order[order.length - 2] || "stage0");
      return;
    }
    const pos = order.indexOf(state.activeTab);
    if (pos > 0) actions.selectTab(order[pos - 1]);
  });

  els.nextAxisBtn.addEventListener("click", () => {
    const order = getEnabledTabOrder(state);
    if (state.activeTab === "all") {
      actions.selectTab("summary");
      return;
    }
    const pos = order.indexOf(state.activeTab);
    if (pos >= 0 && pos < order.length - 1) actions.selectTab(order[pos + 1]);
  });

  els.taxonomySearch.addEventListener("input", () => {
    actions.refreshTaxonomyViews();
    const allDisabled = Boolean(document.getElementById("tab-all")?.disabled);
    if (!allDisabled && els.taxonomySearch.value.trim().length > 0 && state.activeTab !== "all") {
      actions.selectTab("all", false);
    }
  });
  els.taxonomySearch.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.key === "Enter") e.preventDefault();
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
    actions.showBanner("Cleared current form (not saved yet).", "ok");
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

function bindGlobalShortcuts(state, els, actions) {
  document.addEventListener("keydown", (e) => {
    if (
      e.isComposing ||
      els.workspaceView.hidden ||
      els.lightboxDialog.open ||
      els.rulesDialog.open ||
      els.queueSettingsDialog.open
    ) {
      return;
    }
    const inTextInput = isTextEditingControl(document.activeElement);
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter" && !state.tutorialMode) {
      e.preventDefault();
      actions.saveAnnotation(true);
    } else if (!inTextInput && e.altKey && e.key === "ArrowLeft") {
      e.preventDefault();
      actions.moveImage(-1);
    } else if (!inTextInput && e.altKey && e.key === "ArrowRight") {
      e.preventDefault();
      actions.moveImage(1);
    } else if (!inTextInput && e.altKey && e.key === "0") {
      e.preventDefault();
      actions.selectTab("stage0");
    } else if (!inTextInput && e.altKey && ["1", "2", "3", "4", "5"].includes(e.key)) {
      const idx = Number(e.key) - 1;
      if (state.taxonomy && idx < state.taxonomy.axes.length) {
        e.preventDefault();
        actions.selectTab(String(idx));
      }
    } else if (!inTextInput && e.altKey && e.key.toLowerCase() === "s") {
      e.preventDefault();
      actions.selectTab("summary");
    }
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

export function bindWorkspaceEvents(state, els, zoomCtrl, actions) {
  bindViewerAndFilterControls(state, els, zoomCtrl, actions);
  bindFormAndTaxonomyControls(state, els, actions);
  bindGlobalShortcuts(state, els, actions);
}
