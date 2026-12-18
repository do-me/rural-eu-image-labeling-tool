// Application bootstrap, DOM bindings, URL restoration, tutorial mode, and workspace mounting

import { createCrossRefController } from "/static/crossrefs.js";
import { createEntryController } from "/static/entry_controls.js";
import { initAccessibleValidation } from "/static/form_validation.js";
import { createQueueSettingsController } from "/static/queue_settings.js";
import { initVerticalSplitter } from "/static/splitter.js";
import { buildDynamicTabs, renderRulesModal, renderStage0Tab } from "/static/taxonomy_ui.js";
import { fetchJson, initThemeControls, storageGet, storageRemove, storageSet } from "/static/theme.js";
import { createToastManager } from "/static/toast.js";
import { clearUrlState, readUrlState, syncUrlState } from "/static/url_state.js";
import { createWorkspaceController } from "/static/workspace.js";
import { bindDialogLightDismiss, createZoomController } from "/static/zoom.js";

const state = {
  campaigns: [],
  pendingLookup: null,
  tutorialMode: false,
  previousSessionId: null,
  session: null,
  campaign: null,
  coverage: null,
  taxonomy: null,
  nonOutdoorGates: new Set(),
  restrictedGates: new Map(),
  requiresLayer1Gates: new Set(),
  viewpointOptionalGates: new Set(),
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
  expandedCardCode: null,
  openDetailsCodes: new Set(),
  dominantCode: "",
  dominantExplicit: false,
  dominantAutoAssigned: false,
  visitedTabs: new Set(["stage0"]),
  omissionNudgeDismissedFor: null,
  activeTab: "stage0",
  showExamples: storageGet(localStorage, "rl_show_examples") !== "false",
  imageOpenedAt: Date.now(),
  saving: false,
  dirty: false,
  clearedNotSaved: false,
  editSeq: 0,
  autosaveQueued: false,
  inFlightSavePromise: null,
  statusFilter: "all",
  pendingRequestId: null,
};

const byId = (id) => document.getElementById(id);
const els = {
  toastRegion: byId("toastRegion"),
  toastLiveRegion: byId("toastLiveRegion"),
  classHovercard: byId("classHovercard"),
  entryView: byId("entryView"),
  workspaceView: byId("workspaceView"),
  entryForm: byId("entryForm"),
  entryError: byId("entryError"),
  entryTutorialTopBtn: byId("entryTutorialTopBtn"),
  entryTutorialBtn: byId("entryTutorialBtn"),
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
  queueFilterChip: byId("queueFilterChip"),
  statusFilter: byId("statusFilter"),
  tutorialToggleBtn: byId("tutorialToggleBtn"),
  openSettingsBtn: byId("openSettingsBtn"),
  openRulesBtn: byId("openRulesBtn"),
  switchUserBtn: byId("switchUserBtn"),

  tutorialBanner: byId("tutorialBanner"),
  tutorialItemTitle: byId("tutorialItemTitle"),
  tutorialRationale: byId("tutorialRationale"),
  exitTutorialBtn: byId("exitTutorialBtn"),

  mainWorkspace: byId("main-workspace"),
  panelSplitter: byId("panelSplitter"),
  queueSettingsDialog: byId("queueSettingsDialog"),
  settingsStatus: byId("settingsStatus"),
  settingsAssignedVal: byId("settingsAssignedVal"),
  settingsLabeledVal: byId("settingsLabeledVal"),
  addMoreForm: byId("addMoreForm"),
  addMoreCountInput: byId("addMoreCountInput"),
  addMoreHint: byId("addMoreHint"),
  addMorePresets: byId("addMorePresets"),
  addMoreSubmitBtn: byId("addMoreSubmitBtn"),
  addAllRemainingBtn: byId("addAllRemainingBtn"),
  releaseHint: byId("releaseHint"),
  releaseUnfinishedBtn: byId("releaseUnfinishedBtn"),

  blindIdBadge: byId("blindIdBadge"),
  savedBadge: byId("savedBadge"),
  prevBtn: byId("prevBtn"),
  nextBtn: byId("nextBtn"),
  zoomBtn: byId("zoomBtn"),
  activePhotoBtn: byId("activePhotoBtn"),
  activePhoto: byId("activePhoto"),

  annotationForm: byId("annotationForm"),
  layer1Heading: byId("layer1-heading"),
  axesSummaryText: byId("axesSummaryText"),
  autosavePill: byId("autosavePill"),
  examplesSwitch: byId("examplesSwitch"),
  taxonomySearch: byId("taxonomySearch"),
  axisTablist: byId("axisTablist"),
  tabPanelsHost: byId("tabPanelsHost"),
  layer1ScrollArea: byId("layer1ScrollArea"),
  closeupLockNotice: byId("closeupLockNotice"),
  prevAxisBtn: byId("prevAxisBtn"),
  nextAxisBtn: byId("nextAxisBtn"),
  resetBtn: byId("resetBtn"),
  saveStayBtn: byId("saveStayBtn"),
  saveNextBtn: byId("saveNextBtn"),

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

const toast = createToastManager(els.toastRegion, els.toastLiveRegion);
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

let workspace = null;
const crossRefs = createCrossRefController(state, els.classHovercard, (code) => {
  workspace?.jumpToClassCode(code, false);
});

let queueSettings = null;
workspace = createWorkspaceController(state, els, {
  zoomCtrl,
  toast,
  crossRefs,
  hooks: { openQueueSettings: () => queueSettings?.open() },
});

function showEntryView() {
  state.dirty = false;
  state.clearedNotSaved = false;
  state.tutorialMode = false;
  state.session = null;
  state.campaign = null;
  state.coverage = null;
  state.images = [];
  state.filtered = [];
  state.savedByImageId = {};
  state.selected.clear();
  state.expandedCardCode = null;
  state.openDetailsCodes.clear();
  els.tutorialBanner.hidden = true;
  els.workspaceView.hidden = true;
  els.entryView.hidden = false;
  document.body.classList.remove("studio-body");
  document.body.classList.add("page-scroll");
  els.returnPromptBox.hidden = true;
  els.entryForm.hidden = false;
  clearUrlState();
  els.labelerNameInput.focus();
}

function showWorkspaceView() {
  els.entryView.hidden = true;
  els.workspaceView.hidden = false;
  document.body.classList.remove("page-scroll");
  document.body.classList.add("studio-body");
}

function hydrateTaxonomyState(data) {
  state.taxonomy = data.taxonomy;
  state.exemplars = data.exemplars || {};
  const rules = data.taxonomy_rules || {};
  state.nonOutdoorGates = new Set(rules.non_outdoor_gates || []);
  state.requiresLayer1Gates = new Set(rules.requires_layer1_gates || []);
  state.viewpointOptionalGates = new Set(rules.viewpoint_optional_gates || []);
  state.requiredSubtypeParents = new Set(rules.required_subtype_parents || []);
  state.exclusiveFallbackCodes = new Set(rules.exclusive_fallback_codes || ["QA00"]);
  state.restrictedGates = new Map(
    Object.entries(rules.restricted_gates || {}).map(([k, arr]) => [k, new Set(arr)])
  );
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

  buildDynamicTabs(state, els, workspace.selectTab);
  renderStage0Tab(
    state,
    els,
    () => {
      workspace.markDirty();
      workspace.applyStage0Locking();
    },
    () => {
      workspace.markDirty();
      workspace.refreshTaxonomyViews();
    }
  );
  workspace.mountSummaryPanel();
  renderRulesModal(state, els, crossRefs);
  els.examplesSwitch.checked = state.showExamples;
  els.annotationForm.classList.toggle("hide-examples", !state.showExamples);
}

function applyTutorialChrome(isTutorial) {
  els.tutorialBanner.hidden = !isTutorial;
  els.queueFilterChip.hidden = isTutorial;
  els.openSettingsBtn.hidden = isTutorial;
  els.resetBtn.hidden = isTutorial;
  els.saveStayBtn.hidden = isTutorial;
  els.saveNextBtn.hidden = isTutorial;
  els.tutorialToggleBtn.textContent = isTutorial ? "Exit tutorial" : "Tutorial";
}

async function loadTutorial(initialIdx = 1, initialTab = null) {
  if (!state.tutorialMode && state.session) {
    if (!(await workspace.confirmLeaveOrFlush())) return;
    workspace.cancelAutoSave();
    state.previousSessionId = state.session.session_id;
  }
  let data;
  try {
    data = await fetchJson("/api/tutorial");
  } catch (err) {
    toast.show(err.message || "Could not load tutorial.", "err");
    return;
  }

  state.tutorialMode = true;
  state.session = null;
  state.campaign = { name: "Tutorial Mode", image_count: (data.items || []).length };
  state.images = data.items || [];
  state.savedByImageId = {};
  hydrateTaxonomyState(data);
  applyTutorialChrome(true);

  els.campaignTitle.textContent = "Tutorial Mode";
  els.labelerPill.textContent = "20 Pre-Labeled Examples (Read-only)";
  showWorkspaceView();

  const clampedIdx = Math.max(0, Math.min(state.images.length - 1, initialIdx - 1));
  const target = state.images[clampedIdx];
  workspace.rebuildQueue(target ? target.image_id : null, initialTab || null);
  syncUrlState(state);
}

async function exitTutorial() {
  const prevSid = state.previousSessionId || storageGet(sessionStorage, "rl_active_session_id");
  state.tutorialMode = false;
  applyTutorialChrome(false);
  if (prevSid) {
    await loadWorkspace(prevSid, true);
    return;
  }
  showEntryView();
}

queueSettings = createQueueSettingsController(state, els, {
  confirmLeaveOrFlush: () => workspace.confirmLeaveOrFlush(),
  rebuildQueue: (targetId) => workspace.rebuildQueue(targetId),
  showBanner: (msg, type, action) => toast.show(msg, type, action),
  resyncWorkspace: (sid) => loadWorkspace(sid, false),
});

const entry = createEntryController(state, els, {
  loadWorkspace: (sid, jumpFirst) => loadWorkspace(sid, jumpFirst),
  showEntryView,
  confirmLeaveOrFlush: () => workspace.confirmLeaveOrFlush(),
  cancelAutoSave: () => workspace.cancelAutoSave(),
});

async function loadWorkspace(sessionId, jumpToFirstUnlabeled = true, urlRestore = null) {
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

  state.tutorialMode = false;
  state.session = data.session;
  state.previousSessionId = data.session.session_id;
  storageSet(sessionStorage, "rl_active_session_id", data.session.session_id);
  state.campaign = data.campaign;
  state.coverage = data.coverage || null;
  state.images = data.images || [];
  state.savedByImageId = data.annotations || {};

  hydrateTaxonomyState(data);
  applyTutorialChrome(false);

  els.campaignTitle.textContent = state.campaign.name;
  els.labelerPill.textContent = `${state.session.labeler_name} (Attempt #${state.session.attempt_no})`;
  showWorkspaceView();

  const restoreFilter = urlRestore?.filter;
  els.statusFilter.value = ["all", "todo", "done"].includes(restoreFilter) ? restoreFilter : "all";

  let targetId = null;
  if (urlRestore?.img) {
    const match = state.images.find(
      (i) => i.blind_id === urlRestore.img || i.image_id === urlRestore.img
    );
    if (match) targetId = match.image_id;
  }
  if (!targetId) {
    const fallback = jumpToFirstUnlabeled ? state.images[data.first_unlabeled_index] : state.images[0];
    targetId = fallback ? fallback.image_id : null;
  }

  workspace.rebuildQueue(targetId, urlRestore?.tab || null);

  const doneCount = Object.values(state.savedByImageId).filter((a) => a?.status === "submitted").length;
  const remainingMore = Math.max(0, (state.campaign.image_count || 0) - state.images.length);
  if (state.images.length === 0 && remainingMore > 0) {
    toast.show("No images currently assigned to this session.", "ok", {
      label: "Add images",
      onClick: () => queueSettings.open(),
    });
  } else if (state.images.length > 0 && doneCount >= state.images.length && remainingMore > 0) {
    toast.show(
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
  initVerticalSplitter(els.mainWorkspace, els.panelSplitter, {
    storageKey: "rl_main_split_ratio",
    cssVar: "--left-pane-pct",
    defaultPct: 42,
    minPct: 24,
    maxPct: 68,
  });

  entry.bindControls();
  queueSettings.bindEvents();
  workspace.bindControls();

  els.entryTutorialTopBtn?.addEventListener("click", () => void loadTutorial(1));
  els.entryTutorialBtn?.addEventListener("click", () => void loadTutorial(1));
  els.exitTutorialBtn?.addEventListener("click", () => void exitTutorial());
  els.tutorialToggleBtn?.addEventListener("click", () => {
    if (state.tutorialMode) void exitTutorial();
    else void loadTutorial(1);
  });

  await entry.fetchActiveCampaigns();
  const rememberedName = storageGet(localStorage, "rl_last_labeler_name");
  if (rememberedName) els.labelerNameInput.value = rememberedName;

  const urlState = readUrlState();
  if (urlState.tutorial) {
    await loadTutorial(urlState.idx, urlState.tab || null);
    return;
  }
  const activeSessionId = urlState.sessionId || storageGet(sessionStorage, "rl_active_session_id");
  if (activeSessionId) {
    await loadWorkspace(activeSessionId, !urlState.img, urlState);
    return;
  }
  showEntryView();
}

init();
