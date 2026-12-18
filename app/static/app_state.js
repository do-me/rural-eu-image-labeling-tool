// Initial client state factory and DOM element registry

import { storageGet, storageRemove, storageSet } from "/static/theme.js";

export function createAppState() {
  const legacyShow = storageGet(localStorage, "rl_show_examples");
  if (legacyShow !== null) {
    if (legacyShow === "false") storageSet(localStorage, "rl_examples_count", "0");
    storageRemove(localStorage, "rl_show_examples");
    storageRemove(localStorage, "rl_last_examples_count");
  }
  const parsedEx = Number.parseInt(storageGet(localStorage, "rl_examples_count") || "3", 10);
  const examplesCount = Number.isFinite(parsedEx) ? Math.max(0, Math.min(3, parsedEx)) : 3;
  const parsedCols = Number.parseInt(storageGet(localStorage, "rl_cards_per_row") || "2", 10);
  const cardsPerRow = Number.isFinite(parsedCols) ? Math.max(1, Math.min(10, parsedCols)) : 2;
  return {
    campaigns: [],
    pendingLookup: null,
    tutorialMode: false,
    previousSessionId: null,
    previousWorkspaceView: null,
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
    taxonomyDom: null,
    tabBeforeSearch: null,
    dominantCode: "",
    dominantExplicit: false,
    dominantAutoAssigned: false,
    visitedTabs: new Set(["stage0"]),
    omissionNudgeDismissedFor: null,
    activeTab: "stage0",
    cardsPerRow,
    examplesCount,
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
}

const DOM_IDS = [
  "toastRegion", "toastLiveRegion", "classHovercard",
  "entryView", "workspaceView", "entryForm", "entryError",
  "entryTutorialTopBtn", "entryTutorialBtn", "labelerNameInput",
  "campaignPickerGroup", "entryCampaignSelect", "quotaFieldGroup",
  "initialQuotaInput", "quotaAvailabilityHint", "entryQuotaPresets",
  "entrySubmitBtn", "returnPromptBox", "returnPromptSummary",
  "freshQuotaInput", "resumeBtn", "startFreshBtn", "changeNameBtn",
  "campaignTitle", "labelerPill", "positionLabel", "progressBar",
  "savedStats", "queueFilterChip", "statusFilter", "tutorialToggleBtn",
  "openSettingsBtn", "openRulesBtn", "switchUserBtn", "tutorialBanner",
  "tutorialItemTitle", "tutorialRationale", "exitTutorialBtn",
  "panelSplitter", "queueSettingsDialog", "settingsStatus",
  "settingsAssignedVal", "settingsLabeledVal", "addMoreForm",
  "addMoreCountInput", "addMoreHint", "addMorePresets",
  "addMoreSubmitBtn", "addAllRemainingBtn", "releaseHint",
  "releaseUnfinishedBtn", "blindIdBadge", "savedBadge", "prevBtn",
  "nextBtn", "photoZoomOutBtn", "photoZoomResetBtn", "photoZoomInBtn",
  "activePhotoViewport", "activePhoto", "activePhotoLicense", "annotationForm",
  "axesSummaryText", "autosavePill", "cardsPerRowInput", "examplesCountInput",
  "taxonomySearchBar", "taxonomySearch", "searchMatchBadge",
  "axisTablist", "tabPanelsHost", "layer1ScrollArea", "subtypeDrawer",
  "closeupLockNotice", "prevAxisBtn", "nextAxisBtn", "resetBtn",
  "saveStayBtn", "saveNextBtn", "rulesDialog", "rulesList",
  "lightboxDialog", "lightboxTitle", "lightboxImg", "lightboxLicense",
  "zoomViewport", "zoomOutBtn", "zoomInBtn", "zoomResetBtn", "zoomReadout",
];

export function collectDomElements() {
  const els = {
    mainWorkspace: document.getElementById("main-workspace"),
    layer1Heading: document.getElementById("layer1-heading"),
  };
  for (const id of DOM_IDS) {
    els[id] = document.getElementById(id);
  }
  return els;
}
