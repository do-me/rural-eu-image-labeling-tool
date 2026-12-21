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
  const isSubmitted = data.saved.status === "submitted";
  if (isSubmitted) {
    state.savedByImageId[sentImageId] = data.saved;
    delete state.draftsByImageId[sentImageId];
  } else {
    state.draftsByImageId[sentImageId] = data.saved;
  }
  state.retryOperation = null;
  els.recoveryPanel.hidden = true;
  const stillUnchanged = state.editSeq === sentEditSeq;
  const stillSameImage = state.filtered[state.currentIndex]?.image_id === sentImageId;
  if (stillUnchanged) {
    clearLocalDraft(sentSessionId, sentImageId, state.localId);
    state.dirty = false;
    state.clearedNotSaved = false;
    state.localId = null;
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
  const doneTotal = countSubmitted(state.savedByImageId);
  const batchDoneMoreAvail =
    isSubmitted &&
    assignedTotal > 0 &&
    doneTotal >= assignedTotal &&
    state.campaign.remaining_unassigned_for_session > 0;

  if (state.savedByImageId[sentImageId] && stillSameImage && stillUnchanged && state.statusFilter === "todo") {
    const next = state.filtered[state.currentIndex + 1] || state.filtered[state.currentIndex - 1];
    uiHooks.rebuildQueue(next?.image_id);
    const message = next ? "Confirmed. Showing the next unconfirmed image." : "All assigned images confirmed.";
    uiHooks.showBanner(isSubmitted ? message : "Later edits saved separately as a draft. Open All to review them.", "ok");
    return;
  }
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

export function showRecovery(ctx, message, conflict) {
  const { state, els } = ctx;
  if (conflict) {
    state.conflicted = true;
    ctx.autoSave.cancel();
    els.saveNextBtn.disabled = els.saveStayBtn.disabled = true;
  }
  els.recoveryPanel.hidden = false;
  els.recoveryMessage.textContent = message;
  els.downloadEdits.onclick = () => {
    const payload = buildAnnotationPayload(state, els, "draft");
    const link = document.createElement("a");
    link.download = `edits-${payload.image_id}.json`;
    link.href = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  };
  els.loadServer.onclick = () => {
    if (state.saving || !window.confirm("Discard your edits in this tab and reload the saved version?")) return;
    ctx.autoSave.cancel();
    clearLocalDraft(state.session.session_id, state.filtered[state.currentIndex].image_id, state.localId);
    state.dirty = false;
    window.location.reload();
  };
}

function cacheEdits(state, payload) {
  const ok = saveLocalDraft(payload.session_id, payload.image_id, payload, state.localId);
  if (ok) state.localId = payload.client_request_id;
  return ok;
}

function sendOperation(ctx, operation, uiHooks) {
  const { state } = ctx;
  state.activeOperation = operation;
  state.inFlightSavePromise = postAnnotation(ctx, operation, uiHooks);
  return state.inFlightSavePromise;
}

function isCurrentTarget(state, meta) {
  return state.session?.session_id === meta.sentSessionId &&
    state.filtered[state.currentIndex]?.image_id === meta.sentImageId;
}

function handleFailure(ctx, error, operation, uiHooks) {
  const { state, els } = ctx;
  const { payload, meta } = operation;
  const retryable = !error.status || error.status >= 500 || [408, 429].includes(error.status);
  const local = meta.sentEditSeq === state.editSeq ? payload : buildAnnotationPayload(state, els, "draft");
  const cached = cacheEdits(state, local);
  const detail = cached ? "Edits cached in this browser." : "Edits exist only in this tab. Download them before leaving.";
  state.dirty = true;
  state.retryOperation = retryable ? operation : null;
  const conflict = [409, 401, 403].includes(error.status);
  showRecovery(ctx, `${error.message} ${detail}`, conflict);
  setAutoSaveIndicator(els, "Save failed", "err");
  const retry = () => {
    if (state.retryOperation !== operation || state.saving || !isCurrentTarget(state, meta)) return;
    ctx.autoSave.cancel();
    void sendOperation(ctx, operation, uiHooks);
  };
  uiHooks.showBanner(error.message, "err", retryable ? retry : null);
}

async function postAnnotation(ctx, operation, uiHooks) {
  const { state, els } = ctx;
  const { payload, meta } = operation;
  state.saving = true;
  if (!meta.isAuto) els.saveNextBtn.disabled = els.saveStayBtn.disabled = true;
  setAutoSaveIndicator(els, meta.isAuto ? "Auto-saving..." : "Saving...", "saving");
  try {
    let data;
    try {
      data = await fetchJson("/api/annotations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!data?.saved || data.saved.status !== payload.status ||
          data.saved.image_id !== payload.image_id || data.saved.revision !== payload.base_revision + 1) {
        throw new Error("Incomplete save receipt. Retry to check the stored version.");
      }
    } catch (error) {
      if (isCurrentTarget(state, meta)) handleFailure(ctx, error, operation, uiHooks);
      return false;
    }
    if (!isCurrentTarget(state, meta)) return false;
    handlePostSuccess(state, els, data, meta, uiHooks);
    return true;
  } finally {
    state.saving = false;
    state.activeOperation = null;
    state.inFlightSavePromise = null;
    els.saveNextBtn.disabled = els.saveStayBtn.disabled = !state.photoReady || state.conflicted || state.tutorialMode;
    if (isCurrentTarget(state, meta) && !state.conflicted && state.dirty &&
        state.editSeq !== meta.sentEditSeq && !state.retryOperation) {
      ctx.autoSave.schedule(50);
    }
  }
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

  const item = state.filtered[state.currentIndex];
  if (!item || state.conflicted || !state.photoReady) return false;
  if (state.saving && (isAuto || !state.activeOperation?.meta.isAuto)) return false;
  const clickedRevision = state.editSeq;
  const changedSinceClick = () => {
    if (isAuto || state.editSeq === clickedRevision) return false;
    uiHooks.showBanner("Your changes are still a draft. Review them and confirm again.", "info");
    return true;
  };
  ctx.autoSave.cancel();
  if (state.inFlightSavePromise) await state.inFlightSavePromise;
  if (state.conflicted || state.saving || state.filtered[state.currentIndex] !== item || !state.photoReady) return false;
  if (changedSinceClick()) return false;
  const retry = state.retryOperation;
  if (retry && isCurrentTarget(state, retry.meta)) {
    const ok = await sendOperation(ctx, retry, uiHooks);
    if (!ok || state.filtered[state.currentIndex] !== item) return ok;
    if (changedSinceClick()) return false;
    if (!state.dirty && (isAuto || !retry.meta.isAuto)) return true;
    ctx.autoSave.cancel();
  }
  if (isAuto && !state.dirty) return true;
  const existing = state.savedByImageId[item.image_id];
  const alreadySubmitted = existing?.status === "submitted";

  if (!isAuto && advanceNext && !state.dirty && alreadySubmitted && !state.draftsByImageId[item.image_id]) {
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
      if (assignedTotal > 0 && totalSaved >= assignedTotal && state.campaign.remaining_unassigned_for_session > 0) {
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

  const payload = { ...draftCheckPayload, status: isAuto ? "draft" : "submitted" };
  const meta = { advanceNext, isAuto, sentEditSeq, sentSessionId, sentImageId };
  return sendOperation(ctx, { payload, meta }, uiHooks);
}

export function createAutoSaveManager(state, els, runSave) {
  let timerId = null;

  function cancel() {
    if (timerId !== null) {
      window.clearTimeout(timerId);
      timerId = null;
    }
  }

  async function triggerAutoSave() {
    timerId = null;
    if (state.tutorialMode || !state.session || state.filtered.length === 0 || !state.dirty) return false;
    if (state.saving) {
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
    if (state.conflicted) return;
    const pending = state.activeOperation || state.retryOperation;
    const payload = pending?.meta.sentEditSeq === state.editSeq
      ? pending.payload : buildAnnotationPayload(state, els, "draft");
    cacheEdits(state, payload);
    if (pending || !state.photoReady || isDemoMode() || typeof navigator.sendBeacon !== "function") return;
    state.retryOperation = { payload, meta: { sentEditSeq: state.editSeq, sentImageId: payload.image_id,
      sentSessionId: payload.session_id, advanceNext: false, isAuto: true } };
    navigator.sendBeacon("/api/annotations", new Blob([JSON.stringify(payload)], { type: "application/json" }));
  }

  return { cancel, schedule, flush, flushBeacon };
}
