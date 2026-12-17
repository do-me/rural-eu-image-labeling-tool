// Annotation workspace state transitions, image loading, queue filtering, and auto-save flow

import {
  createAutoSaveManager,
  executeAnnotationSave,
  setAutoSaveIndicator,
} from "/static/autosave.js";
import { clearLocalDraft, loadLocalDraft } from "/static/drafts.js";
import { renderTaxonomyPanels } from "/static/taxonomy_cards.js";
import {
  getSelectedRadio,
  openExemplarModal,
  renderSelectedSummary,
  setSelectedRadio,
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
  for (const tab of els.axisTablist.querySelectorAll(".axis-tab")) {
    const isActive = tab.dataset.axisIdx === state.activeTab;
    tab.setAttribute("aria-selected", String(isActive));
    tab.tabIndex = isActive ? 0 : -1;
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

function resetEmptyWorkspace(state, els, refreshViews) {
  els.blindIdBadge.textContent = "NONE";
  els.batchBadge.textContent = "Empty";
  els.savedBadge.textContent = "Empty";
  els.savedBadge.className = "badge badge-muted";
  els.activePhoto.removeAttribute("src");
  els.prevBtn.disabled = true;
  els.nextBtn.disabled = true;
  els.zoomBtn.disabled = true;
  els.activePhotoBtn.disabled = true;
  els.saveStayBtn.disabled = true;
  els.saveNextBtn.disabled = true;
  state.selected.clear();
  state.dominantCode = "";
  els.flagUncertain.checked = false;
  if (els.unmappedFeature) els.unmappedFeature.checked = false;
  els.notesInput.value = "";
  state.dirty = false;
  refreshViews();
}

function populateFormFromSource(state, els, source) {
  state.selected.clear();
  state.dominantCode = "";
  els.taxonomySearch.value = "";
  if (source) {
    setSelectedRadio("stage0_usability", source.stage0_usability || "");
    setSelectedRadio("stage0_viewpoint", source.stage0_viewpoint || "");
    for (const [code, details] of Object.entries(source.labels || {})) {
      state.selected.set(code, {
        certainty: details.certainty || "clear",
        subtypes: new Set(details.subtypes || []),
      });
    }
    state.dominantCode = source.dominant_code || "";
    els.flagUncertain.checked = Boolean(source.flagged_uncertain);
    if (els.unmappedFeature) els.unmappedFeature.checked = Boolean(source.unmapped_feature);
    els.notesInput.value = source.notes || "";
  } else {
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    els.flagUncertain.checked = false;
    if (els.unmappedFeature) els.unmappedFeature.checked = false;
    els.notesInput.value = "";
  }
}

function refreshTaxonomyViews(ctx) {
  const { state, els } = ctx;
  const refreshSelected = () =>
    renderSelectedSummary(
      state,
      els,
      (code) => {
        state.dominantCode = code;
        ctx.markDirty();
      },
      (entry, certainty) => {
        entry.certainty = certainty;
        ctx.markDirty();
      }
    );

  const callbacks = {
    onFeatureToggle(code, checked, checkboxId) {
      ctx.markDirty();
      hideBanner(els);
      if (checked) state.selected.set(code, { certainty: "clear", subtypes: new Set() });
      else {
        state.selected.delete(code);
        if (state.dominantCode === code) state.dominantCode = "";
      }
      refreshTaxonomyViews(ctx);
      const refocus = document.getElementById(checkboxId);
      if (refocus) refocus.focus({ preventScroll: true });
    },
    onSubtypeToggle(code, entry, slug, checked) {
      ctx.markDirty();
      hideBanner(els);
      if (checked) entry.subtypes.add(slug);
      else entry.subtypes.delete(slug);
      for (const box of els.tabPanelsHost.querySelectorAll('input[type="checkbox"][data-code][data-subtype]')) {
        if (box.dataset.code === code && box.dataset.subtype === slug) box.checked = checked;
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

  els.viewpointFieldset.inert = isNonOutdoor;
  els.axisTablistWrap.inert = isNonOutdoor;
  els.layer1ScrollArea.inert = isNonOutdoor;
  els.closeupLockNotice.hidden = allowedSubset === null;

  if (isNonOutdoor) {
    state.selected.clear();
    state.dominantCode = "";
  } else if (allowedSubset !== null) {
    for (const code of state.selected.keys()) {
      if (!allowedSubset.has(code)) {
        state.selected.delete(code);
        if (state.dominantCode === code) state.dominantCode = "";
      }
    }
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
  els.batchBadge.textContent = `Batch ${item.batch}`;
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
  const bVal = els.batchFilter.value;
  const sVal = els.statusFilter.value;
  state.batchFilter = bVal;
  state.statusFilter = sVal;
  state.filtered = state.images.filter((item) => {
    if (bVal !== "all" && String(item.batch) !== bVal) return false;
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
    els.batchFilter.value = "all";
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
  };

  return {
    ...actions,
    bindControls: () => bindWorkspaceEvents(state, els, zoomCtrl, actions),
  };
}
