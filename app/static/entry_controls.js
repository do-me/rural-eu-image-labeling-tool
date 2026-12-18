// Entry form, dynamic quota preset selector, and returning-user resume prompt

import { fetchJson, storageRemove, storageSet } from "/static/theme.js";

function showEntryError(els, msg) {
  els.entryError.textContent = msg;
  els.entryError.hidden = !msg;
}

function getSelectedCampaign(state, els) {
  const cid = els.entryCampaignSelect.value || state.campaigns[0]?.id;
  return state.campaigns.find((c) => c.id === cid) || null;
}

function validateQuotaInput(input, maxN) {
  input.max = String(Math.max(1, maxN));
  if (!input.checkValidity()) {
    input.dispatchEvent(new Event("invalid"));
    input.focus();
    return null;
  }
  const parsed = Number.parseInt(input.value, 10);
  if (!Number.isInteger(parsed) || parsed < 1 || parsed > maxN) {
    input.dispatchEvent(new Event("invalid"));
    input.focus();
    return null;
  }
  return parsed;
}

function syncEntryQuotaControls(state, els) {
  const camp = getSelectedCampaign(state, els);
  if (!camp || camp.image_count <= 0) {
    els.quotaFieldGroup.hidden = true;
    els.initialQuotaInput.disabled = true;
    return;
  }
  els.quotaFieldGroup.hidden = false;
  els.initialQuotaInput.disabled = false;
  const maxN = camp.image_count;
  const defN = Math.min(camp.default_batch_size || 50, maxN);
  els.initialQuotaInput.max = String(maxN);
  els.initialQuotaInput.value = String(defN);
  els.initialQuotaInput.dispatchEvent(new Event("input", { bubbles: true }));

  els.quotaAvailabilityHint.textContent =
    `Up to ${maxN.toLocaleString()} images available. The app picks your next images automatically, and you can add more anytime in Settings.`;

  for (const btn of els.entryQuotaPresets.querySelectorAll("button[data-quota-preset]")) {
    const raw = btn.dataset.quotaPreset;
    if (raw === "all") {
      btn.textContent = `All (${maxN.toLocaleString()})`;
      btn.hidden = false;
    } else {
      btn.hidden = Number(raw) >= maxN;
    }
  }
}

async function beginSession(els, hooks, params) {
  const { campaignId, labelerName, mode, sessionId, requestedCount, allRemaining } = params;
  showEntryError(els, "");
  els.resumeBtn.disabled = true;
  els.startFreshBtn.disabled = true;
  try {
    const body = {
      campaign_id: campaignId,
      labeler_name: labelerName,
      mode,
      session_id: sessionId,
      all_remaining: Boolean(allRemaining),
    };
    if (!allRemaining && Number.isInteger(requestedCount) && requestedCount >= 1) {
      body.requested_count = requestedCount;
    }
    const data = await fetchJson("/api/sessions/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    storageSet(sessionStorage, "rl_active_session_id", data.session.session_id);
    storageSet(localStorage, "rl_last_labeler_name", data.session.labeler_name);
    await hooks.loadWorkspace(data.session.session_id, mode === "continue");
  } catch (err) {
    showEntryError(els, err.message);
  } finally {
    els.resumeBtn.disabled = false;
    els.startFreshBtn.disabled = false;
  }
}

async function submitEntryLookup(state, els, hooks, e) {
  e.preventDefault();
  showEntryError(els, "");
  const name = els.labelerNameInput.value.trim();
  const camp = getSelectedCampaign(state, els);
  const campaignId = camp?.id;
  if (!name || !campaignId) {
    showEntryError(els, !name ? "Enter your name to begin." : "No active campaign available.");
    if (!name) els.labelerNameInput.focus();
    return;
  }
  const requestedCount = !els.quotaFieldGroup.hidden
    ? validateQuotaInput(els.initialQuotaInput, camp.image_count)
    : Math.min(camp.default_batch_size || 50, camp.image_count);
  if (requestedCount === null) return;
  const allRemaining = requestedCount >= camp.image_count;

  els.entrySubmitBtn.disabled = true;
  try {
    const data = await fetchJson("/api/sessions/lookup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ campaign_id: campaignId, labeler_name: name }),
    });
    if (data.has_previous_labels && data.latest_session) {
      state.pendingLookup = { ...data, requestedCount };
      const latest = data.latest_session;
      const ts = latest.last_saved_at ? latest.last_saved_at.replace("T", " ").replace("+00:00", " UTC") : "";
      const assigned = latest.assigned_count || data.total_images;
      const unfinished = latest.unfinished_count ?? Math.max(0, assigned - latest.labeled_count);
      const batchNote =
        unfinished > 0
          ? `${unfinished.toLocaleString()} remaining in your batch`
          : "batch complete (you can add more in Settings)";
      els.returnPromptSummary.textContent =
        `Welcome back, ${data.labeler_name}. Attempt #${latest.attempt_no} has ` +
        `${latest.labeled_count.toLocaleString()} of ${assigned.toLocaleString()} assigned images labeled ` +
        `(${batchNote}${ts ? `, last saved ${ts}).` : ")."}`;
      els.freshQuotaInput.max = String(Math.max(1, data.total_images));
      els.freshQuotaInput.value = String(Math.min(requestedCount, data.total_images));
      els.freshQuotaInput.dispatchEvent(new Event("input", { bubbles: true }));
      els.entryForm.hidden = true;
      els.returnPromptBox.hidden = false;
      els.resumeBtn.focus();
    } else {
      await beginSession(els, hooks, {
        campaignId,
        labelerName: name,
        mode: "continue",
        sessionId: null,
        requestedCount,
        allRemaining,
      });
    }
  } catch (err) {
    showEntryError(els, err.message);
  } finally {
    els.entrySubmitBtn.disabled = false;
  }
}

function bindReturnAndSwitchControls(state, els, hooks, fetchActiveCampaigns) {
  els.resumeBtn.addEventListener("click", () => {
    const p = state.pendingLookup;
    if (!p) return;
    void beginSession(els, hooks, {
      campaignId: p.campaign_id,
      labelerName: p.labeler_name,
      mode: "continue",
      sessionId: p.latest_session?.session_id || null,
      requestedCount: p.requestedCount,
      allRemaining: false,
    });
  });
  els.startFreshBtn.addEventListener("click", () => {
    const p = state.pendingLookup;
    if (!p) return;
    const freshCount = validateQuotaInput(els.freshQuotaInput, p.total_images);
    if (freshCount === null) return;
    void beginSession(els, hooks, {
      campaignId: p.campaign_id,
      labelerName: p.labeler_name,
      mode: "fresh",
      sessionId: null,
      requestedCount: freshCount,
      allRemaining: freshCount >= p.total_images,
    });
  });
  els.changeNameBtn.addEventListener("click", () => {
    state.pendingLookup = null;
    els.returnPromptBox.hidden = true;
    els.entryForm.hidden = false;
    els.labelerNameInput.select();
    els.labelerNameInput.focus();
  });
  els.switchUserBtn.addEventListener("click", async () => {
    if (!(await hooks.confirmLeaveOrFlush())) return;
    hooks.cancelAutoSave();
    state.pendingLookup = null;
    state.previousSessionId = null;
    state.previousWorkspaceView = null;
    storageRemove(sessionStorage, "rl_active_session_id");
    storageRemove(sessionStorage, "rl_workspace_view");
    document.title = "Rural EU Image Labeler";
    hooks.showEntryView();
    void fetchActiveCampaigns();
  });
}

export function createEntryController(state, els, hooks) {
  async function fetchActiveCampaigns() {
    try {
      const data = await fetchJson("/api/campaigns");
      state.campaigns = data.campaigns || [];
      els.entryCampaignSelect.textContent = "";
      for (const c of state.campaigns) {
        const opt = document.createElement("option");
        opt.value = c.id;
        opt.textContent = `${c.name} (${c.image_count.toLocaleString()} images)`;
        els.entryCampaignSelect.appendChild(opt);
      }
      els.campaignPickerGroup.hidden = state.campaigns.length <= 1;
      els.entrySubmitBtn.disabled = state.campaigns.length === 0;
      syncEntryQuotaControls(state, els);
      showEntryError(
        els,
        state.campaigns.length === 0
          ? "No active labeling campaigns yet. Sign in to Admin to upload a campaign."
          : ""
      );
    } catch (err) {
      showEntryError(els, err.message);
      els.entrySubmitBtn.disabled = true;
    }
  }

  function bindControls() {
    els.entryForm.addEventListener("submit", (e) => void submitEntryLookup(state, els, hooks, e));
    els.entryCampaignSelect.addEventListener("change", () => syncEntryQuotaControls(state, els));
    els.entryQuotaPresets.addEventListener("click", (e) => {
      const btn = e.target.closest("button[data-quota-preset]");
      const camp = getSelectedCampaign(state, els);
      if (!btn || !camp) return;
      const raw = btn.dataset.quotaPreset;
      els.initialQuotaInput.value = raw === "all" ? String(camp.image_count) : raw;
      els.initialQuotaInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    bindReturnAndSwitchControls(state, els, hooks, fetchActiveCampaigns);
  }

  return {
    showEntryError: (msg) => showEntryError(els, msg),
    fetchActiveCampaigns,
    bindControls,
  };
}
