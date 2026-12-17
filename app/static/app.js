// Application bootstrap, DOM bindings, and workspace session mounting

import { createEntryController } from "/static/entry_controls.js";
import { initAccessibleValidation } from "/static/form_validation.js";
import { createQueueSettingsController } from "/static/queue_settings.js";
import { buildDynamicTabs, renderRulesModal, renderStage0Options } from "/static/taxonomy_ui.js";
import { fetchJson, initThemeControls, storageGet, storageRemove } from "/static/theme.js";
import { createWorkspaceController } from "/static/workspace.js";
import { bindDialogLightDismiss, createZoomController } from "/static/zoom.js";

const state = {
  campaigns: [],
  pendingLookup: null,
  session: null,
  campaign: null,
  coverage: null,
  taxonomy: null,
  nonOutdoorGates: new Set(),
  restrictedGates: new Map(),
  requiresLayer1Gates: new Set(),
  requiredSubtypeParents: new Set(),
  exclusiveFallbackCodes: new Set(["QA00"]),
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
  showExamples: storageGet(localStorage, "rl_show_examples") === "true",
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

const byId = (id) => document.getElementById(id);
const els = {
  entryView: byId("entryView"),
  workspaceView: byId("workspaceView"),
  entryForm: byId("entryForm"),
  entryError: byId("entryError"),
  labelerNameInput: byId("labelerNameInput"),
  campaignPickerGroup: byId("campaignPickerGroup"),
  entryCampaignSelect: byId("entryCampaignSelect"),
  quotaFieldGroup: byId("quotaFieldGroup"),
  initialQuotaInput: byId("initialQuotaInput"),
  quotaAvailabilityHint: byId("quotaAvailabilityHint"),
  entryQuotaPresets: byId("entryQuotaPresets"),
  entrySubmitBtn: byId("entrySubmitBtn"),
  returnPromptBox: byId("returnPromptBox"),
  returnPromptSummary: byId("returnPromptSummary"),
  freshQuotaInput: byId("freshQuotaInput"),
  resumeBtn: byId("resumeBtn"),
  startFreshBtn: byId("startFreshBtn"),
  changeNameBtn: byId("changeNameBtn"),

  campaignTitle: byId("campaignTitle"),
  labelerPill: byId("labelerPill"),
  positionLabel: byId("positionLabel"),
  progressBar: byId("progressBar"),
  savedStats: byId("savedStats"),
  batchFilter: byId("batchFilter"),
  statusFilter: byId("statusFilter"),
  openSettingsBtn: byId("openSettingsBtn"),
  openRulesBtn: byId("openRulesBtn"),
  switchUserBtn: byId("switchUserBtn"),

  queueSettingsDialog: byId("queueSettingsDialog"),
  settingsStatus: byId("settingsStatus"),
  settingsAssignedVal: byId("settingsAssignedVal"),
  settingsLabeledVal: byId("settingsLabeledVal"),
  settingsCoveredVal: byId("settingsCoveredVal"),
  settingsUntouchedVal: byId("settingsUntouchedVal"),
  addMoreForm: byId("addMoreForm"),
  addMoreCountInput: byId("addMoreCountInput"),
  addMoreHint: byId("addMoreHint"),
  addMorePresets: byId("addMorePresets"),
  addMoreSubmitBtn: byId("addMoreSubmitBtn"),
  addAllRemainingBtn: byId("addAllRemainingBtn"),
  releaseHint: byId("releaseHint"),
  releaseUnfinishedBtn: byId("releaseUnfinishedBtn"),

  blindIdBadge: byId("blindIdBadge"),
  batchBadge: byId("batchBadge"),
  savedBadge: byId("savedBadge"),
  jumpInput: byId("jumpInput"),
  jumpBtn: byId("jumpBtn"),
  prevBtn: byId("prevBtn"),
  nextBtn: byId("nextBtn"),
  zoomBtn: byId("zoomBtn"),
  activePhotoBtn: byId("activePhotoBtn"),
  activePhoto: byId("activePhoto"),

  usabilityOptions: byId("usabilityOptions"),
  viewpointFieldset: byId("viewpointFieldset"),
  viewpointOptions: byId("viewpointOptions"),
  selectedCountBadge: byId("selectedCountBadge"),
  selectedList: byId("selectedList"),
  dominantNone: byId("dominant_none"),

  annotationForm: byId("annotationForm"),
  layer1Heading: byId("layer1-heading"),
  axesSummaryText: byId("axesSummaryText"),
  autosavePill: byId("autosavePill"),
  examplesSwitch: byId("examplesSwitch"),
  taxonomySearch: byId("taxonomySearch"),
  axisTablistWrap: byId("axisTablistWrap"),
  axisTablist: byId("axisTablist"),
  tabPanelsHost: byId("tabPanelsHost"),
  layer1ScrollArea: byId("layer1ScrollArea"),
  statusBanner: byId("statusBanner"),
  closeupLockNotice: byId("closeupLockNotice"),
  flagUncertain: byId("flagUncertain"),
  unmappedFeature: byId("unmappedFeature"),
  notesInput: byId("notesInput"),
  prevAxisBtn: byId("prevAxisBtn"),
  nextAxisBtn: byId("nextAxisBtn"),
  resetBtn: byId("resetBtn"),
  saveStayBtn: byId("saveStayBtn"),
  saveNextBtn: byId("saveNextBtn"),

  exemplarDialog: byId("exemplarDialog"),
  exemplarDialogTitle: byId("exemplarDialogTitle"),
  exemplarDialogSub: byId("exemplarDialogSub"),
  exemplarDefinition: byId("exemplarDefinition"),
  exemplarGallery: byId("exemplarGallery"),
  rulesDialog: byId("rulesDialog"),
  rulesList: byId("rulesList"),

  lightboxDialog: byId("lightboxDialog"),
  lightboxTitle: byId("lightboxTitle"),
  lightboxImg: byId("lightboxImg"),
  zoomViewport: byId("zoomViewport"),
  zoomOutBtn: byId("zoomOutBtn"),
  zoomInBtn: byId("zoomInBtn"),
  zoomResetBtn: byId("zoomResetBtn"),
  zoomReadout: byId("zoomReadout"),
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

let queueSettings = null;
const workspace = createWorkspaceController(state, els, zoomCtrl, {
  openQueueSettings: () => queueSettings?.open(),
});

function syncBatchFilterOptions() {
  const prev = els.batchFilter.value || "all";
  const batches = [...new Set(state.images.map((i) => i.batch))].sort((a, b) => a - b);
  els.batchFilter.textContent = "";
  els.batchFilter.appendChild(new Option(`All (${state.images.length.toLocaleString()})`, "all"));
  for (const b of batches) {
    els.batchFilter.appendChild(
      new Option(`Batch ${b} (${state.images.filter((i) => i.batch === b).length})`, String(b))
    );
  }
  els.batchFilter.value = batches.some((b) => String(b) === prev) ? prev : "all";
}

function showEntryView() {
  state.dirty = false;
  state.session = null;
  state.campaign = null;
  state.coverage = null;
  state.images = [];
  state.filtered = [];
  state.savedByImageId = {};
  state.selected.clear();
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

queueSettings = createQueueSettingsController(state, els, {
  confirmLeaveOrFlush: () => workspace.confirmLeaveOrFlush(),
  syncBatchFilterOptions,
  rebuildQueue: (targetId) => workspace.rebuildQueue(targetId),
  showBanner: (msg, type, action) => workspace.showBanner(msg, type, action),
  resyncWorkspace: (sid) => loadWorkspace(sid, false),
});

const entry = createEntryController(state, els, {
  loadWorkspace,
  showEntryView,
  confirmLeaveOrFlush: () => workspace.confirmLeaveOrFlush(),
  cancelAutoSave: () => workspace.cancelAutoSave(),
});

async function loadWorkspace(sessionId, jumpToFirstUnlabeled = true) {
  let data;
  try {
    data = await fetchJson(`/api/sessions/${encodeURIComponent(sessionId)}/workspace`);
  } catch (err) {
    if (err.status === 403 || err.status === 404) {
      storageRemove(sessionStorage, "rl_active_session_id");
    }
    showEntryView();
    entry.showEntryError(err.status === 403 ? "This campaign was archived by an administrator." : err.message);
    return;
  }

  state.session = data.session;
  state.campaign = data.campaign;
  state.coverage = data.coverage || null;
  state.taxonomy = data.taxonomy;
  state.exemplars = data.exemplars || {};
  state.images = data.images || [];
  state.savedByImageId = data.annotations || {};

  const rules = data.taxonomy_rules || {};
  state.nonOutdoorGates = new Set(rules.non_outdoor_gates || []);
  state.requiresLayer1Gates = new Set(rules.requires_layer1_gates || []);
  state.requiredSubtypeParents = new Set(rules.required_subtype_parents || []);
  state.exclusiveFallbackCodes = new Set(rules.exclusive_fallback_codes || ["QA00"]);
  state.restrictedGates = new Map(Object.entries(rules.restricted_gates || {}).map(([k, arr]) => [k, new Set(arr)]));
  // Active choice on every unannotated photo: never preselect Stage 0 defaults.
  state.defaultUsabilityCode = "";
  state.defaultViewpointCode = "";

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
  syncBatchFilterOptions();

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

  const doneCount = Object.values(state.savedByImageId).filter((a) => a?.status === "submitted").length;
  const remainingMore = Math.max(0, (state.campaign.image_count || 0) - state.images.length);
  if (state.images.length === 0 && remainingMore > 0) {
    workspace.showBanner("No images currently assigned to this session.", "ok", {
      label: "Add images",
      onClick: () => queueSettings.open(),
    });
  } else if (state.images.length > 0 && doneCount >= state.images.length && remainingMore > 0) {
    workspace.showBanner(
      `All ${state.images.length.toLocaleString()} assigned images are labeled. ${remainingMore.toLocaleString()} more available in this campaign.`,
      "ok",
      { label: "Add more images", onClick: () => queueSettings.open() }
    );
  }
}

async function init() {
  initThemeControls();
  initAccessibleValidation(document);
  bindDialogLightDismiss();
  entry.bindControls();
  queueSettings.bindEvents();
  workspace.bindControls();

  await entry.fetchActiveCampaigns();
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
