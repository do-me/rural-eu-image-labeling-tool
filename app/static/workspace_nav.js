// Workspace tab switching, progress readout, image loading, and class-jump navigation

import { setAutoSaveIndicator, showRecovery } from "./autosave.js";
import {
  restoreOperations,
  loadLocalDraft,
  populateFormFromSource,
  resetEmptyWorkspace,
} from "./drafts.js";
import { getTabOrder } from "./taxonomy_ui.js";
import { STAGE0_LABELS } from "./theme.js";
import { syncUrlState } from "./url_state.js";

export function getEnabledTabOrder(state) {
  return getTabOrder(state).filter((k) => !document.getElementById(`tab-${k}`)?.disabled);
}

function revealTabHorizontally(tablist, tab) {
  if (!tablist || !tab) return;
  const listRect = tablist.getBoundingClientRect();
  const tabRect = tab.getBoundingClientRect();
  if (listRect.width <= 0 || tabRect.width <= 0) return;
  if (tabRect.left < listRect.left) {
    tablist.scrollLeft -= listRect.left - tabRect.left + 8;
  } else if (tabRect.right > listRect.right) {
    tablist.scrollLeft += tabRect.right - listRect.right + 8;
  }
}

export function selectTab(state, els, tabKey, shouldScrollTab = true, hooks = null) {
  const key = String(tabKey);
  const targetTabBtn = document.getElementById(`tab-${key}`);
  if (!document.getElementById(`panel-${key}`) || targetTabBtn?.disabled) return;
  const prevTab = state.activeTab;

  let closedDrawer = false;
  if (state.expandedCardCode && prevTab !== key) {
    state.expandedCardCode = null;
    closedDrawer = true;
  }

  state.activeTab = key;
  if (state.visitedTabs) {
    if (key === "all") {
      (state.taxonomy?.axes || []).forEach((_, idx) => state.visitedTabs.add(String(idx)));
    } else {
      state.visitedTabs.add(key);
    }
  }
  for (const tab of els.axisTablist.querySelectorAll(".axis-tab")) {
    const isActive = tab.dataset.axisIdx === key;
    tab.setAttribute("aria-selected", String(isActive));
    tab.tabIndex = isActive ? 0 : -1;
    if (tab.dataset.axisIdx !== "all" && tab.dataset.axisIdx !== "summary") {
      tab.classList.toggle("is-visited", Boolean(state.visitedTabs?.has(tab.dataset.axisIdx)));
    }
    const panel = document.getElementById(`panel-${tab.dataset.axisIdx}`);
    if (panel) panel.hidden = isActive ? false : "until-found";
    if (isActive) {
      if (shouldScrollTab) tab.scrollIntoView({ block: "nearest", inline: "nearest" });
      else revealTabHorizontally(els.axisTablist, tab);
    }
  }
  if (prevTab !== key) els.layer1ScrollArea.scrollTop = 0;
  if (closedDrawer) {
    if (hooks?.onDrawerClosed) {
      hooks.onDrawerClosed();
    } else {
      if (els.subtypeDrawer) {
        els.subtypeDrawer.hidden = true;
        els.subtypeDrawer.dataset.code = "";
        els.subtypeDrawer.textContent = "";
      }
      els.layer1ScrollArea?.classList.remove("is-subtype-focus");
      for (const card of document.querySelectorAll(".tax-card[inert], .tax-card.is-drawer-active")) {
        card.inert = false;
        card.classList.remove("is-drawer-active");
      }
    }
  }
  if (els.subtypeDrawer) {
    els.subtypeDrawer.classList.toggle("is-tab-hidden", key === "stage0" || key === "summary");
  }
  if (key === "stage0" || key === "summary") {
    els.layer1ScrollArea?.classList.remove("is-subtype-focus");
  }
  const order = getEnabledTabOrder(state);
  const pos = order.indexOf(key);
  els.prevAxisBtn.disabled = key !== "all" && pos <= 0;
  els.nextAxisBtn.disabled = order.length === 0 || key === order[order.length - 1];
  syncUrlState(state);
}

export function updateProgressUI(state, els) {
  const total = state.images.length;
  if (state.tutorialMode) {
    const pos = Math.min(total, state.currentIndex + 1);
    els.progressBar.max = Math.max(total, 1);
    els.progressBar.value = pos;
    els.progressBar.textContent = `${pos} / ${total}`;
    els.savedStats.textContent = `Example ${pos} / ${total}`;
    els.positionLabel.textContent = `Tutorial #${pos} / ${total}`;
    return;
  }
  const doneCount = Object.values(state.savedByImageId).filter((a) => a?.status === "submitted").length;
  const pct = ((100 * doneCount) / Math.max(total, 1)).toFixed(1);
  els.progressBar.max = Math.max(total, 1);
  els.progressBar.value = doneCount;
  els.progressBar.textContent = `${pct}%`;
  els.savedStats.textContent = `${doneCount.toLocaleString()} / ${total.toLocaleString()} (${pct}%)`;
  els.positionLabel.textContent =
    state.filtered.length === 0 ? "0 in filter" : `#${state.currentIndex + 1} / ${state.filtered.length.toLocaleString()}`;
}

export function jumpToClassCode(ctx, code, expandIfSubtypes, refreshTaxonomyViews) {
  const { state, els } = ctx;
  const meta = state.labelIndex.get(code);
  if (!meta) return;
  if (els.rulesDialog.open) els.rulesDialog.close();
  if (state.exclusiveFallbackCodes?.has(code)) {
    selectTab(state, els, "summary", true, {
      onDrawerClosed: () => refreshTaxonomyViews(ctx),
    });
    els.qa00FooterBtn?.focus();
    return;
  }
  if (document.getElementById(`tab-${meta._axisIdx}`)?.disabled) {
    ctx.toast.show("Switch Scene & View to an outdoor scene to view Layer 1 feature cards.", "info");
    return;
  }
  if (els.taxonomySearch.value.trim()) {
    els.taxonomySearch.value = "";
    state.tabBeforeSearch = null;
  }
  state.expandedCardCode =
    expandIfSubtypes && state.selected.has(code) && meta.subtypes?.length ? code : null;
  selectTab(state, els, String(meta._axisIdx));
  if (expandIfSubtypes && state.selected.has(code) && meta.subtypes?.length) {
    state.expandedCardCode = code;
  }
  refreshTaxonomyViews(ctx);
  window.requestAnimationFrame(() => {
    const panel = document.getElementById(`panel-${meta._axisIdx}`);
    const card = panel?.querySelector(`[data-card-code="${CSS.escape(code)}"]`);
    if (card) {
      card.scrollIntoView({ behavior: "smooth", block: "center" });
      card.classList.remove("is-jump-highlight");
      void card.offsetWidth;
      card.classList.add("is-jump-highlight");
      window.setTimeout(() => card.classList.remove("is-jump-highlight"), 1900);
    }
  });
}

let activePhotoObjectUrl = null;
let preloadedPhoto = { url: null, objectUrl: null, controller: null };

function clearPreloadedPhoto() {
  if (preloadedPhoto.controller) preloadedPhoto.controller.abort();
  if (preloadedPhoto.objectUrl) URL.revokeObjectURL(preloadedPhoto.objectUrl);
  preloadedPhoto = { url: null, objectUrl: null, controller: null };
}

export function clearAllPhotoObjectUrls() {
  clearPreloadedPhoto();
  if (activePhotoObjectUrl) {
    URL.revokeObjectURL(activePhotoObjectUrl);
    activePhotoObjectUrl = null;
  }
}

function preloadNextPhoto(nextUrl) {
  if (!nextUrl || preloadedPhoto.url === nextUrl) return;
  clearPreloadedPhoto();
  if (!nextUrl.startsWith("/api/")) {
    const img = new Image();
    img.src = nextUrl;
    return;
  }
  const controller = new AbortController();
  preloadedPhoto = { url: nextUrl, objectUrl: null, controller };
  fetch(nextUrl, { credentials: "same-origin", priority: "low", signal: controller.signal })
    .then((resp) => (resp.ok ? resp.blob() : null))
    .then((blob) => {
      if (preloadedPhoto.controller !== controller) return;
      if (!blob) {
        clearPreloadedPhoto();
        return;
      }
      preloadedPhoto.objectUrl = URL.createObjectURL(blob);
    })
    .catch((err) => {
      if (preloadedPhoto.controller === controller && err?.name !== "AbortError") {
        clearPreloadedPhoto();
      }
    });
}

function requestPhoto(ctx, item) {
  const { state, els } = ctx;
  const sequence = ++state.photoSequence;
  const current = () => sequence === state.photoSequence && state.filtered[state.currentIndex] === item;
  state.photoReady = false;
  els.saveStayBtn.disabled = els.saveNextBtn.disabled = true;
  ctx.photoStage.setEnabled(false);
  els.retryPhoto.hidden = true;
  els.activePhoto.style.maxInlineSize = "";
  els.activePhoto.style.maxBlockSize = "";
  if (activePhotoObjectUrl) {
    URL.revokeObjectURL(activePhotoObjectUrl);
    activePhotoObjectUrl = null;
  }
  if (preloadedPhoto.url === item.url && preloadedPhoto.objectUrl) {
    activePhotoObjectUrl = preloadedPhoto.objectUrl;
    preloadedPhoto = { url: null, objectUrl: null, controller: null };
    els.activePhoto.src = activePhotoObjectUrl;
  } else {
    els.activePhoto.src = item.url;
  }
  els.activePhoto.decode().then(() => {
    if (!current()) return;
    state.photoReady = true;
    ctx.photoStage.setEnabled(true);
    els.saveStayBtn.disabled = els.saveNextBtn.disabled = state.tutorialMode || state.saving || state.conflicted;
    if (state.dirty && !state.conflicted && !state.clearedNotSaved) ctx.autoSave.schedule();
  }, () => {
    if (!current()) return;
    if (state.dirty) showRecovery(ctx, "Photo unavailable. Retry the photo or download your edits before discarding.", false);
    els.retryPhoto.hidden = false;
    els.retryPhoto.onclick = () => requestPhoto(ctx, item);
    ctx.toast.show(`Photo unavailable. Retry or report ID ${item.blind_id} to your administrator.`, "err");
  });
}

function renderViewerHeaderAndImage(ctx, item, saved) {
  const { state, els, crossRefs } = ctx;
  const isTutorial = Boolean(state.tutorialMode);
  els.blindIdBadge.textContent = item.blind_id;
  if (isTutorial) {
    els.savedBadge.textContent = `Example ${state.currentIndex + 1} of ${state.filtered.length}`;
    els.savedBadge.className = "badge badge-accent";
    els.tutorialItemTitle.textContent = `${item.blind_id}: ${item.title}`;
    crossRefs.renderRichText(els.tutorialRationale, item.rationale || "", null);
  } else if (saved?.verification_pending) {
    els.savedBadge.textContent = "Local copy saved. GitHub verification pending.";
    els.savedBadge.className = "badge badge-accent";
  } else if (saved?.status === "submitted") {
    const gateLabel = STAGE0_LABELS[saved.stage0_usability] || saved.stage0_usability;
    els.savedBadge.textContent = `Confirmed (${gateLabel})`;
    els.savedBadge.className = "badge badge-ok";
  } else if (saved) {
    els.savedBadge.textContent = "Draft (unconfirmed)";
    els.savedBadge.className = "badge badge-accent";
  } else {
    els.savedBadge.textContent = "Unlabeled";
    els.savedBadge.className = "badge badge-muted";
  }

  requestPhoto(ctx, item);
  els.activePhoto.alt = `Rural European scene ${item.blind_id}`;
  if (els.activePhotoLicense) {
    const lic = String(item.license_info || "").trim();
    els.activePhotoLicense.textContent = lic
      ? (lic.startsWith("License:") ? lic : `License: ${lic}`)
      : "License: Open-license archive (author and location blinded during coding)";
    els.activePhotoLicense.hidden = false;
  }
  document.title = isTutorial
    ? `Tutorial ${item.blind_id} - Rural EU Labeler`
    : `${item.blind_id} - ${state.campaign.name}`;
  els.prevBtn.disabled = state.currentIndex <= 0;
  els.nextBtn.disabled = state.currentIndex >= state.filtered.length - 1;
}

export function loadCurrentImage(ctx, initialTab, hooks) {
  const { state, els } = ctx;
  ctx.autoSave.cancel();
  state.conflicted = false;
  state.operations = [];
  state.storageBlocked = false;
  state.photoReady = false;
  state.localId = null;
  els.recoveryPanel.hidden = true;
  els.retryPhoto.hidden = true;
  updateProgressUI(state, els);
  if (state.filtered.length === 0) {
    setAutoSaveIndicator(els, "Auto-save on", "muted");
    state.tabBeforeSearch = null;
    clearAllPhotoObjectUrls();
    if (els.activePhotoLicense) {
      els.activePhotoLicense.textContent = "";
      els.activePhotoLicense.hidden = true;
    }
    ctx.photoStage?.setEnabled(false);
    resetEmptyWorkspace(state, els, () => hooks.refreshTaxonomyViews());
    syncUrlState(state);
    return;
  }

  const item = state.filtered[state.currentIndex];
  const isTutorial = Boolean(state.tutorialMode);
  state.tabBeforeSearch = null;
  if (els.layer1ScrollArea) els.layer1ScrollArea.inert = false;
  if (els.axisTablist) els.axisTablist.inert = false;
  if (els.taxonomySearchBar) els.taxonomySearchBar.inert = false;
  if (els.resetBtn) els.resetBtn.disabled = isTutorial;
  const saved = isTutorial ? item.annotation : state.draftsByImageId[item.image_id] || state.savedByImageId[item.image_id];
  const draft = isTutorial ? null : loadLocalDraft(state.session.session_id, item.image_id);
  const useDraft = Boolean(draft);
  state.operations = restoreOperations(state, draft);
  if (draft?.conflict || (draft && !state.operations.length && (draft.base_revision || 0) !== (saved?.revision || 0))) {
    showRecovery(ctx, "The server has a different revision. Download your edits before reloading.", true);
  }

  renderViewerHeaderAndImage(ctx, item, saved);
  populateFormFromSource(state, els, useDraft ? draft : saved);
  if (els.historicArchival) els.historicArchival.disabled = isTutorial;
  if (els.flagUncertain) els.flagUncertain.disabled = isTutorial;
  if (els.unmappedFeature) els.unmappedFeature.disabled = isTutorial;
  if (els.notesInput) els.notesInput.disabled = isTutorial;

  state.visitedTabs = new Set(["stage0"]);
  state.omissionNudgeDismissedFor = null;
  const source = draft || saved;
  state.imageOpenedAt = Date.now() - (source?.status === "draft" ? source.elapsed_ms || 0 : 0);
  state.dirty = useDraft;
  state.clearedNotSaved = false;

  hooks.applyStage0Locking();
  const defaultTutorialTab = state.nonOutdoorGates.has(saved?.stage0_usability) ? "stage0" : "summary";
  const desiredTab =
    initialTab && document.getElementById(`panel-${initialTab}`)
      ? initialTab
      : isTutorial
        ? defaultTutorialTab
        : "stage0";
  const safeTab = document.getElementById(`tab-${desiredTab}`)?.disabled ? "stage0" : desiredTab;
  selectTab(state, els, safeTab, false);

  const nextItem = state.filtered[state.currentIndex + 1];
  if (nextItem) preloadNextPhoto(nextItem.url);
  else clearPreloadedPhoto();
  showSaveState(ctx, isTutorial, useDraft, saved);
}

function showSaveState(ctx, isTutorial, useDraft, saved) {
  const { state, els, toast } = ctx;
  if (isTutorial) {
    setAutoSaveIndicator(els, "Read-only tutorial", "muted");
  } else if (state.conflicted) {
    setAutoSaveIndicator(els, "Conflicting edits", "err");
  } else if (saved?.verification_pending && !useDraft) {
    setAutoSaveIndicator(els, "GitHub verification pending", "err");
  } else if (useDraft) {
    setAutoSaveIndicator(els, "Restored draft", "err");
    if (state.operations.some((op) => op.payload.status === "submitted")) {
      els.savedBadge.textContent = "Confirmation pending";
      els.savedBadge.className = "badge badge-muted";
      setAutoSaveIndicator(els, "Checking pending confirmation", "saving");
    } else {
      toast.show("Restored local edits. Click Confirm to finalize.", "info");
    }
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

export async function confirmLeaveOrFlush(ctx) {
  const { state } = ctx;
  if (state.tutorialMode) return true;
  if (state.clearedNotSaved && !state.operations.length) {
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
  ctx.toast.show("Resolve the pending save or download and discard your changes before leaving.", "err");
  return false;
}
