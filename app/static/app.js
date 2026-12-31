// Application bootstrap, DOM bindings, URL restoration, tutorial mode, and workspace mounting

import { collectDomElements, createAppState } from "./app_state.js";
import { createCrossRefController } from "./crossrefs.js";
import { findPendingImage } from "./drafts.js";
import { createEntryController } from "./entry_controls.js";
import { initAccessibleValidation } from "./form_validation.js";
import { createInlinePhotoController } from "./photo_stage.js";
import { createQueueSettingsController } from "./queue_settings.js";
import { initVerticalSplitter } from "./splitter.js";
import { buildDynamicTabs, renderRulesModal, renderStage0Tab } from "./taxonomy_ui.js";
import {
  fetchJson,
  initThemeControls,
  isDemoMode,
  storageGet,
  storageRemove,
  storageSet,
} from "./theme.js";
import { createToastManager } from "./toast.js";
import {
  clearStoredWorkspaceView,
  clearUrlState,
  readStoredWorkspaceView,
  readUrlState,
  syncUrlState,
} from "./url_state.js";
import { createWorkspaceController } from "./workspace.js";
import { syncDisplayDensity } from "./workspace_events.js";
import { clearAllPhotoObjectUrls } from "./workspace_nav.js";
import { bindDialogLightDismiss, createZoomController } from "./zoom.js";

const state = createAppState();
const els = collectDomElements();

const toast = createToastManager(els.toastRegion, els.toastLiveRegion);
const zoomCtrl = createZoomController({
  dialog: els.lightboxDialog,
  title: els.lightboxTitle,
  img: els.lightboxImg,
  licenseEl: els.lightboxLicense,
  viewport: els.zoomViewport,
  zoomOutBtn: els.zoomOutBtn,
  zoomInBtn: els.zoomInBtn,
  zoomResetBtn: els.zoomResetBtn,
  zoomReadout: els.zoomReadout,
});

const photoStage = createInlinePhotoController({
  viewport: els.activePhotoViewport,
  img: els.activePhoto,
  zoomInBtn: els.photoZoomInBtn,
  zoomOutBtn: els.photoZoomOutBtn,
  zoomResetBtn: els.photoZoomResetBtn,
});

let workspace = null;
const crossRefs = createCrossRefController(state, els.classHovercard, (code) => {
  workspace?.jumpToClassCode(code, false);
});

let queueSettings = null;
workspace = createWorkspaceController(state, els, {
  zoomCtrl,
  photoStage,
  toast,
  crossRefs,
  hooks: { openQueueSettings: () => queueSettings?.open() },
});

function showEntryView({ preserveView = false } = {}) {
  state.dirty = false;
  state.clearedNotSaved = false;
  state.authExpired = false;
  state.tutorialMode = false;
  state.session = null;
  state.previousWorkspaceView = null;
  state.campaign = null;
  state.coverage = null;
  state.images = [];
  state.filtered = [];
  state.savedByImageId = {};
  state.draftsByImageId = {};
  state.selected.clear();
  state.expandedCardCode = null;
  state.tabBeforeSearch = null;
  photoStage.setEnabled(false);
  clearAllPhotoObjectUrls();
  els.activePhoto.removeAttribute("src");
  if (els.activePhotoLicense) {
    els.activePhotoLicense.textContent = "";
    els.activePhotoLicense.hidden = true;
  }
  document.title = "Rural EU Image Labeler";
  els.tutorialBanner.hidden = true;
  els.workspaceView.hidden = true;
  els.entryView.hidden = false;
  document.body.classList.remove("studio-body");
  document.body.classList.add("page-scroll");
  els.returnPromptBox.hidden = true;
  els.entryForm.hidden = false;
  if (!preserveView) {
    clearUrlState();
    clearStoredWorkspaceView();
  }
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
  renderStage0Tab(state, els, {
    onGateChange: () => {
      workspace.applyStage0Locking();
      workspace.markDirty();
    },
    onViewpointChange: () => {
      workspace.markDirty();
      workspace.refreshTaxonomyViews();
    },
    onZoomImage: (url, caption, licenseInfo) => zoomCtrl.open(url, caption, licenseInfo),
  });
  workspace.mountTaxonomyPanels();
  workspace.mountSummaryPanel();
  renderRulesModal(state, els, crossRefs);
  syncDisplayDensity(state, els);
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
    const cur = state.filtered[state.currentIndex];
    state.previousWorkspaceView = {
      img: cur?.blind_id || cur?.image_id || "",
      tab: state.activeTab || "",
      filter: state.statusFilter || "all",
    };
  }
  let data;
  try {
    els.workspaceView.inert = true;
    data = await fetchJson("/api/tutorial");
  } catch (err) {
    toast.show(err.message || "Could not load tutorial.", "err");
    return;
  } finally {
    els.workspaceView.inert = false;
  }

  state.tutorialMode = true;
  state.session = null;
  state.campaign = { name: "Tutorial Mode", image_count: (data.items || []).length };
  state.images = data.items || [];
  state.savedByImageId = {};
  state.draftsByImageId = {};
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
  const prevSid = state.previousSessionId || storageGet("session", "rl_active_session_id");
  const prevView = state.previousWorkspaceView || (prevSid ? readStoredWorkspaceView(prevSid) : null);
  state.previousWorkspaceView = null;
  state.tutorialMode = false;
  applyTutorialChrome(false);
  if (prevSid) {
    await loadWorkspace(prevSid, !prevView?.img, prevView || null);
    return;
  }
  showEntryView();
}

queueSettings = createQueueSettingsController(state, els, {
  confirmLeaveOrFlush: () => workspace.confirmLeaveOrFlush(),
  rebuildQueue: (targetId) => workspace.rebuildQueue(targetId),
  showBanner: (msg, type, action) => toast.show(msg, type, action),
  resyncWorkspace: (sid) => {
    const cur = state.filtered[state.currentIndex];
    const snap = {
      img: cur?.blind_id || cur?.image_id || "",
      tab: state.activeTab || "",
      filter: state.statusFilter || "all",
    };
    return loadWorkspace(sid, !snap.img, snap);
  },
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
    els.workspaceView.inert = true;
    data = await fetchJson(`/api/sessions/${encodeURIComponent(sessionId)}/workspace`);
  } catch (err) {
    const fatal = err.status === 401 || err.status === 403 || err.status === 404;
    if (fatal) {
      storageRemove("session", "rl_active_session_id");
      clearStoredWorkspaceView();
    }
    showEntryView({ preserveView: !fatal });
    entry.showEntryError(err.status === 403 ? "This campaign was archived by an administrator." : err.message);
    return;
  } finally {
    els.workspaceView.inert = false;
  }

  state.authExpired = false;
  state.tutorialMode = false;
  state.session = data.session;
  state.previousSessionId = data.session.session_id;
  storageSet("session", "rl_active_session_id", data.session.session_id);
  state.campaign = data.campaign;
  state.coverage = data.coverage || null;
  state.images = data.images || [];
  state.savedByImageId = data.annotations || {};
  state.draftsByImageId = data.drafts || {};

  hydrateTaxonomyState(data);
  applyTutorialChrome(false);

  els.campaignTitle.textContent = state.campaign.name;
  els.labelerPill.textContent = `${state.session.labeler_name} (Attempt #${state.session.attempt_no})`;
  showWorkspaceView();

  const restoreFilter = urlRestore?.filter;
  els.statusFilter.value = ["all", "todo", "done"].includes(restoreFilter) ? restoreFilter : "all";

  let targetId = findPendingImage(sessionId, state.images);
  if (targetId) els.statusFilter.value = "all";
  if (!targetId && urlRestore?.img) {
    const match = state.images.find(
      (i) => i.blind_id === urlRestore.img || i.image_id === urlRestore.img
    );
    if (match) targetId = match.image_id;
  }
  if (!targetId) {
    const fallback = state.images.find((i) => state.draftsByImageId[i.image_id]) || (jumpToFirstUnlabeled ? state.images[data.first_unlabeled_index] : state.images[0]);
    targetId = fallback ? fallback.image_id : null;
  }

  workspace.rebuildQueue(targetId, urlRestore?.tab || null);

  const doneCount = Object.values(state.savedByImageId).filter((a) => a?.status === "submitted").length;
  const remainingMore = state.campaign.remaining_unassigned_for_session || 0;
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
  if (isDemoMode()) {
    const brandPill = els.entryView?.querySelector(".entry-topbar .version-pill");
    const entryLead = els.entryView?.querySelector(".entry-lead");
    if (brandPill) brandPill.textContent = "Rural EU Labeler (Browser Preview)";
    if (entryLead) {
      entryLead.textContent =
        "Interactive browser preview with 10 rural European sample images, all card reference examples, and 20-image Tutorial Mode. Labels save locally in your browser.";
    }
  }
  initAccessibleValidation(document);
  bindDialogLightDismiss();
  initVerticalSplitter(els.mainWorkspace, els.panelSplitter, {
    storageKey: "rl_main_split_ratio",
    cssVar: "--left-pane-pct",
    defaultPct: 42,
    minPct: 24,
    maxPct: 68,
    minRightPx: 428,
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
  const rememberedName = storageGet("local", "rl_last_labeler_name");
  if (rememberedName) els.labelerNameInput.value = rememberedName;

  const urlState = readUrlState();
  if (urlState.invite) {
    storageSet("session", "rl_pending_invite", urlState.invite);
  }
  const pendingInvite = urlState.invite || storageGet("session", "rl_pending_invite") || "";
  if (pendingInvite && els.inviteCodeInput && !els.inviteCodeInput.value) {
    els.inviteCodeInput.value = pendingInvite;
  }
  if (urlState.tutorial) {
    await loadTutorial(urlState.idx, urlState.tab || null);
    return;
  }
  const activeSessionId = storageGet("session", "rl_active_session_id");
  if (activeSessionId) {
    const storedView = readStoredWorkspaceView(activeSessionId);
    const restore = {
      img: urlState.img || storedView?.img || "",
      tab: urlState.tab || storedView?.tab || "",
      filter: urlState.filter || storedView?.filter || "",
    };
    await loadWorkspace(activeSessionId, !restore.img, restore);
    return;
  }
  showEntryView();
}

init();
