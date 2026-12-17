// Annotation workspace state transitions, image loading, queue filtering, and save flow

import {
  buildAnnotationPayload,
  clearLocalDraft,
  loadLocalDraft,
  saveLocalDraft,
  validateAnnotationPayload,
} from "/static/drafts.js";
import { renderTaxonomyPanels } from "/static/taxonomy_cards.js";
import {
  getSelectedRadio,
  openExemplarModal,
  renderSelectedSummary,
  setSelectedRadio,
} from "/static/taxonomy_ui.js";
import { fetchJson } from "/static/theme.js";
import { bindWorkspaceEvents } from "/static/workspace_events.js";

function showBanner(els, message, type = "ok", retryCallback = null) {
  els.statusBanner.textContent = "";
  const span = document.createElement("span");
  span.textContent = message;
  els.statusBanner.appendChild(span);
  if (retryCallback) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn btn-sm btn-secondary";
    btn.textContent = "Retry save";
    btn.addEventListener("click", retryCallback);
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
  const doneCount = Object.keys(state.savedByImageId).length;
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
  els.irrBadge.hidden = true;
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
  els.notesInput.value = "";
  state.dirty = false;
  refreshViews();
}

function populateFormFromSource(state, els, source) {
  state.selected.clear();
  state.dominantCode = "";
  els.taxonomySearch.value = "";
  if (source) {
    setSelectedRadio("stage0_usability", source.stage0_usability);
    setSelectedRadio("stage0_viewpoint", source.stage0_viewpoint || "");
    for (const [code, details] of Object.entries(source.labels || {})) {
      state.selected.set(code, {
        certainty: details.certainty || "clear",
        subtypes: new Set(details.subtypes || []),
      });
    }
    state.dominantCode = source.dominant_code || "";
    els.flagUncertain.checked = Boolean(source.flagged_uncertain);
    els.notesInput.value = source.notes || "";
  } else {
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    els.flagUncertain.checked = false;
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
  hideBanner(els);
  updateProgressUI(state, els);
  if (state.filtered.length === 0) {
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
  els.irrBadge.hidden = !item.requires_double_annotation;
  els.savedBadge.textContent = saved ? `Saved (${saved.stage0_usability.replace("PG_", "")})` : "Unlabeled";
  els.savedBadge.className = saved ? "badge badge-ok" : "badge badge-muted";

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
    showBanner(els, "Restored unsaved offline draft for this image. Click Save to commit.", "err", () =>
      saveAnnotation(ctx, false)
    );
  }
}

async function saveAnnotation(ctx, advanceNext) {
  const { state, els } = ctx;
  if (state.saving || state.filtered.length === 0) return;
  hideBanner(els);
  const payload = buildAnnotationPayload(state, els);
  const err = validateAnnotationPayload(payload, state, els, (k, s) => selectTab(state, els, k, s));
  if (err) {
    showBanner(els, err.msg, "err");
    if (err.focusEl) err.focusEl.focus();
    return;
  }

  const sentEditSeq = state.editSeq;
  const sentSessionId = state.session.session_id;
  const sentImageId = payload.image_id;
  const baseRevision = state.savedByImageId[sentImageId]?.revision || 0;

  state.saving = true;
  els.saveNextBtn.disabled = true;
  els.saveStayBtn.disabled = true;
  try {
    const data = await fetchJson("/api/annotations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (state.session?.session_id !== sentSessionId) return;

    state.savedByImageId[sentImageId] = data.saved;
    const stillUnchanged = state.editSeq === sentEditSeq;
    const stillSameImage = state.filtered[state.currentIndex]?.image_id === sentImageId;
    if (stillUnchanged) {
      clearLocalDraft(sentSessionId, sentImageId);
      state.dirty = false;
      state.pendingRequestId = null;
    }
    updateProgressUI(state, els);

    if (advanceNext && stillUnchanged && stillSameImage && state.currentIndex < state.filtered.length - 1) {
      state.currentIndex += 1;
      loadCurrentImage(ctx);
      showBanner(
        els,
        `Saved ${data.saved.blind_id} (${data.total_saved} total). Loaded ${state.filtered[state.currentIndex].blind_id}.`,
        "ok"
      );
    } else if (stillSameImage) {
      els.savedBadge.textContent = `Saved (${data.saved.stage0_usability.replace("PG_", "")})`;
      els.savedBadge.className = "badge badge-ok";
      showBanner(
        els,
        `Saved ${data.saved.blind_id} (${data.total_saved} total in Attempt #${state.session.attempt_no}).`,
        "ok"
      );
    }
  } catch (e) {
    if (!e.status || e.status >= 500 || e.status === 408 || e.status === 429) {
      saveLocalDraft(sentSessionId, sentImageId, payload, baseRevision);
      showBanner(els, `${e.message} Draft cached in browser.`, "err", () => saveAnnotation(ctx, advanceNext));
    } else {
      state.pendingRequestId = null;
      showBanner(els, e.message, "err");
    }
  } finally {
    state.saving = false;
    const hasItems = state.filtered.length > 0;
    els.saveNextBtn.disabled = !hasItems;
    els.saveStayBtn.disabled = !hasItems;
  }
}

function rebuildQueue(ctx, targetImageId = null) {
  const { state, els } = ctx;
  const bVal = els.batchFilter.value;
  const sVal = els.statusFilter.value;
  state.batchFilter = bVal;
  state.statusFilter = sVal;
  state.filtered = state.images.filter((item) => {
    if (bVal !== "all" && String(item.batch) !== bVal) return false;
    const isDone = Boolean(state.savedByImageId[item.image_id]);
    if (sVal === "todo" && isDone) return false;
    if (sVal === "done" && !isDone) return false;
    if (sVal === "irr" && !item.requires_double_annotation) return false;
    return true;
  });
  const idx = targetImageId ? state.filtered.findIndex((i) => i.image_id === targetImageId) : 0;
  state.currentIndex = idx >= 0 ? idx : 0;
  loadCurrentImage(ctx);
}

function jumpToBlindId(ctx) {
  const { state, els } = ctx;
  if (state.saving) return;
  const raw = els.jumpInput.value.trim();
  if (!raw || !ctx.confirmLeaveIfDirty()) return;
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
  showBanner(els, `Image "${raw}" not found in this campaign.`, "err");
}

export function createWorkspaceController(state, els, zoomCtrl) {
  const ctx = {
    state,
    els,
    markDirty() {
      state.editSeq += 1;
      state.dirty = true;
      state.pendingRequestId = null;
    },
    confirmLeaveIfDirty() {
      return !state.dirty || window.confirm("You have unsaved edits on this image. Discard them and move on?");
    },
  };

  const actions = {
    applyStage0Locking: () => applyStage0Locking(ctx),
    confirmLeaveIfDirty: () => ctx.confirmLeaveIfDirty(),
    hideBanner: () => hideBanner(els),
    jumpToBlindId: () => jumpToBlindId(ctx),
    markDirty: () => ctx.markDirty(),
    moveImage: (delta) => {
      if (state.saving) return;
      const nextIdx = state.currentIndex + delta;
      if (nextIdx < 0 || nextIdx >= state.filtered.length || !ctx.confirmLeaveIfDirty()) return;
      state.currentIndex = nextIdx;
      loadCurrentImage(ctx);
    },
    rebuildQueue: (targetId) => rebuildQueue(ctx, targetId),
    refreshTaxonomyViews: () => refreshTaxonomyViews(ctx),
    saveAnnotation: (advanceNext) => saveAnnotation(ctx, advanceNext),
    selectTab: (k, scroll) => selectTab(state, els, k, scroll),
    showBanner: (msg, type) => showBanner(els, msg, type),
  };

  return {
    ...actions,
    bindControls: () => bindWorkspaceEvents(state, els, zoomCtrl, actions),
  };
}
