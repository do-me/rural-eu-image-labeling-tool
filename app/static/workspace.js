// Annotation workspace state transitions, image loading, queue filtering, and auto-save flow

import {
  createAutoSaveManager,
  executeAnnotationSave,
  setAutoSaveIndicator,
} from "/static/autosave.js";
import {
  clearLocalDraft,
  loadLocalDraft,
  populateFormFromSource,
  resetEmptyWorkspace,
} from "/static/drafts.js";
import { renderTaxonomyPanels } from "/static/taxonomy_cards.js";
import {
  getSelectedRadio,
  openExemplarModal,
  renderSelectedSummary,
} from "/static/taxonomy_ui.js";
import { bindWorkspaceEvents } from "/static/workspace_events.js";

function showBanner(els, message, type = "ok", action = null) {
  els.statusBanner.textContent = "";
  const span = document.createElement("span");
  span.textContent = message;
  els.statusBanner.appendChild(span);
  if (action) {
    const isFn = typeof action === "function";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm btn-secondary";
    btn.textContent = isFn ? "Retry save" : action.label;
    btn.addEventListener("click", isFn ? action : action.onClick);
    els.statusBanner.appendChild(btn);
  }
  els.statusBanner.className = `status-banner ${type === "ok" ? "is-ok" : "is-err"}`;
  els.statusBanner.hidden = false;
}

function hideBanner(els) {
  els.statusBanner.hidden = true;
  els.statusBanner.textContent = "";
}

function selectTab(state, els, tabKey, shouldScrollTab = true) {
  state.activeTab = String(tabKey);
  if (state.visitedTabs) {
    if (state.activeTab === "all") {
      (state.taxonomy?.axes || []).forEach((_, idx) => state.visitedTabs.add(String(idx)));
    } else {
      state.visitedTabs.add(state.activeTab);
    }
  }
  for (const tab of els.axisTablist.querySelectorAll(".axis-tab")) {
    const isActive = tab.dataset.axisIdx === state.activeTab;
    tab.setAttribute("aria-selected", String(isActive));
    tab.tabIndex = isActive ? 0 : -1;
    if (tab.dataset.axisIdx !== "all") {
      tab.classList.toggle("is-visited", Boolean(state.visitedTabs?.has(tab.dataset.axisIdx)));
    }
    const panel = document.getElementById(`panel-${tab.dataset.axisIdx}`);
    if (panel) panel.hidden = isActive ? false : "until-found";
    if (isActive && shouldScrollTab) tab.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
  els.layer1ScrollArea.scrollTop = 0;
  const maxAxis = Math.max(0, (state.taxonomy?.axes?.length || 1) - 1);
  if (state.activeTab === "all") {
    els.prevAxisBtn.disabled = false;
    els.nextAxisBtn.disabled = true;
  } else {
    const idx = Number(state.activeTab);
    els.prevAxisBtn.disabled = idx <= 0;
    els.nextAxisBtn.disabled = idx >= maxAxis;
  }
}

function updateProgressUI(state, els) {
  const total = state.images.length;
  const doneCount = Object.values(state.savedByImageId).filter((a) => a?.status === "submitted").length;
  const pct = ((100 * doneCount) / Math.max(total, 1)).toFixed(1);
  els.progressBar.max = Math.max(total, 1);
  els.progressBar.value = doneCount;
  els.progressBar.textContent = `${pct}%`;
  els.savedStats.textContent = `${doneCount.toLocaleString()} / ${total.toLocaleString()} (${pct}%)`;
  els.positionLabel.textContent =
    state.filtered.length === 0 ? "0 in filter" : `#${state.currentIndex + 1} / ${state.filtered.length.toLocaleString()}`;
}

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
  const disabled = state.nonOutdoorGates.has(gate) || state.restrictedGates.has(gate);
  const active = state.selected.has("QA00");
  els.qa00FooterBtn.disabled = disabled;
  els.qa00FooterBtn.classList.toggle("is-active", active);
  els.qa00FooterBtn.setAttribute("aria-pressed", String(active));
}

function refreshTaxonomyViews(ctx) {
  const { state, els } = ctx;
  const refreshSelected = () => {
    renderSelectedSummary(
      state,
      els,
      (code) => {
        state.dominantCode = code;
        state.dominantExplicit = true;
        state.dominantAutoAssigned = false;
        ctx.markDirty();
        refreshSelected();
      },
      (entry, certainty) => {
        entry.certainty = certainty;
        ctx.markDirty();
        refreshTaxonomyViews(ctx);
      }
    );
    syncQa00FooterButton(state, els);
  };

  const callbacks = {
    onFeatureToggle(code, checked, checkboxId) {
      ctx.markDirty();
      hideBanner(els);
      if (checked) {
        if (state.selected.has("QA00") && code !== "QA00") state.selected.delete("QA00");
        state.selected.set(code, { certainty: "clear", subtypes: new Set() });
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
        if (state.dominantCode === code) {
          state.dominantCode = "";
          state.dominantExplicit = false;
          state.dominantAutoAssigned = false;
        }
        syncSingletonDominant(state);
      }
      refreshTaxonomyViews(ctx);
      const refocus = document.getElementById(checkboxId);
      if (refocus) refocus.focus({ preventScroll: true });
    },
    onCertaintyToggle(code) {
      const entry = state.selected.get(code);
      if (!entry) return;
      entry.certainty = entry.certainty === "clear" ? "probable" : "clear";
      ctx.markDirty();
      refreshTaxonomyViews(ctx);
    },
    onSubtypeToggle(code, entry, slug, checked) {
      ctx.markDirty();
      hideBanner(els);
      if (checked) {
        if (slug === "type_unclear") entry.subtypes.clear();
        else entry.subtypes.delete("type_unclear");
        entry.subtypes.add(slug);
      } else {
        entry.subtypes.delete(slug);
      }
      for (const box of els.tabPanelsHost.querySelectorAll('input[type="checkbox"][data-code][data-subtype]')) {
        if (box.dataset.code === code) box.checked = entry.subtypes.has(box.dataset.subtype);
      }
      refreshSelected();
    },
    onExpandExemplar: (code) => openExemplarModal(state, els, code),
  };

  renderTaxonomyPanels(state, els, els.taxonomySearch.value, callbacks);
  refreshSelected();
}

function applyStage0Locking(ctx) {
  const { state, els } = ctx;
  const gate = getSelectedRadio("stage0_usability");
  const isNonOutdoor = state.nonOutdoorGates.has(gate);
  const allowedSubset = state.restrictedGates.get(gate) || null;
  const vpOptional = state.viewpointOptionalGates?.has(gate) || false;

  els.viewpointFieldset.inert = isNonOutdoor;
  if (els.viewpointReqStar) els.viewpointReqStar.hidden = isNonOutdoor || vpOptional;
  els.axisTablistWrap.inert = isNonOutdoor;
  els.layer1ScrollArea.inert = isNonOutdoor;
  els.closeupLockNotice.hidden = allowedSubset === null;

  if (isNonOutdoor) {
    state.selected.clear();
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
  } else if (allowedSubset !== null) {
    for (const code of state.selected.keys()) {
      if (!allowedSubset.has(code)) {
        state.selected.delete(code);
        if (state.dominantCode === code) {
          state.dominantCode = "";
          state.dominantExplicit = false;
          state.dominantAutoAssigned = false;
        }
      }
    }
    syncSingletonDominant(state);
    if (state.taxonomy.axes.length >= 5) selectTab(state, els, "4");
  }
  refreshTaxonomyViews(ctx);
}

function isDraftApplicable(draft, saved) {
  if (!draft) return false;
  if (!saved) return true;
  if (typeof draft.base_revision === "number") return draft.base_revision >= saved.revision;
  const draftMs = Date.parse(draft.draft_saved_at || "");
  const savedMs = Date.parse(saved.updated_at || "");
  return Number.isNaN(savedMs) || (!Number.isNaN(draftMs) && draftMs >= savedMs);
}

function loadCurrentImage(ctx) {
  const { state, els } = ctx;
  ctx.autoSave.cancel();
  hideBanner(els);
  updateProgressUI(state, els);
  if (state.filtered.length === 0) {
    setAutoSaveIndicator(els, "Auto-save on", "muted");
    resetEmptyWorkspace(state, els, () => refreshTaxonomyViews(ctx));
    return;
  }

  const item = state.filtered[state.currentIndex];
  const saved = state.savedByImageId[item.image_id];
  const draft = loadLocalDraft(state.session.session_id, item.image_id);
  const useDraft = isDraftApplicable(draft, saved);
  if (draft && !useDraft) clearLocalDraft(state.session.session_id, item.image_id);

  els.blindIdBadge.textContent = item.blind_id;
  if (saved?.status === "submitted") {
    els.savedBadge.textContent = `Confirmed (${saved.stage0_usability.replace("PG_", "")})`;
    els.savedBadge.className = "badge badge-ok";
  } else if (saved) {
    els.savedBadge.textContent = "Draft (unconfirmed)";
    els.savedBadge.className = "badge badge-accent";
  } else {
    els.savedBadge.textContent = "Unlabeled";
    els.savedBadge.className = "badge badge-muted";
  }

  els.activePhoto.onerror = () => {
    if (state.filtered[state.currentIndex]?.image_id === item.image_id) {
      showBanner(els, `Image ${item.blind_id} failed to load. Check server connection and retry.`, "err");
    }
  };
  els.activePhoto.src = item.url;
  els.activePhoto.alt = `Rural European scene ${item.blind_id}`;
  document.title = `${item.blind_id} - ${state.campaign.name}`;

  els.prevBtn.disabled = state.currentIndex <= 0;
  els.nextBtn.disabled = state.currentIndex >= state.filtered.length - 1;
  els.zoomBtn.disabled = false;
  els.activePhotoBtn.disabled = false;
  els.saveStayBtn.disabled = false;
  els.saveNextBtn.disabled = false;

  populateFormFromSource(state, els, useDraft ? draft : saved);
  state.visitedTabs = new Set(["0"]);
  state.omissionNudgeDismissedFor = null;
  state.imageOpenedAt = Date.now();
  state.dirty = useDraft;
  state.pendingRequestId = useDraft ? draft.client_request_id || null : null;
  selectTab(state, els, "0", false);
  applyStage0Locking(ctx);

  const nextItem = state.filtered[state.currentIndex + 1];
  if (nextItem) {
    const preload = new Image();
    preload.src = nextItem.url;
  }
  if (useDraft) {
    setAutoSaveIndicator(els, "Restored draft", "err");
    showBanner(els, "Restored unsaved offline draft for this image. Click Confirm to finalize.", "err", () =>
      saveAnnotation(ctx, { advanceNext: false, isAuto: false })
    );
  } else {
    const pillLabel =
      saved?.status === "submitted"
        ? "Auto-save on (confirmed)"
        : saved
          ? "Draft saved (click Confirm)"
          : "Auto-save on";
    setAutoSaveIndicator(els, pillLabel, saved?.status === "submitted" ? "ok" : "muted");
  }
}

function saveAnnotation(ctx, options = {}) {
  const { state, els } = ctx;
  return executeAnnotationSave(ctx, options, {
    updateProgressUI: () => updateProgressUI(state, els),
    loadCurrentImage: () => loadCurrentImage(ctx),
    showBanner: (msg, type, action) => showBanner(els, msg, type, action),
    hideBanner: () => hideBanner(els),
    selectTab: (k, s) => selectTab(state, els, k, s),
    openQueueSettings: () => ctx.hooks?.openQueueSettings?.(),
  });
}

function rebuildQueue(ctx, targetImageId = null) {
  const { state, els } = ctx;
  const sVal = els.statusFilter.value;
  state.statusFilter = sVal;
  state.filtered = state.images.filter((item) => {
    const isDone = state.savedByImageId[item.image_id]?.status === "submitted";
    if (sVal === "todo" && isDone) return false;
    if (sVal === "done" && !isDone) return false;
    return true;
  });
  const idx = targetImageId ? state.filtered.findIndex((i) => i.image_id === targetImageId) : 0;
  state.currentIndex = idx >= 0 ? idx : 0;
  loadCurrentImage(ctx);
}

async function jumpToBlindId(ctx) {
  const { state, els } = ctx;
  const raw = els.jumpInput.value.trim();
  if (!raw || !(await ctx.confirmLeaveOrFlush())) return;
  const upper = raw.toUpperCase();
  const padded = /^\d+$/.test(raw) ? `RS_${raw.padStart(4, "0")}` : upper;
  const match = (i) =>
    i.blind_id.toUpperCase() === upper || i.blind_id.toUpperCase() === padded || String(i.seq) === raw;

  const idx = state.filtered.findIndex(match);
  if (idx >= 0) {
    state.currentIndex = idx;
    els.jumpInput.value = "";
    loadCurrentImage(ctx);
    return;
  }
  const inAll = state.images.find(match);
  if (inAll) {
    els.statusFilter.value = "all";
    rebuildQueue(ctx, inAll.image_id);
    els.jumpInput.value = "";
    return;
  }
  showBanner(els, `Image "${raw}" not found in your assigned queue.`, "err");
}

export function createWorkspaceController(state, els, zoomCtrl, hooks = {}) {
  const ctx = {
    state,
    els,
    hooks,
    autoSave: null,
    markDirty(delayMs = 180) {
      state.editSeq += 1;
      state.dirty = true;
      state.pendingRequestId = null;
      if (ctx.autoSave) ctx.autoSave.schedule(delayMs);
    },
    async confirmLeaveOrFlush() {
      if (state.dirty || state.saving) {
        await ctx.autoSave.flush();
      }
      if (!state.dirty) return true;
      const leave = window.confirm("You have incomplete or unsaved edits on this image. Leave anyway?");
      if (leave) ctx.autoSave.cancel();
      return leave;
    },
  };
  ctx.autoSave = createAutoSaveManager(state, els, (opts) => saveAnnotation(ctx, opts));

  const actions = {
    applyStage0Locking: () => applyStage0Locking(ctx),
    cancelAutoSave: () => ctx.autoSave.cancel(),
    confirmLeaveOrFlush: () => ctx.confirmLeaveOrFlush(),
    flushAutoSave: () => ctx.autoSave.flush(),
    flushBeacon: () => ctx.autoSave.flushBeacon(),
    hideBanner: () => hideBanner(els),
    jumpToBlindId: () => jumpToBlindId(ctx),
    markDirty: (delayMs) => ctx.markDirty(delayMs),
    markClearedNotSaved() {
      ctx.autoSave.cancel();
      state.editSeq += 1;
      state.dirty = true;
      state.pendingRequestId = null;
      setAutoSaveIndicator(els, "Cleared (not saved)", "muted");
    },
    moveImage: async (delta) => {
      const nextIdx = state.currentIndex + delta;
      if (nextIdx < 0 || nextIdx >= state.filtered.length || !(await ctx.confirmLeaveOrFlush())) return;
      state.currentIndex = nextIdx;
      loadCurrentImage(ctx);
    },
    rebuildQueue: (targetId) => rebuildQueue(ctx, targetId),
    refreshTaxonomyViews: () => refreshTaxonomyViews(ctx),
    saveAnnotation: (advanceNext) => saveAnnotation(ctx, { advanceNext, isAuto: false }),
    selectTab: (k, scroll) => selectTab(state, els, k, scroll),
    showBanner: (msg, type, action) => showBanner(els, msg, type, action),
    toggleQa00() {
      ctx.markDirty();
      hideBanner(els);
      if (state.selected.has("QA00")) {
        state.selected.delete("QA00");
        state.dominantCode = "";
        state.dominantExplicit = false;
        state.dominantAutoAssigned = false;
      } else {
        state.selected.clear();
        state.selected.set("QA00", { certainty: "clear", subtypes: new Set() });
        state.dominantCode = "";
        state.dominantExplicit = true;
        state.dominantAutoAssigned = false;
      }
      refreshTaxonomyViews(ctx);
    },
  };

  return {
    ...actions,
    bindControls: () => bindWorkspaceEvents(state, els, zoomCtrl, actions),
  };
}
