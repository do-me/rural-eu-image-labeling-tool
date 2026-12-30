// Always-on auto-save scheduler, ordered outbox and verified receipts

import {
  buildAnnotationPayload,
  clearLocalDraft,
  persistEdits,
  validateAnnotationPayload,
} from "./drafts.js";
import { getAxisDisplayTitle } from "./taxonomy_ui.js";
import { fetchJson, STAGE0_LABELS } from "./theme.js";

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
  const { advanceNext, isAuto, sentEditSeq, sentImageId } = meta;
  const isSubmitted = data.saved.status === "submitted";
  if (isSubmitted) {
    state.savedByImageId[sentImageId] = data.saved;
    delete state.draftsByImageId[sentImageId];
  } else {
    state.draftsByImageId[sentImageId] = data.saved;
  }

  els.recoveryPanel.hidden = true;
  const stillUnchanged = state.editSeq === sentEditSeq && !state.operations.length;
  const stillSameImage = state.filtered[state.currentIndex]?.image_id === sentImageId;
  if (stillUnchanged) {
    clearLocalDraft(state.localId);
    state.dirty = false;
    state.clearedNotSaved = false;
    state.localId = null;
    state.storageBlocked = false;
    els.layer1ScrollArea.inert = false;
  }
  uiHooks.updateProgressUI();
  if (!stillUnchanged) return;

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
    const item = state.filtered[state.currentIndex];
    const lastOp = state.operations.at(-1)?.payload;
    const basePayload = item
      ? buildAnnotationPayload(state, els, lastOp?.status || "draft")
      : lastOp || { session_id: state.session?.session_id || "", image_id: "unknown" };
    const payload = { ...basePayload, pending: state.operations };
    const link = document.createElement("a");
    link.download = `edits-${payload.image_id}.json`;
    link.href = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" }));
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 5000);
  };
  els.loadServer.onclick = () => {
    if (state.saving) return;
    if (state.authExpired && !state.storageBlocked) {
      ctx.autoSave.cancel();
      state.dirty = false;
      state.operations = [];
      window.location.reload();
      return;
    }
    if (!window.confirm("Discard your edits in this tab and reload the saved version?")) return;
    ctx.autoSave.cancel();
    clearLocalDraft(state.localId);
    state.dirty = false;
    state.operations = [];
    window.location.reload();
  };
}

export function checkpoint(ctx) {
  const { state, els } = ctx;
  state.storageBlocked = !persistEdits(state, els);
  if (!state.storageBlocked) {
    els.layer1ScrollArea.inert = false;
    return true;
  }
  showRecovery(ctx, "Storage unavailable. Trying to save directly to the server; download a backup if saving fails.", false);
  setAutoSaveIndicator(els, "Local cache unavailable", "err");
  return false;
}

function verifyReceipt(data, payload) {
  const saved = data?.saved;
  if (data?.ok !== true || !Number.isSafeInteger(data.event_id) || data.event_id < 1 ||
      data.session_id !== payload.session_id || saved?.client_request_id !== payload.client_request_id ||
      saved.status !== payload.status || saved.image_id !== payload.image_id ||
      saved.revision !== payload.base_revision + 1) {
    throw new Error("Incomplete save receipt. Retry to check the stored version.");
  }
}

async function sendFirst(ctx, uiHooks) {
  const { state, els } = ctx;
  const operation = state.operations[0];
  const { payload, seq, advanceNext } = operation;
  const isAuto = payload.status === "draft";
  setAutoSaveIndicator(els, isAuto ? "Auto-saving..." : "Saving...", "saving");
  let data;
  try {
    data = await fetchJson("/api/annotations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(45000),
    });
    verifyReceipt(data, payload);
  } catch (error) {
    const authExpired = error.status === 401;
    if (authExpired) state.authExpired = true;
    const retryable = !error.status || error.status >= 500 || [408, 429].includes(error.status);
    const detail = authExpired
      ? "Your session expired. Sign in again to resume and submit your cached edits."
      : state.storageBlocked
        ? "Download your latest changes."
        : "Edits cached in this browser.";
    showRecovery(ctx, `${error.message} ${detail}`, !retryable && !authExpired);
    if (state.storageBlocked) els.layer1ScrollArea.inert = true;
    setAutoSaveIndicator(els, authExpired ? "Sign in required" : "Save failed", "err");
    const retry = () => {
      if (state.operations[0] === operation) void ctx.autoSave.flush();
    };
    uiHooks.showBanner(
      authExpired ? "Session expired. Your edits remain cached locally; sign in again to submit." : error.message,
      "err",
      retryable ? retry : null
    );
    if (retryable) ctx.autoSave.retry();
    return false;
  }
  state.authExpired = false;
  state.operations.shift();
  handlePostSuccess(state, els, data, { advanceNext, isAuto, sentEditSeq: seq,
    sentImageId: payload.image_id }, uiHooks);
  if (state.dirty && state.session?.session_id === payload.session_id &&
      state.filtered[state.currentIndex]?.image_id === payload.image_id) checkpoint(ctx);
  return true;
}

async function drain(ctx, uiHooks) {
  const { state, els } = ctx;
  state.saving = true;
  try {
    const queue = state.operations;
    while (state.operations === queue && queue.length) {
      if (!await sendFirst(ctx, uiHooks)) return false;
    }
    if (state.operations === queue && state.dirty && !state.conflicted) ctx.autoSave.schedule(50);
    return true;
  } finally {
    state.saving = false;
    state.inFlightSavePromise = null;
    els.saveNextBtn.disabled = els.saveStayBtn.disabled = !state.photoReady || state.conflicted || state.tutorialMode;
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
  if (state.tutorialMode || !state.session || state.conflicted || !state.photoReady) return false;
  const item = state.filtered[state.currentIndex];
  if (!item) return false;
  const pending = state.operations;
  if (isAuto && !state.dirty) return true;
  if (!isAuto && !pending.some((op) => op.payload.status === "submitted" && op.seq === state.editSeq)) {
    const payload = buildAnnotationPayload(state, els);
    const prevTab = state.activeTab;
    const err = validateAnnotationPayload(payload, state, els, uiHooks.selectTab, uiHooks.expandCard);
    if (err) {
      const moved = err.targetTab && err.targetTab !== prevTab;
      uiHooks.showBanner(moved ? err.redirectMsg || err.msg : err.msg, moved ? "info" : "err");
      err.focusEl?.focus({ preventScroll: true });
      return false;
    }
    if (checkUnvisitedAxisNudge(state, payload, item.image_id, state.savedByImageId[item.image_id], uiHooks)) return false;
    if (pending.length) payload.base_revision = pending.at(-1).payload.base_revision + 1;
    pending.push({ payload, seq: state.editSeq, advanceNext });
    els.saveNextBtn.disabled = els.saveStayBtn.disabled = true;
    els.savedBadge.textContent = "Confirmation pending";
    els.savedBadge.className = "badge badge-muted";
  } else if (!pending.length) {
    pending.push({ payload: buildAnnotationPayload(state, els, "draft"), seq: state.editSeq });
  }
  state.dirty = true;
  state.clearedNotSaved = false;
  ctx.autoSave.cancel();
  checkpoint(ctx);
  if (!state.inFlightSavePromise) state.inFlightSavePromise = drain(ctx, uiHooks);
  return state.inFlightSavePromise;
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

  function retry() {
    cancel();
    timerId = window.setTimeout(triggerAutoSave, 5000);
  }

  async function flush() {
    if (state.tutorialMode || state.clearedNotSaved) return !state.dirty;
    while (state.dirty && state.session && !state.conflicted) {
      cancel();
      const ok = await (state.inFlightSavePromise || runSave({ isAuto: true }));
      if (!ok) return false;
    }
    return !state.dirty;
  }

  window.addEventListener("online", () => {
    if (state.dirty && !state.conflicted) void flush();
  });
  return { cancel, schedule, flush, retry };
}
