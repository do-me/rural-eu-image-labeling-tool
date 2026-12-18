// Annotation workspace controller: state transitions, progressive subtype expansion, and auto-save

import {
  createAutoSaveManager,
  executeAnnotationSave,
  setAutoSaveIndicator,
} from "/static/autosave.js";
import {
  buildSummaryPanelSkeleton,
  renderSummarySelectedList,
} from "/static/summary_panel.js";
import { renderSubtypeDrawer } from "/static/subtype_drawer.js";
import {
  buildTaxonomyPanels,
  syncTaxonomyPanels,
} from "/static/taxonomy_cards.js";
import { getSelectedRadio } from "/static/taxonomy_ui.js";
import { bindWorkspaceEvents } from "/static/workspace_events.js";
import {
  jumpToClassCode,
  loadCurrentImage,
  selectTab,
  updateProgressUI,
} from "/static/workspace_nav.js";

function syncSingletonDominant(state) {
  if (state.selected.size !== 1 || state.dominantCode) return;
  const sole = state.selected.keys().next().value;
  if (sole && !state.exclusiveFallbackCodes?.has(sole)) {
    state.dominantCode = sole;
    state.dominantExplicit = true;
    state.dominantAutoAssigned = true;
  }
}

function syncQa00FooterButton(state, els) {
  if (!els.qa00FooterBtn) return;
  const gate = getSelectedRadio("stage0_usability");
  const disabled = Boolean(state.tutorialMode) || state.nonOutdoorGates.has(gate) || state.restrictedGates.has(gate);
  const active = state.selected.has("QA00");
  els.qa00FooterBtn.disabled = disabled;
  els.qa00FooterBtn.classList.toggle("is-active", active);
  els.qa00FooterBtn.setAttribute("aria-pressed", String(active));
}

function scrollActiveCardIntoView(state, code) {
  if (!code) return;
  window.requestAnimationFrame(() => {
    if (state.expandedCardCode !== code) return;
    const panel = document.getElementById(`panel-${state.activeTab}`);
    const card = panel?.querySelector(`[data-card-code="${CSS.escape(code)}"]`);
    if (!card) return;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    card.scrollIntoView({ behavior: reduced ? "auto" : "smooth", block: "center" });
  });
}

function handleFeatureToggle(ctx, code, checked, checkboxId) {
  const { state } = ctx;
  if (state.tutorialMode) return;
  ctx.markDirty();
  if (checked) {
    if (state.selected.has("QA00") && code !== "QA00") state.selected.delete("QA00");
    const meta = state.labelIndex.get(code);
    if (meta?.exclusive_group) {
      for (const otherCode of state.selected.keys()) {
        const other = state.labelIndex.get(otherCode);
        if (otherCode !== code && other?.exclusive_group === meta.exclusive_group) {
          state.selected.delete(otherCode);
          if (state.dominantCode === otherCode) {
            state.dominantCode = "";
            state.dominantExplicit = false;
            state.dominantAutoAssigned = false;
          }
        }
      }
    }
    state.selected.set(code, { certainty: "clear", subtypes: new Set() });
    state.expandedCardCode = meta?.subtypes?.length ? code : null;
    if (state.selected.size === 1 && !state.exclusiveFallbackCodes?.has(code)) {
      state.dominantCode = code;
      state.dominantExplicit = true;
      state.dominantAutoAssigned = true;
    } else if (state.selected.size >= 2 && state.dominantAutoAssigned) {
      state.dominantCode = "";
      state.dominantExplicit = false;
      state.dominantAutoAssigned = false;
    }
  } else {
    state.selected.delete(code);
    if (state.expandedCardCode === code) state.expandedCardCode = null;
    if (state.dominantCode === code) {
      state.dominantCode = "";
      state.dominantExplicit = false;
      state.dominantAutoAssigned = false;
    }
    syncSingletonDominant(state);
  }
  refreshTaxonomyViews(ctx);
  if (checked && state.expandedCardCode === code) {
    scrollActiveCardIntoView(state, code);
  }
  if (checkboxId) {
    const refocus = document.getElementById(checkboxId);
    if (refocus && document.activeElement !== refocus) refocus.focus({ preventScroll: true });
  }
}

function restoreSubtoggleFocus(state, code) {
  if (!code) return;
  const meta = state.labelIndex.get(code);
  const prefix = state.activeTab === "all" ? "all" : `ax${meta?._axisIdx}`;
  document.getElementById(`${prefix}_subtoggle_${code}`)?.focus({ preventScroll: true });
}

function makeTabSelectHooks(ctx, syncOnDrawerClose = true) {
  return {
    onDrawerClosed: syncOnDrawerClose ? () => refreshTaxonomyViews(ctx) : null,
  };
}

function preserveFocus(fn) {
  const activeId = document.activeElement?.id || "";
  fn();
  if (activeId) {
    document.getElementById(activeId)?.focus({ preventScroll: true });
  }
}

function mountTaxonomyPanels(ctx) {
  const { state, els, zoomCtrl, crossRefs } = ctx;
  const callbacks = {
    onFeatureToggle: (code, checked, cbId) => handleFeatureToggle(ctx, code, checked, cbId),
    onCertaintyChange: (code, certainty) => {
      if (state.tutorialMode) return;
      const entry = state.selected.get(code);
      if (!entry) return;
      entry.certainty = certainty;
      ctx.markDirty();
      refreshTaxonomyViews(ctx);
    },
    onToggleExpand: (code) => {
      const opening = state.expandedCardCode !== code;
      state.expandedCardCode = opening ? code : null;
      refreshTaxonomyViews(ctx);
      if (opening) scrollActiveCardIntoView(state, code);
    },
    onZoomImage: (url, caption, licenseInfo) => zoomCtrl.open(url, caption, licenseInfo),
  };
  buildTaxonomyPanels(state, els, callbacks, crossRefs);
}

function refreshTaxonomyViews(ctx) {
  const { state, els, zoomCtrl } = ctx;
  const refreshSummary = () => {
    renderSummarySelectedList(state, els, {
      onDominantChange: (code) => {
        if (state.tutorialMode) return;
        state.dominantCode = code;
        state.dominantExplicit = true;
        state.dominantAutoAssigned = false;
        ctx.markDirty();
        preserveFocus(() => refreshSummary());
      },
      onCertaintyChange: (entry, certainty) => {
        if (state.tutorialMode) return;
        entry.certainty = certainty;
        ctx.markDirty();
        preserveFocus(() => refreshTaxonomyViews(ctx));
      },
      onRemoveCode: (code) => handleFeatureToggle(ctx, code, false, ""),
      onJumpToCode: (code, expand) => jumpToClassCode(ctx, code, expand, refreshTaxonomyViews),
    });
    syncQa00FooterButton(state, els);
  };

  syncTaxonomyPanels(state, els, els.taxonomySearch.value);
  renderSubtypeDrawer(state, els, {
    onSubtypeToggle: (_code, entry, slug, checked, isExclusive) => {
      if (state.tutorialMode) return;
      ctx.markDirty();
      if (checked) {
        if (isExclusive || slug === "type_unclear") entry.subtypes.clear();
        else entry.subtypes.delete("type_unclear");
        entry.subtypes.add(slug);
      } else {
        entry.subtypes.delete(slug);
      }
      preserveFocus(() => refreshTaxonomyViews(ctx));
    },
    onCloseDrawer: (closedCode) => {
      state.expandedCardCode = null;
      refreshTaxonomyViews(ctx);
      restoreSubtoggleFocus(state, closedCode);
    },
    onZoomImage: (url, caption, licenseInfo) => zoomCtrl.open(url, caption, licenseInfo),
  });
  refreshSummary();
}

function applyStage0Locking(ctx) {
  const { state, els } = ctx;
  const gate = getSelectedRadio("stage0_usability");
  const isNonOutdoor = state.nonOutdoorGates.has(gate);
  const allowedSubset = state.restrictedGates.get(gate) || null;
  const vpOptional = state.viewpointOptionalGates?.has(gate) || false;

  if (els.viewpointFieldset) els.viewpointFieldset.inert = isNonOutdoor;
  if (els.viewpointReqStar) els.viewpointReqStar.hidden = isNonOutdoor || vpOptional;
  els.closeupLockNotice.hidden = allowedSubset === null;
  if (els.taxonomySearchBar) els.taxonomySearchBar.inert = isNonOutdoor;
  if (isNonOutdoor && els.taxonomySearch.value) {
    els.taxonomySearch.value = "";
    state.tabBeforeSearch = null;
  }

  for (const tab of els.axisTablist.querySelectorAll(".axis-tab")) {
    const key = tab.dataset.axisIdx;
    const lockTab = isNonOutdoor && key !== "stage0" && key !== "summary";
    tab.disabled = lockTab;
    const panel = document.getElementById(`panel-${key}`);
    if (panel && key !== "stage0" && key !== "summary") panel.inert = isNonOutdoor;
  }

  if (isNonOutdoor) {
    state.selected.clear();
    state.expandedCardCode = null;
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
    const nextTab = state.activeTab === "summary" ? "summary" : "stage0";
    selectTab(state, els, nextTab, false, makeTabSelectHooks(ctx, false));
  } else {
    if (allowedSubset !== null) {
      for (const code of state.selected.keys()) {
        if (!allowedSubset.has(code)) {
          state.selected.delete(code);
          if (state.expandedCardCode === code) state.expandedCardCode = null;
          if (state.dominantCode === code) {
            state.dominantCode = "";
            state.dominantExplicit = false;
            state.dominantAutoAssigned = false;
          }
        }
      }
      syncSingletonDominant(state);
    }
    selectTab(state, els, state.activeTab || "stage0", false, makeTabSelectHooks(ctx, false));
  }
  refreshTaxonomyViews(ctx);
}

function loadImageWithHooks(ctx, initialTab = null) {
  loadCurrentImage(ctx, initialTab, {
    refreshTaxonomyViews: () => refreshTaxonomyViews(ctx),
    applyStage0Locking: () => applyStage0Locking(ctx),
    saveAnnotation: (opts) => saveAnnotation(ctx, opts),
  });
}

function saveAnnotation(ctx, options = {}) {
  const { state, els, toast } = ctx;
  return executeAnnotationSave(ctx, options, {
    updateProgressUI: () => updateProgressUI(state, els),
    loadCurrentImage: () => loadImageWithHooks(ctx),
    showBanner: (msg, type, action) => toast.show(msg, type, action),
    hideBanner: () => toast.hide(),
    selectTab: (k, s) => selectTab(state, els, k, s, makeTabSelectHooks(ctx)),
    expandCard: (code) => {
      if (els.taxonomySearch.value.trim()) els.taxonomySearch.value = "";
      state.tabBeforeSearch = null;
      state.expandedCardCode = code;
      refreshTaxonomyViews(ctx);
      scrollActiveCardIntoView(state, code);
    },
    openQueueSettings: () => ctx.hooks?.openQueueSettings?.(),
  });
}

function rebuildQueue(ctx, targetImageId = null, initialTab = null) {
  const { state, els } = ctx;
  const sVal = state.tutorialMode ? "all" : els.statusFilter.value;
  state.statusFilter = sVal;
  state.filtered = state.images.filter((item) => {
    if (state.tutorialMode) return true;
    const isDone = state.savedByImageId[item.image_id]?.status === "submitted";
    if (sVal === "todo" && isDone) return false;
    if (sVal === "done" && !isDone) return false;
    return true;
  });
  let idx = 0;
  if (targetImageId) {
    const found = state.filtered.findIndex(
      (i) => i.image_id === targetImageId || i.blind_id === targetImageId
    );
    if (found >= 0) idx = found;
  }
  state.currentIndex = idx;
  loadImageWithHooks(ctx, initialTab);
}

function toggleQa00(ctx) {
  const { state } = ctx;
  if (state.tutorialMode) return;
  ctx.markDirty();
  if (state.selected.has("QA00")) {
    state.selected.delete("QA00");
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
  } else {
    state.selected.clear();
    state.expandedCardCode = null;
    state.selected.set("QA00", { certainty: "clear", subtypes: new Set() });
    state.dominantCode = "";
    state.dominantExplicit = true;
    state.dominantAutoAssigned = false;
  }
  refreshTaxonomyViews(ctx);
}

function mountSummaryPanel(ctx) {
  const { state, els } = ctx;
  const host = document.getElementById("panelInner-summary");
  if (!host) return;
  const refs = buildSummaryPanelSkeleton(host, state, {
    onDominantNone: () => {
      if (state.tutorialMode) return;
      state.dominantCode = "";
      state.dominantExplicit = true;
      state.dominantAutoAssigned = false;
      ctx.markDirty();
      preserveFocus(() => refreshTaxonomyViews(ctx));
    },
    onFlagChange: () => ctx.markDirty(),
    onNotesInput: () => ctx.markDirty(550),
    onNotesBlur: () => {
      if (state.dirty && !state.tutorialMode) void ctx.autoSave.flush();
    },
    onToggleQa00: () => toggleQa00(ctx),
  });
  Object.assign(els, refs);
}

async function confirmLeaveOrFlush(ctx) {
  const { state } = ctx;
  if (state.tutorialMode) return true;
  if (state.clearedNotSaved) {
    const cur = state.filtered[state.currentIndex];
    const hasSaved = Boolean(cur && state.savedByImageId[cur.image_id]);
    if (!hasSaved) {
      state.dirty = false;
      state.clearedNotSaved = false;
      return true;
    }
    const leave = window.confirm(
      "You cleared this form without saving. Leave and keep your previously saved annotation?"
    );
    if (leave) {
      state.dirty = false;
      state.clearedNotSaved = false;
    }
    return leave;
  }
  if (state.dirty || state.saving) await ctx.autoSave.flush();
  if (!state.dirty) return true;
  const leave = window.confirm("You have incomplete or unsaved edits on this image. Leave anyway?");
  if (leave) ctx.autoSave.cancel();
  return leave;
}

export function createWorkspaceController(state, els, deps) {
  const { zoomCtrl, photoStage, toast, crossRefs, hooks = {} } = deps;
  const ctx = {
    state,
    els,
    zoomCtrl,
    photoStage,
    toast,
    crossRefs,
    hooks,
    autoSave: null,
    markDirty(delayMs = 180) {
      if (state.tutorialMode) return;
      state.editSeq += 1;
      state.dirty = true;
      state.clearedNotSaved = false;
      state.pendingRequestId = null;
      if (ctx.autoSave) ctx.autoSave.schedule(delayMs);
    },
    confirmLeaveOrFlush: () => confirmLeaveOrFlush(ctx),
  };
  ctx.autoSave = createAutoSaveManager(state, els, (opts) => saveAnnotation(ctx, opts));

  const actions = {
    applyStage0Locking: () => applyStage0Locking(ctx),
    cancelAutoSave: () => ctx.autoSave.cancel(),
    confirmLeaveOrFlush: () => ctx.confirmLeaveOrFlush(),
    flushAutoSave: () => ctx.autoSave.flush(),
    flushBeacon: () => ctx.autoSave.flushBeacon(),
    hideBanner: () => toast.hide(),
    jumpToClassCode: (code, expand) => jumpToClassCode(ctx, code, expand, refreshTaxonomyViews),
    markDirty: (delayMs) => ctx.markDirty(delayMs),
    markClearedNotSaved() {
      ctx.autoSave.cancel();
      state.editSeq += 1;
      state.dirty = true;
      state.clearedNotSaved = true;
      state.pendingRequestId = null;
      setAutoSaveIndicator(els, "Cleared (not saved)", "muted");
    },
    closeSubtypeDrawer(restoreFocus = true) {
      const closedCode = state.expandedCardCode;
      if (!closedCode) return false;
      state.expandedCardCode = null;
      refreshTaxonomyViews(ctx);
      if (restoreFocus) restoreSubtoggleFocus(state, closedCode);
      return true;
    },
    mountSummaryPanel: () => mountSummaryPanel(ctx),
    mountTaxonomyPanels: () => mountTaxonomyPanels(ctx),
    moveImage: async (delta) => {
      const nextIdx = state.currentIndex + delta;
      if (nextIdx < 0 || nextIdx >= state.filtered.length || !(await ctx.confirmLeaveOrFlush())) return;
      state.currentIndex = nextIdx;
      loadImageWithHooks(ctx);
    },
    rebuildQueue: (targetId, initialTab) => rebuildQueue(ctx, targetId, initialTab),
    refreshTaxonomyViews: () => refreshTaxonomyViews(ctx),
    saveAnnotation: (advanceNext) => saveAnnotation(ctx, { advanceNext, isAuto: false }),
    selectTab: (k, scroll) => selectTab(state, els, k, scroll, makeTabSelectHooks(ctx)),
    showBanner: (msg, type, action) => toast.show(msg, type, action),
    toggleQa00: () => toggleQa00(ctx),
  };

  return {
    ...actions,
    bindControls: () => bindWorkspaceEvents(state, els, photoStage, actions),
  };
}
