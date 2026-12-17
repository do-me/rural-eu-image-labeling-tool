// Rural EU Image Labeling Tool entry screen, session management, and annotation workflow

import {
  buildDynamicTabs,
  getSelectedRadio,
  openExemplarModal,
  renderRulesModal,
  renderSelectedSummary,
  renderStage0Options,
  renderTaxonomyPanels,
  setSelectedRadio,
} from "/static/taxonomy_ui.js";
import {
  fetchJson,
  initThemeControls,
  storageGet,
  storageRemove,
  storageSet,
} from "/static/theme.js";
import { bindDialogLightDismiss, createZoomController } from "/static/zoom.js";

function generateRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
}

function draftKey(sessionId, imageId) {
  return `rl_draft:${sessionId}:${imageId}`;
}

function saveLocalDraft(sessionId, imageId, payload) {
  storageSet(localStorage, draftKey(sessionId, imageId), JSON.stringify({ ...payload, draft_saved_at: new Date().toISOString() }));
}

function loadLocalDraft(sessionId, imageId) {
  const raw = storageGet(localStorage, draftKey(sessionId, imageId));
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

function clearLocalDraft(sessionId, imageId) {
  storageRemove(localStorage, draftKey(sessionId, imageId));
}

const state = {
  campaigns: [],
  pendingLookup: null,
  session: null,
  campaign: null,
  taxonomy: null,
  nonOutdoorGates: new Set(),
  restrictedGates: new Map(),
  requiresLayer1Gates: new Set(),
  requiredSubtypeParents: new Set(),
  defaultUsabilityCode: "",
  defaultViewpointCode: "",
  exemplars: {},
  labelIndex: new Map(),
  images: [],
  filtered: [],
  currentIndex: 0,
  savedByImageId: {},
  selected: new Map(),
  dominantCode: "",
  activeTab: "0",
  showExamples: storageGet(localStorage, "rl_show_examples") !== "false",
  imageOpenedAt: Date.now(),
  saving: false,
  dirty: false,
  pendingRequestId: null,
};

const els = {
  entryView: document.getElementById("entryView"),
  workspaceView: document.getElementById("workspaceView"),
  entryForm: document.getElementById("entryForm"),
  entryError: document.getElementById("entryError"),
  labelerNameInput: document.getElementById("labelerNameInput"),
  campaignPickerGroup: document.getElementById("campaignPickerGroup"),
  entryCampaignSelect: document.getElementById("entryCampaignSelect"),
  entrySubmitBtn: document.getElementById("entrySubmitBtn"),
  returnPromptBox: document.getElementById("returnPromptBox"),
  returnPromptSummary: document.getElementById("returnPromptSummary"),
  resumeBtn: document.getElementById("resumeBtn"),
  startFreshBtn: document.getElementById("startFreshBtn"),
  changeNameBtn: document.getElementById("changeNameBtn"),

  campaignTitle: document.getElementById("campaignTitle"),
  labelerPill: document.getElementById("labelerPill"),
  positionLabel: document.getElementById("positionLabel"),
  progressBar: document.getElementById("progressBar"),
  savedStats: document.getElementById("savedStats"),
  batchFilter: document.getElementById("batchFilter"),
  statusFilter: document.getElementById("statusFilter"),
  openRulesBtn: document.getElementById("openRulesBtn"),
  switchUserBtn: document.getElementById("switchUserBtn"),

  blindIdBadge: document.getElementById("blindIdBadge"),
  batchBadge: document.getElementById("batchBadge"),
  savedBadge: document.getElementById("savedBadge"),
  irrBadge: document.getElementById("irrBadge"),
  jumpInput: document.getElementById("jumpInput"),
  jumpBtn: document.getElementById("jumpBtn"),
  prevBtn: document.getElementById("prevBtn"),
  nextBtn: document.getElementById("nextBtn"),
  zoomBtn: document.getElementById("zoomBtn"),
  activePhotoBtn: document.getElementById("activePhotoBtn"),
  activePhoto: document.getElementById("activePhoto"),

  usabilityOptions: document.getElementById("usabilityOptions"),
  viewpointFieldset: document.getElementById("viewpointFieldset"),
  viewpointOptions: document.getElementById("viewpointOptions"),
  selectedCountBadge: document.getElementById("selectedCountBadge"),
  selectedList: document.getElementById("selectedList"),
  dominantNone: document.getElementById("dominant_none"),

  annotationForm: document.getElementById("annotationForm"),
  layer1Heading: document.getElementById("layer1-heading"),
  axesSummaryText: document.getElementById("axesSummaryText"),
  examplesSwitch: document.getElementById("examplesSwitch"),
  taxonomySearch: document.getElementById("taxonomySearch"),
  axisTablistWrap: document.getElementById("axisTablistWrap"),
  axisTablist: document.getElementById("axisTablist"),
  tabPanelsHost: document.getElementById("tabPanelsHost"),
  layer1ScrollArea: document.getElementById("layer1ScrollArea"),
  statusBanner: document.getElementById("statusBanner"),
  closeupLockNotice: document.getElementById("closeupLockNotice"),
  flagUncertain: document.getElementById("flagUncertain"),
  notesInput: document.getElementById("notesInput"),
  prevAxisBtn: document.getElementById("prevAxisBtn"),
  nextAxisBtn: document.getElementById("nextAxisBtn"),
  resetBtn: document.getElementById("resetBtn"),
  saveStayBtn: document.getElementById("saveStayBtn"),
  saveNextBtn: document.getElementById("saveNextBtn"),

  exemplarDialog: document.getElementById("exemplarDialog"),
  exemplarDialogTitle: document.getElementById("exemplarDialogTitle"),
  exemplarDialogSub: document.getElementById("exemplarDialogSub"),
  exemplarDefinition: document.getElementById("exemplarDefinition"),
  exemplarCompass: document.getElementById("exemplarCompass"),
  exemplarGallery: document.getElementById("exemplarGallery"),
  rulesDialog: document.getElementById("rulesDialog"),
  rulesList: document.getElementById("rulesList"),

  lightboxDialog: document.getElementById("lightboxDialog"),
  lightboxTitle: document.getElementById("lightboxTitle"),
  lightboxImg: document.getElementById("lightboxImg"),
  zoomViewport: document.getElementById("zoomViewport"),
  zoomOutBtn: document.getElementById("zoomOutBtn"),
  zoomInBtn: document.getElementById("zoomInBtn"),
  zoomResetBtn: document.getElementById("zoomResetBtn"),
  zoomReadout: document.getElementById("zoomReadout"),
};

const zoomCtrl = createZoomController({
  dialog: els.lightboxDialog,
  title: els.lightboxTitle,
  img: els.lightboxImg,
  viewport: els.zoomViewport,
  zoomOutBtn: els.zoomOutBtn,
  zoomInBtn: els.zoomInBtn,
  zoomResetBtn: els.zoomResetBtn,
  zoomReadout: els.zoomReadout,
});

function showEntryError(msg) {
  els.entryError.textContent = msg;
  els.entryError.hidden = !msg;
}

function showBanner(message, type = "ok", retryCallback = null) {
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

function hideBanner() {
  els.statusBanner.hidden = true;
  els.statusBanner.textContent = "";
}

function markDirty() {
  state.dirty = true;
  state.pendingRequestId = null;
}

function confirmLeaveIfDirty() {
  if (!state.dirty) return true;
  return window.confirm("You have unsaved edits on this image. Discard them and move on?");
}

function showEntryView() {
  state.dirty = false;
  els.workspaceView.hidden = true;
  els.entryView.hidden = false;
  document.body.classList.remove("studio-body");
  document.body.classList.add("page-scroll");
  els.returnPromptBox.hidden = true;
  els.entryForm.hidden = false;
  els.labelerNameInput.focus();
}

function showWorkspaceView() {
  els.entryView.hidden = true;
  els.workspaceView.hidden = false;
  document.body.classList.remove("page-scroll");
  document.body.classList.add("studio-body");
}

function selectTab(tabKey, shouldScrollTab = true) {
  state.activeTab = String(tabKey);
  const tabs = els.axisTablist.querySelectorAll(".axis-tab");
  for (const tab of tabs) {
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

const taxonomyCallbacks = {
  onFeatureToggle(code, checked, checkboxId) {
    markDirty();
    hideBanner();
    if (checked) {
      state.selected.set(code, { certainty: "clear", subtypes: new Set() });
    } else {
      state.selected.delete(code);
      if (state.dominantCode === code) state.dominantCode = "";
    }
    refreshTaxonomyViews();
    const refocus = document.getElementById(checkboxId);
    if (refocus) refocus.focus({ preventScroll: true });
  },
  onSubtypeToggle(entry, slug, checked) {
    markDirty();
    hideBanner();
    if (checked) entry.subtypes.add(slug);
    else entry.subtypes.delete(slug);
    refreshSelectedView();
  },
  onExpandExemplar(code) {
    openExemplarModal(state, els, code);
  },
};

function refreshSelectedView() {
  renderSelectedSummary(
    state,
    els,
    (code) => {
      state.dominantCode = code;
      markDirty();
    },
    (entry, certainty) => {
      entry.certainty = certainty;
      markDirty();
    }
  );
}

function refreshTaxonomyViews() {
  renderTaxonomyPanels(state, els, els.taxonomySearch.value, taxonomyCallbacks);
  refreshSelectedView();
}

function applyStage0Locking() {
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
    if (state.taxonomy.axes.length >= 5) selectTab("4");
  }
  refreshTaxonomyViews();
}

function updateProgressUI() {
  const total = state.images.length;
  const doneCount = Object.keys(state.savedByImageId).length;
  const pct = ((100 * doneCount) / Math.max(total, 1)).toFixed(1);
  els.progressBar.max = Math.max(total, 1);
  els.progressBar.value = doneCount;
  els.progressBar.textContent = `${pct}%`;
  els.savedStats.textContent = `${doneCount.toLocaleString()} / ${total.toLocaleString()} (${pct}%)`;
  els.positionLabel.textContent =
    state.filtered.length === 0
      ? "0 in filter"
      : `#${state.currentIndex + 1} / ${state.filtered.length.toLocaleString()}`;
}

function resetEmptyWorkspaceState() {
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
  refreshTaxonomyViews();
}

function loadCurrentImage() {
  hideBanner();
  updateProgressUI();
  if (state.filtered.length === 0) {
    resetEmptyWorkspaceState();
    return;
  }

  const item = state.filtered[state.currentIndex];
  const saved = state.savedByImageId[item.image_id];
  const draft = loadLocalDraft(state.session.session_id, item.image_id);
  const useDraft = Boolean(
    draft && (!saved || !saved.updated_at || (draft.draft_saved_at || "") >= saved.updated_at)
  );
  if (draft && !useDraft) clearLocalDraft(state.session.session_id, item.image_id);

  els.blindIdBadge.textContent = item.blind_id;
  els.batchBadge.textContent = `Batch ${item.batch}`;
  els.irrBadge.hidden = !item.requires_double_annotation;
  els.savedBadge.textContent = saved ? `Saved (${saved.stage0_usability.replace("PG_", "")})` : "Unlabeled";
  els.savedBadge.className = saved ? "badge badge-ok" : "badge badge-muted";

  els.activePhoto.src = item.url;
  els.activePhoto.alt = `Rural European scene ${item.blind_id}`;
  document.title = `${item.blind_id} - ${state.campaign.name}`;

  els.prevBtn.disabled = state.currentIndex <= 0;
  els.nextBtn.disabled = state.currentIndex >= state.filtered.length - 1;
  els.zoomBtn.disabled = false;
  els.activePhotoBtn.disabled = false;
  els.saveStayBtn.disabled = false;
  els.saveNextBtn.disabled = false;

  state.selected.clear();
  state.dominantCode = "";
  els.taxonomySearch.value = "";

  const source = useDraft ? draft : saved;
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

  state.imageOpenedAt = Date.now();
  state.dirty = useDraft;
  state.pendingRequestId = useDraft ? draft.client_request_id || null : null;
  selectTab("0", false);
  applyStage0Locking();

  const nextItem = state.filtered[state.currentIndex + 1];
  if (nextItem) {
    const preload = new Image();
    preload.src = nextItem.url;
  }

  if (useDraft) {
    showBanner("Restored unsaved offline draft for this image. Click Save to commit.", "err", () => saveAnnotation(false));
  }
}

function rebuildQueue(targetImageId = null) {
  const bVal = els.batchFilter.value;
  const sVal = els.statusFilter.value;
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
  loadCurrentImage();
}

function buildPayload() {
  const item = state.filtered[state.currentIndex];
  const usability = getSelectedRadio("stage0_usability");
  const viewpoint = getSelectedRadio("stage0_viewpoint");
  const isNonOutdoor = state.nonOutdoorGates.has(usability);
  const labelsObj = {};
  for (const [code, entry] of state.selected.entries()) {
    labelsObj[code] = { certainty: entry.certainty, subtypes: [...entry.subtypes] };
  }
  if (!state.pendingRequestId) state.pendingRequestId = generateRequestId();
  return {
    session_id: state.session.session_id,
    image_id: item.image_id,
    client_request_id: state.pendingRequestId,
    stage0_usability: usability,
    stage0_viewpoint: isNonOutdoor ? null : viewpoint,
    labels: isNonOutdoor ? {} : labelsObj,
    dominant_code: isNonOutdoor ? null : state.dominantCode || null,
    flagged_uncertain: els.flagUncertain.checked,
    notes: els.notesInput.value.trim(),
    elapsed_ms: Math.max(0, Date.now() - state.imageOpenedAt),
  };
}

function validateBeforeSubmit(payload) {
  if (!payload.stage0_usability) {
    return { msg: "Select a Stage 0 usability gate first.", focusEl: els.usabilityOptions.querySelector("input") };
  }
  if (!state.nonOutdoorGates.has(payload.stage0_usability)) {
    if (!payload.stage0_viewpoint) {
      return { msg: "Select a Stage 0 camera viewpoint.", focusEl: els.viewpointOptions.querySelector("input") };
    }
    if (state.requiresLayer1Gates.has(payload.stage0_usability) && Object.keys(payload.labels).length === 0) {
      return { msg: "For Outdoor scene, select at least one visible Layer 1 feature.", focusEl: els.taxonomySearch };
    }
    for (const [code, val] of Object.entries(payload.labels)) {
      if (state.requiredSubtypeParents.has(code) && (!val.subtypes || val.subtypes.length === 0)) {
        const meta = state.labelIndex.get(code);
        const prefix = state.activeTab === "all" ? "all" : `ax${meta?._axisIdx}`;
        if (meta && state.activeTab !== "all") selectTab(String(meta._axisIdx));
        return {
          msg: `Class ${code} requires selecting at least one subtype.`,
          focusEl: document.getElementById(`${prefix}_${code}`),
        };
      }
    }
  }
  return null;
}

async function saveAnnotation(advanceNext) {
  if (state.saving || state.filtered.length === 0) return;
  hideBanner();
  const payload = buildPayload();
  const err = validateBeforeSubmit(payload);
  if (err) {
    showBanner(err.msg, "err");
    if (err.focusEl) err.focusEl.focus();
    return;
  }

  state.saving = true;
  els.saveNextBtn.disabled = true;
  els.saveStayBtn.disabled = true;
  try {
    const data = await fetchJson("/api/annotations", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    clearLocalDraft(state.session.session_id, payload.image_id);
    state.dirty = false;
    state.pendingRequestId = null;
    state.savedByImageId[payload.image_id] = data.saved;
    updateProgressUI();

    if (advanceNext && state.currentIndex < state.filtered.length - 1) {
      state.currentIndex += 1;
      loadCurrentImage();
      showBanner(
        `Saved ${data.saved.blind_id} (${data.total_saved} total). Loaded ${state.filtered[state.currentIndex].blind_id}.`,
        "ok"
      );
    } else {
      els.savedBadge.textContent = `Saved (${data.saved.stage0_usability.replace("PG_", "")})`;
      els.savedBadge.className = "badge badge-ok";
      showBanner(`Saved ${data.saved.blind_id} (${data.total_saved} total in Attempt #${state.session.attempt_no}).`, "ok");
    }
  } catch (e) {
    if (!e.status || e.status >= 500) {
      saveLocalDraft(state.session.session_id, payload.image_id, payload);
      showBanner(`${e.message} Draft cached in browser.`, "err", () => saveAnnotation(advanceNext));
    } else {
      state.pendingRequestId = null;
      showBanner(e.message, "err");
    }
  } finally {
    state.saving = false;
    els.saveNextBtn.disabled = false;
    els.saveStayBtn.disabled = false;
  }
}

async function loadWorkspace(sessionId, jumpToFirstUnlabeled = true) {
  let data;
  try {
    data = await fetchJson(`/api/sessions/${encodeURIComponent(sessionId)}/workspace`);
  } catch (err) {
    storageRemove(sessionStorage, "rl_active_session_id");
    showEntryView();
    if (err.status === 403) showEntryError("This campaign was archived by an administrator.");
    return;
  }

  state.session = data.session;
  state.campaign = data.campaign;
  state.taxonomy = data.taxonomy;
  state.exemplars = data.exemplars || {};
  state.images = data.images || [];
  state.savedByImageId = data.annotations || {};

  const rules = data.taxonomy_rules || {};
  state.nonOutdoorGates = new Set(rules.non_outdoor_gates || []);
  state.requiresLayer1Gates = new Set(rules.requires_layer1_gates || []);
  state.requiredSubtypeParents = new Set(rules.required_subtype_parents || []);
  state.restrictedGates = new Map(
    Object.entries(rules.restricted_gates || {}).map(([k, arr]) => [k, new Set(arr)])
  );

  const usableOpts = state.taxonomy.stage_0_photo_gate.scene_usability.options;
  const vpOpts = state.taxonomy.stage_0_photo_gate.viewpoint.options;
  state.defaultUsabilityCode = usableOpts[0]?.code || "";
  state.defaultViewpointCode = vpOpts[0]?.code || "";

  state.labelIndex.clear();
  state.taxonomy.axes.forEach((axis, axisIdx) => {
    for (const lbl of axis.labels) {
      lbl._axisIdx = axisIdx;
      lbl._axisLabel = axis.label;
      state.labelIndex.set(lbl.code, lbl);
    }
  });

  els.campaignTitle.textContent = state.campaign.name;
  els.labelerPill.textContent = `${state.session.labeler_name} (Attempt #${state.session.attempt_no})`;

  const batches = [...new Set(state.images.map((i) => i.batch))].sort((a, b) => a - b);
  els.batchFilter.textContent = "";
  els.batchFilter.appendChild(new Option(`All (${state.images.length.toLocaleString()})`, "all"));
  for (const b of batches) {
    els.batchFilter.appendChild(new Option(`Batch ${b} (${state.images.filter((i) => i.batch === b).length})`, String(b)));
  }

  buildDynamicTabs(state, els, selectTab);
  renderStage0Options(
    state,
    els,
    () => {
      markDirty();
      hideBanner();
      applyStage0Locking();
    },
    () => {
      markDirty();
      hideBanner();
    }
  );
  renderRulesModal(state, els);
  els.examplesSwitch.checked = state.showExamples;
  els.annotationForm.classList.toggle("hide-examples", !state.showExamples);
  showWorkspaceView();

  const targetItem = jumpToFirstUnlabeled ? state.images[data.first_unlabeled_index] : state.images[0];
  els.batchFilter.value = "all";
  els.statusFilter.value = "all";
  rebuildQueue(targetItem ? targetItem.image_id : null);
}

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
    showEntryError(
      state.campaigns.length === 0 ? "No active labeling campaigns yet. Sign in to Admin to upload a campaign." : ""
    );
  } catch (err) {
    showEntryError(err.message);
    els.entrySubmitBtn.disabled = true;
  }
}

async function beginSession(campaignId, labelerName, mode, sessionId) {
  showEntryError("");
  els.resumeBtn.disabled = true;
  els.startFreshBtn.disabled = true;
  try {
    const data = await fetchJson("/api/sessions/start", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ campaign_id: campaignId, labeler_name: labelerName, mode, session_id: sessionId }),
    });
    storageSet(sessionStorage, "rl_active_session_id", data.session.session_id);
    storageSet(localStorage, "rl_last_labeler_name", data.session.labeler_name);
    await loadWorkspace(data.session.session_id, mode === "continue");
  } catch (err) {
    showEntryError(err.message);
  } finally {
    els.resumeBtn.disabled = false;
    els.startFreshBtn.disabled = false;
  }
}

async function handleEntryLookup(e) {
  e.preventDefault();
  showEntryError("");
  const name = els.labelerNameInput.value.trim();
  const campaignId = els.entryCampaignSelect.value || state.campaigns[0]?.id;
  if (!name || !campaignId) {
    showEntryError(!name ? "Enter your name to begin." : "No active campaign available.");
    return;
  }
  els.entrySubmitBtn.disabled = true;
  try {
    const data = await fetchJson("/api/sessions/lookup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ campaign_id: campaignId, labeler_name: name }),
    });
    if (data.has_previous_labels && data.latest_session) {
      state.pendingLookup = data;
      const latest = data.latest_session;
      const ts = latest.last_saved_at ? latest.last_saved_at.replace("T", " ").replace("+00:00", " UTC") : "";
      els.returnPromptSummary.textContent =
        `Welcome back, ${data.labeler_name}. Attempt #${latest.attempt_no} has ` +
        `${latest.labeled_count.toLocaleString()} of ${data.total_images.toLocaleString()} images labeled` +
        (ts ? ` (last saved ${ts}).` : ".");
      els.entryForm.hidden = true;
      els.returnPromptBox.hidden = false;
      els.resumeBtn.focus();
    } else {
      await beginSession(campaignId, name, "continue", null);
    }
  } catch (err) {
    showEntryError(err.message);
  } finally {
    els.entrySubmitBtn.disabled = false;
  }
}

function moveImage(delta) {
  const nextIdx = state.currentIndex + delta;
  if (nextIdx < 0 || nextIdx >= state.filtered.length || !confirmLeaveIfDirty()) return;
  state.currentIndex = nextIdx;
  loadCurrentImage();
}

function jumpToBlindId() {
  const raw = els.jumpInput.value.trim();
  if (!raw || !confirmLeaveIfDirty()) return;
  const upper = raw.toUpperCase();
  const padded = /^\d+$/.test(raw) ? `RS_${raw.padStart(4, "0")}` : upper;
  const match = (i) => i.blind_id.toUpperCase() === upper || i.blind_id.toUpperCase() === padded || String(i.seq) === raw;

  const idx = state.filtered.findIndex(match);
  if (idx >= 0) {
    state.currentIndex = idx;
    els.jumpInput.value = "";
    loadCurrentImage();
    return;
  }
  const inAll = state.images.find(match);
  if (inAll) {
    els.batchFilter.value = "all";
    els.statusFilter.value = "all";
    rebuildQueue(inAll.image_id);
    els.jumpInput.value = "";
    return;
  }
  showBanner(`Image "${raw}" not found in this campaign.`, "err");
}

function bindEntryControls() {
  els.entryForm.addEventListener("submit", handleEntryLookup);
  els.resumeBtn.addEventListener("click", () => {
    const p = state.pendingLookup;
    if (p) beginSession(p.campaign_id, p.labeler_name, "continue", p.latest_session?.session_id || null);
  });
  els.startFreshBtn.addEventListener("click", () => {
    const p = state.pendingLookup;
    if (p) beginSession(p.campaign_id, p.labeler_name, "fresh", null);
  });
  els.changeNameBtn.addEventListener("click", () => {
    state.pendingLookup = null;
    els.returnPromptBox.hidden = true;
    els.entryForm.hidden = false;
    els.labelerNameInput.select();
    els.labelerNameInput.focus();
  });
  els.switchUserBtn.addEventListener("click", () => {
    if (!confirmLeaveIfDirty()) return;
    storageRemove(sessionStorage, "rl_active_session_id");
    showEntryView();
  });
}

function bindWorkspaceControls() {
  const openZoom = () => {
    const item = state.filtered[state.currentIndex];
    if (item) zoomCtrl.open(item.url, item.blind_id);
  };
  els.zoomBtn.addEventListener("click", openZoom);
  els.activePhotoBtn.addEventListener("click", openZoom);
  els.openRulesBtn.addEventListener("click", () => els.rulesDialog.showModal());

  els.examplesSwitch.addEventListener("change", () => {
    state.showExamples = els.examplesSwitch.checked;
    storageSet(localStorage, "rl_show_examples", String(state.showExamples));
    els.annotationForm.classList.toggle("hide-examples", !state.showExamples);
  });
  els.prevAxisBtn.addEventListener("click", () => {
    const maxAxis = Math.max(0, (state.taxonomy?.axes?.length || 1) - 1);
    if (state.activeTab === "all") selectTab(String(maxAxis));
    else if (Number(state.activeTab) > 0) selectTab(String(Number(state.activeTab) - 1));
  });
  els.nextAxisBtn.addEventListener("click", () => {
    const maxAxis = Math.max(0, (state.taxonomy?.axes?.length || 1) - 1);
    if (state.activeTab !== "all" && Number(state.activeTab) < maxAxis) selectTab(String(Number(state.activeTab) + 1));
  });
  els.taxonomySearch.addEventListener("input", () => {
    refreshTaxonomyViews();
    if (els.taxonomySearch.value.trim().length > 0 && state.activeTab !== "all") selectTab("all", false);
  });

  els.dominantNone.addEventListener("change", () => {
    if (els.dominantNone.checked) {
      state.dominantCode = "";
      markDirty();
    }
  });
  els.flagUncertain.addEventListener("change", markDirty);
  els.notesInput.addEventListener("input", markDirty);
  els.prevBtn.addEventListener("click", () => moveImage(-1));
  els.nextBtn.addEventListener("click", () => moveImage(1));

  els.batchFilter.addEventListener("change", () => { if (confirmLeaveIfDirty()) rebuildQueue(null); });
  els.statusFilter.addEventListener("change", () => { if (confirmLeaveIfDirty()) rebuildQueue(null); });
  els.jumpBtn.addEventListener("click", jumpToBlindId);
  els.jumpInput.addEventListener("keydown", (e) => {
    if (!e.isComposing && e.key === "Enter") {
      e.preventDefault();
      jumpToBlindId();
    }
  });
  els.resetBtn.addEventListener("click", () => {
    const item = state.filtered[state.currentIndex];
    if (item && state.session) clearLocalDraft(state.session.session_id, item.image_id);
    state.selected.clear();
    state.dominantCode = "";
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    els.flagUncertain.checked = false;
    els.notesInput.value = "";
    markDirty();
    applyStage0Locking();
    showBanner("Cleared current form (not saved yet).", "ok");
  });
  els.saveStayBtn.addEventListener("click", () => saveAnnotation(false));
  els.annotationForm.addEventListener("submit", (e) => {
    e.preventDefault();
    saveAnnotation(true);
  });
}

function bindGlobalShortcuts() {
  document.addEventListener("keydown", (e) => {
    if (e.isComposing || els.workspaceView.hidden || els.lightboxDialog.open) return;
    if ((e.metaKey || e.ctrlKey) && e.key === "Enter") {
      e.preventDefault();
      saveAnnotation(true);
    } else if (e.altKey && e.key === "ArrowLeft") {
      e.preventDefault();
      moveImage(-1);
    } else if (e.altKey && e.key === "ArrowRight") {
      e.preventDefault();
      moveImage(1);
    } else if (e.altKey && ["1", "2", "3", "4", "5"].includes(e.key)) {
      const idx = Number(e.key) - 1;
      if (state.taxonomy && idx < state.taxonomy.axes.length) {
        e.preventDefault();
        selectTab(String(idx));
      }
    }
  });
  window.addEventListener("beforeunload", (e) => {
    if (state.dirty && !els.workspaceView.hidden) {
      e.preventDefault();
      e.returnValue = "";
    }
  });
}

async function init() {
  initThemeControls();
  bindDialogLightDismiss();
  bindEntryControls();
  bindWorkspaceControls();
  bindGlobalShortcuts();

  await fetchActiveCampaigns();
  const rememberedName = storageGet(localStorage, "rl_last_labeler_name");
  if (rememberedName) els.labelerNameInput.value = rememberedName;

  const activeSessionId = storageGet(sessionStorage, "rl_active_session_id");
  if (activeSessionId) {
    await loadWorkspace(activeSessionId, true);
    return;
  }
  showEntryView();
}

init();
