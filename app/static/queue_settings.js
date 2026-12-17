// Queue settings modal: live campaign coverage, dynamic batch top-up, and unfinished lease release

import { clearLocalDraft } from "/static/drafts.js";
import { fetchJson } from "/static/theme.js";

function formatAllocationSummary(allocation) {
  const n = allocation.allocated_count || 0;
  if (n === 0) return "All available images are already in your queue.";
  return `Added ${n.toLocaleString()} ${n === 1 ? "image" : "images"} to your queue.`;
}

function countSubmitted(savedByImageId) {
  return Object.values(savedByImageId || {}).filter((a) => a?.status === "submitted").length;
}

function showModalStatus(els, message, type = "ok") {
  els.settingsStatus.textContent = message;
  els.settingsStatus.className = `status-banner ${type === "ok" ? "is-ok" : "is-err"}`;
  els.settingsStatus.hidden = !message;
}

function renderSettingsSnapshot(state, els, busy = false) {
  const assigned = state.images.length;
  const labeled = countSubmitted(state.savedByImageId);
  const unfinished = Math.max(0, assigned - labeled);
  const campaignTotal = state.campaign?.image_count || assigned;
  const remainingAddable = Math.max(0, campaignTotal - assigned);

  els.settingsAssignedVal.textContent = `${assigned.toLocaleString()} ${assigned === 1 ? "image" : "images"}`;
  els.settingsLabeledVal.textContent = `${labeled.toLocaleString()} (${unfinished.toLocaleString()} left)`;

  els.addMoreCountInput.max = String(Math.max(1, remainingAddable));
  const parsed = Number.parseInt(els.addMoreCountInput.value, 10);
  if (remainingAddable > 0 && (!Number.isInteger(parsed) || parsed < 1 || parsed > remainingAddable)) {
    els.addMoreCountInput.value = String(Math.min(100, remainingAddable));
    els.addMoreCountInput.dispatchEvent(new Event("input", { bubbles: true }));
  }

  const canAdd = remainingAddable > 0;
  els.addMoreCountInput.disabled = !canAdd || busy;
  els.addMoreSubmitBtn.disabled = !canAdd || busy;
  els.addAllRemainingBtn.disabled = !canAdd || busy;
  els.addAllRemainingBtn.textContent = canAdd
    ? `Add all remaining (${remainingAddable.toLocaleString()})`
    : "All images assigned";
  els.addMoreHint.textContent = canAdd
    ? `Up to ${remainingAddable.toLocaleString()} more images available. The app chooses the highest-priority images automatically.`
    : "Every available image is already in your queue.";

  for (const btn of els.addMorePresets.querySelectorAll("button[data-add-preset]")) {
    const val = Number(btn.dataset.addPreset);
    btn.disabled = !canAdd || busy;
    btn.hidden = !canAdd || val > remainingAddable;
  }

  els.releaseUnfinishedBtn.disabled = unfinished === 0 || busy;
  els.releaseUnfinishedBtn.textContent =
    unfinished > 0
      ? `Release ${unfinished.toLocaleString()} unfinished ${unfinished === 1 ? "image" : "images"}`
      : "No unfinished images to release";
  els.releaseHint.textContent =
    `Stopping early? Release unconfirmed images so other labelers can work on them. ` +
    `Your ${labeled.toLocaleString()} confirmed ${labeled === 1 ? "label is" : "labels are"} never removed.`;
}

function resetConflictingFiltersForTarget(state, els, targetId) {
  if (!targetId) return;
  const item = state.images.find((im) => im.image_id === targetId);
  if (!item) return;
  const sVal = els.statusFilter.value;
  const isDone = state.savedByImageId[item.image_id]?.status === "submitted";
  if ((sVal === "done" && !isDone) || (sVal === "todo" && isDone)) {
    els.statusFilter.value = "all";
  }
}

async function runAllocation(state, els, hooks, payload) {
  const prevLen = state.images.length;
  const hadAllDone = countSubmitted(state.savedByImageId) >= prevLen;
  const wasEmpty = state.filtered.length === 0;
  const res = await fetchJson(
    `/api/sessions/${encodeURIComponent(state.session.session_id)}/allocate`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }
  );
  state.images = res.images || state.images;
  state.coverage = res.coverage || state.coverage;
  if (state.campaign) {
    state.campaign.assigned_count = state.images.length;
    state.campaign.remaining_unassigned_for_session = res.allocation?.remaining_available ?? 0;
  }
  const firstNewId = res.allocation?.allocated_image_ids?.[0] || null;
  const currentId = state.filtered[state.currentIndex]?.image_id || null;
  const navTarget = (hadAllDone || wasEmpty) && firstNewId ? firstNewId : currentId || firstNewId;
  if ((hadAllDone || wasEmpty) && firstNewId) {
    resetConflictingFiltersForTarget(state, els, firstNewId);
  }
  hooks.rebuildQueue(navTarget);
  const summary = formatAllocationSummary(res.allocation || {});
  showModalStatus(els, summary, "ok");
  hooks.showBanner(summary, "ok");
}

async function runReleaseUnfinished(state, els, hooks) {
  const sid = state.session.session_id;
  const prevIds = state.images.map((im) => im.image_id);
  const res = await fetchJson(
    `/api/sessions/${encodeURIComponent(sid)}/release-unfinished`,
    { method: "POST" }
  );
  state.images = res.images || [];
  state.coverage = res.coverage || state.coverage;
  const keptIds = new Set(state.images.map((im) => im.image_id));
  for (const oldId of prevIds) {
    if (!keptIds.has(oldId)) clearLocalDraft(sid, oldId);
  }
  if (state.campaign) {
    state.campaign.assigned_count = state.images.length;
    state.campaign.remaining_unassigned_for_session = Math.max(
      0,
      (state.campaign.image_count || 0) - state.images.length
    );
  }
  if (state.images.length > 0 && els.statusFilter.value === "todo") {
    els.statusFilter.value = "all";
  }
  hooks.rebuildQueue(null);
  if (state.images.length > 0 && state.filtered.length === 0) {
    els.statusFilter.value = "all";
    hooks.rebuildQueue(null);
  }
  const msg =
    `Released ${res.released_count.toLocaleString()} unfinished images back to the pool. ` +
    `Your ${res.completed_count.toLocaleString()} saved labels remain intact.`;
  showModalStatus(els, msg, "ok");
  hooks.showBanner(msg, "ok");
}

function bindSettingsModalEvents(state, els, hooks, openFn, withBusy) {
  els.openSettingsBtn.addEventListener("click", () => void openFn());
  els.addMorePresets.addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-add-preset]");
    if (!btn || btn.disabled) return;
    els.addMoreCountInput.value = btn.dataset.addPreset;
    els.addMoreCountInput.dispatchEvent(new Event("input", { bubbles: true }));
  });
  els.addMoreForm.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!els.addMoreCountInput.checkValidity()) {
      els.addMoreCountInput.dispatchEvent(new Event("invalid"));
      els.addMoreCountInput.focus();
      return;
    }
    const count = Number.parseInt(els.addMoreCountInput.value, 10);
    if (Number.isInteger(count) && count >= 1) {
      void withBusy(() => runAllocation(state, els, hooks, { count, all_remaining: false }));
    }
  });
  els.addAllRemainingBtn.addEventListener("click", () => {
    void withBusy(() => runAllocation(state, els, hooks, { all_remaining: true }));
  });
  els.releaseUnfinishedBtn.addEventListener("click", () => {
    void withBusy(async () => {
      const unfinished = Math.max(0, state.images.length - countSubmitted(state.savedByImageId));
      if (unfinished === 0) {
        showModalStatus(els, "All assigned images are already saved.", "ok");
        return;
      }
      const ok = window.confirm(
        `Release ${unfinished.toLocaleString()} unlabeled images back to the shared pool? Your saved labels will not be affected.`
      );
      if (ok) await runReleaseUnfinished(state, els, hooks);
    });
  });
}

export function createQueueSettingsController(state, els, hooks) {
  let busy = false;
  let statusReqSeq = 0;

  async function refreshLiveStatus() {
    if (!state.session) return;
    const seq = ++statusReqSeq;
    const sid = state.session.session_id;
    renderSettingsSnapshot(state, els, busy);
    try {
      const data = await fetchJson(`/api/sessions/${encodeURIComponent(sid)}/queue-status`);
      if (seq !== statusReqSeq || state.session?.session_id !== sid) return;
      state.coverage = data.coverage;
      const drifted =
        data.assigned_count !== state.images.length ||
        data.labeled_count !== countSubmitted(state.savedByImageId);
      if (drifted && !state.dirty && !state.saving && hooks.resyncWorkspace) {
        await hooks.resyncWorkspace(sid);
        if (seq !== statusReqSeq || state.session?.session_id !== sid) return;
      }
      if (state.campaign) {
        state.campaign.image_count = data.campaign_total;
        state.campaign.assigned_count = state.images.length;
        state.campaign.remaining_unassigned_for_session = Math.max(0, data.campaign_total - state.images.length);
      }
      renderSettingsSnapshot(state, els, busy);
    } catch (err) {
      if (seq === statusReqSeq) showModalStatus(els, err.message, "err");
    }
  }

  async function open() {
    if (!state.session) return;
    showModalStatus(els, "");
    renderSettingsSnapshot(state, els, busy);
    els.queueSettingsDialog.showModal();
    await refreshLiveStatus();
  }

  async function withBusy(fn) {
    if (busy || !state.session) return;
    busy = true;
    statusReqSeq += 1;
    renderSettingsSnapshot(state, els, true);
    showModalStatus(els, "");
    try {
      if (!(await hooks.confirmLeaveOrFlush())) return;
      await fn();
    } catch (err) {
      showModalStatus(els, err.message, "err");
    } finally {
      busy = false;
      renderSettingsSnapshot(state, els, false);
    }
  }

  return {
    open,
    bindEvents: () => bindSettingsModalEvents(state, els, hooks, open, withBusy),
    refreshLiveStatus,
    formatAllocationSummary,
  };
}
