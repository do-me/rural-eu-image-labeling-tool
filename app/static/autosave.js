// Always-on auto-save scheduler, single-flight coalescing, save POST flow, and tab-close beacon

import {
  buildAnnotationPayload,
  clearLocalDraft,
  saveLocalDraft,
  validateAnnotationPayload,
} from "./drafts.js";
import { getAxisDisplayTitle } from "./taxonomy_ui.js";
import { fetchJson, isDemoMode, STAGE0_LABELS } from "./theme.js";

const PILL_CLASS_MAP = {
  ok: "badge badge-ok",
  saving: "badge badge-accent",
  err: "badge badge-err",
  muted: "badge badge-muted",
};

export function setAutoSaveIndicator(els, text, variant = "muted") {
  if (!els.autosavePill) return;
  els.autosavePill.textContent = text;
  els.autosavePill.className = PILL_CLASS_MAP[variant] || PILL_CLASS_MAP.muted;
}

export function formatTimeShort(date = new Date()) {
  return date.toTimeString().slice(0, 8);
}

function countSubmitted(savedByImageId) {
  return Object.values(savedByImageId || {}).filter((a) => a?.status === "submitted").length;
}

function handlePostSuccess(state, els, data, meta, uiHooks) {
  const { advanceNext, isAuto, sentEditSeq, sentSessionId, sentImageId } = meta;
  state.savedByImageId[sentImageId] = data.saved;
  const isSubmitted = data.saved.status === "submitted";
  const stillUnchanged = state.editSeq === sentEditSeq;
  const stillSameImage = state.filtered[state.currentIndex]?.image_id === sentImageId;
  if (stillUnchanged) {
    clearLocalDraft(sentSessionId, sentImageId);
    state.dirty = false;
    state.clearedNotSaved = false;
    state.pendingRequestId = null;
  }
  uiHooks.updateProgressUI();

  if (stillSameImage) {
    if (isSubmitted) {
      const gateLabel = STAGE0_LABELS[data.saved.stage0_usability] || data.saved.stage0_usability;
      els.savedBadge.textContent = `Confirmed (${gateLabel})`;
      els.savedBadge.className = "badge badge-ok";
      setAutoSaveIndicator(els, `${isAuto ? "Auto-saved" : "Confirmed"} ${formatTimeShort()}`, "ok");
    } else {
      els.savedBadge.textContent = "Draft (unconfirmed)";
      els.savedBadge.className = "badge badge-accent";
      setAutoSaveIndicator(els, `Draft auto-saved ${formatTimeShort()}`, "muted");
    }
  }

  const assignedTotal = state.images.length;
  const campaignTotal = state.campaign?.image_count || assignedTotal;
  const doneTotal = countSubmitted(state.savedByImageId);
  const batchDoneMoreAvail =
    isSubmitted &&
    assignedTotal > 0 &&
    doneTotal >= assignedTotal &&
    assignedTotal < campaignTotal;

  if (!isAuto && isSubmitted && advanceNext && stillUnchanged && stillSameImage && state.currentIndex < state.filtered.length - 1) {
    state.currentIndex += 1;
    uiHooks.loadCurrentImage();
    uiHooks.showBanner(
      `Confirmed ${data.saved.blind_id} (${data.total_saved} total). Loaded ${state.filtered[state.currentIndex].blind_id}.`,
      "ok"
    );
  } else if (batchDoneMoreAvail && stillSameImage) {
    uiHooks.showBanner(
      `Batch complete! All ${assignedTotal.toLocaleString()} assigned images are confirmed.`,
      "ok",
      { label: "Add more images", onClick: () => uiHooks.openQueueSettings?.() }
    );
  } else if (!isAuto && isSubmitted && stillSameImage) {
    uiHooks.showBanner(
      `Confirmed ${data.saved.blind_id} (${data.total_saved} total in Attempt #${state.session.attempt_no}).`,
      "ok"
    );
  }
}

async function postAnnotation(ctx, payload, meta, uiHooks) {
  const { state, els } = ctx;
  const { advanceNext, isAuto, sentEditSeq, sentSessionId, sentImageId, baseRevision } = meta;

  state.saving = true;
  if (!isAuto) {
    els.saveNextBtn.disabled = true;
    els.saveStayBtn.disabled = true;
  }
  setAutoSaveIndicator(els, isAuto ? "Auto-saving..." : "Saving...", "saving");

  let ok = false;
  try {
    const data = await fetchJson("/api/annotations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (state.session?.session_id !== sentSessionId) return false;
    ok = true;
    handlePostSuccess(state, els, data, meta, uiHooks);
  } catch (e) {
    if (!e.status || e.status >= 500 || e.status === 408 || e.status === 429) {
      saveLocalDraft(sentSessionId, sentImageId, payload, baseRevision);
      setAutoSaveIndicator(els, "Offline draft", "err");
      uiHooks.showBanner(`${e.message} Draft cached in browser.`, "err", () =>
        executeAnnotationSave(ctx, { advanceNext, isAuto: false }, uiHooks)
      );
    } else {
      state.pendingRequestId = null;
      setAutoSaveIndicator(els, "Save failed", "err");
      uiHooks.showBanner(e.message, "err");
    }
  } finally {
    state.saving = false;
    state.inFlightSavePromise = null;
    const hasItems = state.filtered.length > 0 && !state.tutorialMode;
    els.saveNextBtn.disabled = !hasItems;
    els.saveStayBtn.disabled = !hasItems;

    const sameTarget =
      state.session?.session_id === sentSessionId && state.filtered[state.currentIndex]?.image_id === sentImageId;
    if (sameTarget && (state.autosaveQueued || (state.dirty && state.editSeq !== sentEditSeq))) {
      state.autosaveQueued = false;
      ctx.autoSave.schedule(50);
    }
  }
  return ok;
}

function checkUnvisitedAxisNudge(state, payload, sentImageId, alreadySubmitted, uiHooks) {
  if (
    alreadySubmitted ||
    !state.requiresLayer1Gates.has(payload.stage0_usability) ||
    payload.labels.QA00 ||
    state.omissionNudgeDismissedFor === sentImageId ||
    !state.visitedTabs
  ) {
    return false;
  }
  const axes = state.taxonomy?.axes || [];
  const missingAxes = ["1", "3"]
    .filter(
      (idx) =>
        Number(idx) < axes.length &&
        !state.visitedTabs.has(idx) &&
        !(axes[Number(idx)].labels || []).some((l) => state.selected.has(l.code))
    )
    .map((idx) => ({ idx, name: getAxisDisplayTitle(axes[Number(idx)]) }));
  if (missingAxes.length === 0) return false;
  state.omissionNudgeDismissedFor = sentImageId;
  const first = missingAxes[0];
  const names = missingAxes.map((a) => a.name).join(" / ");
  uiHooks.showBanner(
    `Quick check: you haven't opened ${names} yet. Open ${first.name} or click Confirm again to submit anyway.`,
    "info",
    { label: `Open ${first.name}`, onClick: () => uiHooks.selectTab(first.idx) }
  );
  return true;
}

export async function executeAnnotationSave(ctx, options, uiHooks) {
  const { advanceNext = false, isAuto = false } = options || {};
  const { state, els } = ctx;
  if (state.tutorialMode || state.filtered.length === 0 || !state.session) return false;

  if (!isAuto) {
    ctx.autoSave.cancel();
    if (state.inFlightSavePromise) await state.inFlightSavePromise;
  } else if (state.saving) {
    state.autosaveQueued = true;
    return false;
  }

  const item = state.filtered[state.currentIndex];
  if (!item) return false;

  const existing = state.savedByImageId[item.image_id];
  const alreadySubmitted = existing?.status === "submitted";

  if (!isAuto && advanceNext && !state.dirty && alreadySubmitted) {
    const totalSaved = countSubmitted(state.savedByImageId);
    if (state.currentIndex < state.filtered.length - 1) {
      const prevBlind = item.blind_id;
      state.currentIndex += 1;
      uiHooks.loadCurrentImage();
      uiHooks.showBanner(
        `Confirmed ${prevBlind} (${totalSaved} total). Loaded ${state.filtered[state.currentIndex].blind_id}.`,
        "ok"
      );
    } else {
      const assignedTotal = state.images.length;
      const campaignTotal = state.campaign?.image_count || assignedTotal;
      if (assignedTotal > 0 && totalSaved >= assignedTotal && assignedTotal < campaignTotal) {
        uiHooks.showBanner(
          `Batch complete! All ${assignedTotal.toLocaleString()} assigned images are confirmed.`,
          "ok",
          { label: "Add more images", onClick: () => uiHooks.openQueueSettings?.() }
        );
      } else {
        uiHooks.showBanner(
          `Confirmed ${item.blind_id} (${totalSaved} total in Attempt #${state.session.attempt_no}).`,
          "ok"
        );
      }
    }
    return true;
  }

  const draftCheckPayload = buildAnnotationPayload(state, els, "submitted");
  const sentEditSeq = state.editSeq;
  const sentSessionId = state.session.session_id;
  const sentImageId = draftCheckPayload.image_id;
  const baseRevision = existing?.revision || 0;

  const prevTab = state.activeTab;
  const tabSwitcher = isAuto ? () => {} : uiHooks.selectTab;
  const cardExpander = isAuto ? null : uiHooks.expandCard;
  const err = validateAnnotationPayload(draftCheckPayload, state, els, tabSwitcher, cardExpander);
  if (!isAuto && err) {
    const wasRedirected = Boolean(err.targetTab && err.targetTab !== prevTab);
    const toastMsg = wasRedirected ? err.redirectMsg || err.msg : err.msg;
    uiHooks.showBanner(toastMsg, wasRedirected ? "info" : "err");
    if (err.focusEl) err.focusEl.focus({ preventScroll: true });
    return false;
  }

  if (!isAuto && checkUnvisitedAxisNudge(state, draftCheckPayload, sentImageId, alreadySubmitted, uiHooks)) {
    return false;
  }

  const targetStatus = isAuto ? (alreadySubmitted && !err ? "submitted" : "draft") : "submitted";
  const payload = { ...draftCheckPayload, status: targetStatus };

  const promise = postAnnotation(
    ctx,
    payload,
    { advanceNext, isAuto, sentEditSeq, sentSessionId, sentImageId, baseRevision },
    uiHooks
  );
  state.inFlightSavePromise = promise;
  return promise;
}

export function createAutoSaveManager(state, els, runSave) {
  let timerId = null;

  function cancel() {
    if (timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
    state.autosaveQueued = false;
  }

  async function triggerAutoSave() {
    timerId = null;
    if (state.tutorialMode || !state.session || state.filtered.length === 0 || !state.dirty) return false;
    if (state.saving) {
      state.autosaveQueued = true;
      return false;
    }
    return runSave({ advanceNext: false, isAuto: true });
  }

  function schedule(delayMs = 180) {
    if (timerId !== null) window.clearTimeout(timerId);
    if (state.tutorialMode || !state.session || state.filtered.length === 0) return;
    setAutoSaveIndicator(els, "Pending save...", "muted");
    timerId = window.setTimeout(() => {
      void triggerAutoSave();
    }, delayMs);
  }

  async function flush() {
    cancel();
    if (state.tutorialMode || state.clearedNotSaved) return !state.dirty;
    if (state.inFlightSavePromise) await state.inFlightSavePromise;
    cancel();
    if (state.dirty && state.session && state.filtered.length > 0) {
      await runSave({ advanceNext: false, isAuto: true });
    }
    if (state.inFlightSavePromise) await state.inFlightSavePromise;
    cancel();
    return !state.dirty;
  }

  function flushBeacon() {
    if (state.tutorialMode || state.clearedNotSaved || !state.dirty || !state.session || state.filtered.length === 0) return;
    if (timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
    const payload = buildAnnotationPayload(state, els, "draft");
    const baseRev = state.savedByImageId[payload.image_id]?.revision || 0;
    saveLocalDraft(state.session.session_id, payload.image_id, payload, baseRev);
    if (!isDemoMode() && typeof navigator.sendBeacon === "function") {
      const blob = new Blob([JSON.stringify(payload)], { type: "application/json" });
      navigator.sendBeacon("/api/annotations", blob);
    }
  }

  return { cancel, schedule, flush, flushBeacon };
}
