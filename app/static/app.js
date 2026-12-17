// Entry screen, return-user prompt, session bootstrap, and workspace mount

import { buildDynamicTabs, renderRulesModal, renderStage0Options } from "/static/taxonomy_ui.js";
import { fetchJson, initThemeControls, storageGet, storageRemove, storageSet } from "/static/theme.js";
import { createWorkspaceController } from "/static/workspace.js";
import { bindDialogLightDismiss, createZoomController } from "/static/zoom.js";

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
  editSeq: 0,
  autosaveQueued: false,
  inFlightSavePromise: null,
  batchFilter: "all",
  statusFilter: "all",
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
  autosavePill: document.getElementById("autosavePill"),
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

const workspace = createWorkspaceController(state, els, zoomCtrl);

function showEntryError(msg) {
  els.entryError.textContent = msg;
  els.entryError.hidden = !msg;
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

async function loadWorkspace(sessionId, jumpToFirstUnlabeled = true) {
  let data;
  try {
    data = await fetchJson(`/api/sessions/${encodeURIComponent(sessionId)}/workspace`);
  } catch (err) {
    if (err.status === 403 || err.status === 404) {
      storageRemove(sessionStorage, "rl_active_session_id");
    }
    showEntryView();
    showEntryError(err.status === 403 ? "This campaign was archived by an administrator." : err.message);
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
  state.restrictedGates = new Map(Object.entries(rules.restricted_gates || {}).map(([k, arr]) => [k, new Set(arr)]));

  state.defaultUsabilityCode = state.taxonomy.stage_0_photo_gate.scene_usability.options[0]?.code || "";
  state.defaultViewpointCode = state.taxonomy.stage_0_photo_gate.viewpoint.options[0]?.code || "";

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

  buildDynamicTabs(state, els, workspace.selectTab);
  renderStage0Options(
    state,
    els,
    () => {
      workspace.markDirty();
      workspace.hideBanner();
      workspace.applyStage0Locking();
    },
    () => {
      workspace.markDirty();
      workspace.hideBanner();
    }
  );
  renderRulesModal(state, els);
  els.examplesSwitch.checked = state.showExamples;
  els.annotationForm.classList.toggle("hide-examples", !state.showExamples);
  showWorkspaceView();

  const target = jumpToFirstUnlabeled ? state.images[data.first_unlabeled_index] : state.images[0];
  els.batchFilter.value = "all";
  els.statusFilter.value = "all";
  workspace.rebuildQueue(target ? target.image_id : null);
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
  els.switchUserBtn.addEventListener("click", async () => {
    if (!(await workspace.confirmLeaveOrFlush())) return;
    workspace.cancelAutoSave();
    state.pendingLookup = null;
    storageRemove(sessionStorage, "rl_active_session_id");
    document.title = "Rural EU Image Labeling Tool";
    showEntryView();
    fetchActiveCampaigns();
  });
}

async function init() {
  initThemeControls();
  bindDialogLightDismiss();
  bindEntryControls();
  workspace.bindControls();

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
