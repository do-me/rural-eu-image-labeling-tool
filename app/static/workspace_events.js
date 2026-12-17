// Workspace DOM event bindings and keyboard shortcuts

import { clearLocalDraft } from "/static/drafts.js";
import { setSelectedRadio } from "/static/taxonomy_ui.js";
import { storageSet } from "/static/theme.js";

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
  els.jumpBtn.addEventListener("click", actions.jumpToBlindId);
  els.jumpInput.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.key === "Enter") {
      e.preventDefault();
      actions.jumpToBlindId();
    }
  });
}

function bindFormAndTaxonomyControls(state, els, actions) {
  els.examplesSwitch.addEventListener("change", () => {
    state.showExamples = els.examplesSwitch.checked;
    storageSet(localStorage, "rl_show_examples", String(state.showExamples));
    els.annotationForm.classList.toggle("hide-examples", !state.showExamples);
  });

  els.prevAxisBtn.addEventListener("click", () => {
    const maxAxis = Math.max(0, (state.taxonomy?.axes?.length || 1) - 1);
    if (state.activeTab === "all") actions.selectTab(String(maxAxis));
    else if (Number(state.activeTab) > 0) actions.selectTab(String(Number(state.activeTab) - 1));
  });
  els.nextAxisBtn.addEventListener("click", () => {
    const maxAxis = Math.max(0, (state.taxonomy?.axes?.length || 1) - 1);
    if (state.activeTab !== "all" && Number(state.activeTab) < maxAxis) {
      actions.selectTab(String(Number(state.activeTab) + 1));
    }
  });
  els.taxonomySearch.addEventListener("input", () => {
    actions.refreshTaxonomyViews();
    if (els.taxonomySearch.value.trim().length > 0 && state.activeTab !== "all") actions.selectTab("all", false);
  });
  els.taxonomySearch.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.key === "Enter") e.preventDefault();
  });

  els.dominantNone.addEventListener("change", () => {
    if (els.dominantNone.checked) {
      state.dominantCode = "";
      state.dominantExplicit = true;
      state.dominantAutoAssigned = false;
      actions.markDirty();
      actions.refreshTaxonomyViews();
    }
  });
  if (els.historicArchival) els.historicArchival.addEventListener("change", () => actions.markDirty());
  els.flagUncertain.addEventListener("change", () => actions.markDirty());
  if (els.unmappedFeature) els.unmappedFeature.addEventListener("change", () => actions.markDirty());
  if (els.qa00FooterBtn) els.qa00FooterBtn.addEventListener("click", () => actions.toggleQa00());
  els.notesInput.addEventListener("input", () => actions.markDirty(550));
  els.notesInput.addEventListener("blur", () => {
    if (state.dirty) void actions.flushAutoSave();
  });
  els.notesInput.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.key === "Enter" && !e.ctrlKey && !e.metaKey) e.preventDefault();
  });

  els.resetBtn.addEventListener("click", () => {
    if (state.saving) return;
    const item = state.filtered[state.currentIndex];
    if (item && state.session) clearLocalDraft(state.session.session_id, item.image_id);
    state.selected.clear();
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
    state.visitedTabs = new Set(["0"]);
    state.omissionNudgeDismissedFor = null;
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    if (els.historicArchival) els.historicArchival.checked = false;
    els.flagUncertain.checked = false;
    if (els.unmappedFeature) els.unmappedFeature.checked = false;
    els.notesInput.value = "";
    actions.markClearedNotSaved();
    actions.applyStage0Locking();
    actions.showBanner("Cleared current form (not saved yet).", "ok");
  });
  els.saveStayBtn.addEventListener("click", () => actions.saveAnnotation(false));
  els.saveNextBtn.addEventListener("click", () => actions.saveAnnotation(true));
  els.annotationForm.addEventListener("submit", (e) => {
    e.preventDefault();
  });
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
      els.exemplarDialog.open ||
      els.rulesDialog.open ||
      els.queueSettingsDialog.open
    ) {
      return;
    }
    const inTextInput = isTextEditingControl(document.activeElement);
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      actions.saveAnnotation(true);
    } else if (!inTextInput && e.altKey && e.key === "ArrowLeft") {
      e.preventDefault();
      actions.moveImage(-1);
    } else if (!inTextInput && e.altKey && e.key === "ArrowRight") {
      e.preventDefault();
      actions.moveImage(1);
    } else if (!inTextInput && e.altKey && ["1", "2", "3", "4", "5"].includes(e.key)) {
      const idx = Number(e.key) - 1;
      if (state.taxonomy && idx < state.taxonomy.axes.length) {
        e.preventDefault();
        actions.selectTab(String(idx));
      }
    }
  });
  window.addEventListener("pagehide", () => {
    if (!els.workspaceView.hidden) actions.flushBeacon();
  });
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty && !els.workspaceView.hidden) {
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
