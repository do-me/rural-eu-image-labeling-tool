// Offline draft storage, payload assembly, and client-side annotation validation

import { getSelectedRadio, setSelectedRadio } from "./taxonomy_ui.js";
import { storageGet, storageRemove, storageSet } from "./theme.js";

function generateRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
}

function draftKey(sessionId, imageId) {
  return `rl_draft:${sessionId}:${imageId}`;
}

export function saveLocalDraft(sessionId, imageId, payload, previousId) {
  const existing = loadLocalDraft(sessionId, imageId);
  if (existing && existing.client_request_id !== previousId) return false;
  const stamped = { ...payload, draft_saved_at: new Date().toISOString() };
  return storageSet("local", draftKey(sessionId, imageId), JSON.stringify(stamped));
}

export function loadLocalDraft(sessionId, imageId) {
  const raw = storageGet("local", draftKey(sessionId, imageId));
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function clearLocalDraft(sessionId, imageId, requestId) {
  if (!requestId || loadLocalDraft(sessionId, imageId)?.client_request_id !== requestId) return;
  storageRemove("local", draftKey(sessionId, imageId));
}

export function buildAnnotationPayload(state, els, status = "submitted") {
  const item = state.filtered[state.currentIndex];
  const usability = getSelectedRadio("stage0_usability");
  const viewpoint = getSelectedRadio("stage0_viewpoint");
  const isNonOutdoor = state.nonOutdoorGates.has(usability);
  const labelsObj = {};
  for (const [code, entry] of state.selected.entries()) {
    labelsObj[code] = { certainty: entry.certainty, subtypes: [...entry.subtypes] };
  }
  const latest = state.draftsByImageId[item.image_id] || state.savedByImageId[item.image_id];
  return {
    session_id: state.session.session_id,
    image_id: item.image_id,
    client_request_id: generateRequestId(),
    base_revision: latest?.revision || 0,
    dominant_tie: !isNonOutdoor && state.selected.size > 1 && state.dominantExplicit && !state.dominantCode,
    status,
    stage0_usability: usability,
    stage0_viewpoint: isNonOutdoor ? null : viewpoint || null,
    labels: isNonOutdoor ? {} : labelsObj,
    dominant_code: isNonOutdoor ? null : state.dominantCode || null,
    flagged_uncertain: Boolean(els.flagUncertain?.checked),
    unmapped_feature: Boolean(els.unmappedFeature?.checked),
    historic_or_archival_photo: Boolean(els.historicArchival?.checked),
    notes: (els.notesInput?.value || "").trim(),
    elapsed_ms: Math.min(3_600_000, Math.max(0, Date.now() - state.imageOpenedAt)),
  };
}

function validateSelectedSubtypes(payload, state, els, selectTab, expandCard) {
  const buildErr = (code, meta, axisTab, msg, redirectMsg) => {
    if (meta) selectTab(axisTab);
    if (expandCard) expandCard(code);
    return {
      targetTab: axisTab,
      msg,
      redirectMsg,
      focusEl:
        els.subtypeDrawer?.querySelector("input:not(:disabled)") ||
        document.getElementById(`ax${meta?._axisIdx}_${code}`),
    };
  };
  for (const [code, val] of Object.entries(payload.labels)) {
    const subs = val.subtypes || [];
    const meta = state.labelIndex.get(code);
    const labelStr = meta ? `${meta.label} (${code})` : code;
    const axisTab = meta ? String(meta._axisIdx) : state.activeTab;
    if (state.requiredSubtypeParents.has(code) && subs.length === 0) {
      return buildErr(
        code,
        meta,
        axisTab,
        `${labelStr} requires selecting at least one subtype.`,
        `Pick a subtype for ${labelStr} in the panel below, then click Confirm & Next.`
      );
    }
    if (subs.includes("type_unclear") && subs.length > 1) {
      return buildErr(
        code,
        meta,
        axisTab,
        `${labelStr}: choose 'Unclear / cannot tell' alone or pick specific subtypes.`,
        `Adjust the subtype selection for ${labelStr} below before confirming.`
      );
    }
  }
  return null;
}

export function validateAnnotationPayload(payload, state, els, selectTab, expandCard) {
  if (!payload.stage0_usability) {
    selectTab("stage0");
    return {
      targetTab: "stage0",
      msg: "Select a Frame usability option in Scene & View first.",
      redirectMsg: "Select a Frame usability option below, then click Confirm & Next.",
      focusEl: els.usabilityOptions?.querySelector("input"),
    };
  }
  if (state.nonOutdoorGates.has(payload.stage0_usability)) return null;

  if (!state.viewpointOptionalGates.has(payload.stage0_usability) && !payload.stage0_viewpoint) {
    selectTab("stage0");
    return {
      targetTab: "stage0",
      msg: "Select a Camera viewpoint in Scene & View.",
      redirectMsg: "Select a Camera viewpoint below, then click Confirm & Next.",
      focusEl: els.viewpointOptions?.querySelector("input"),
    };
  }
  const selectedCodes = Object.keys(payload.labels);
  if (state.requiresLayer1Gates.has(payload.stage0_usability) && selectedCodes.length === 0) {
    const destTab = state.activeTab === "stage0" || state.activeTab === "summary" ? "0" : state.activeTab;
    if (destTab !== state.activeTab) selectTab(destTab);
    return {
      targetTab: destTab,
      msg: "For an Outdoor scene, select at least one visible feature across Tabs 1 to 5.",
      redirectMsg: "Select at least one visible feature (or choose 'No matching feature' in Summary).",
      focusEl: els.taxonomySearch,
    };
  }
  if (selectedCodes.length > 1) {
    for (const fb of state.exclusiveFallbackCodes || []) {
      if (payload.labels[fb]) {
        selectTab("summary");
        return {
          targetTab: "summary",
          msg: `No matching feature (${fb}) must be selected alone.`,
          redirectMsg: `No matching feature (${fb}) cannot be combined with other classes — adjust in Summary.`,
          focusEl: els.qa00FooterBtn,
        };
      }
    }
  }
  const subErr = validateSelectedSubtypes(payload, state, els, selectTab, expandCard);
  if (subErr) return subErr;
  if (selectedCodes.length >= 2 && !payload.dominant_code && !state.dominantExplicit) {
    selectTab("summary");
    return {
      targetTab: "summary",
      msg: "Choose one dominant feature or select 'No single dominant feature' in Summary before confirming.",
      redirectMsg: "Almost done — pick one dominant feature (or 'No single dominant feature') below, then click Confirm & Next.",
      focusEl: els.dominantNone,
    };
  }
  return null;
}

export function resetEmptyWorkspace(state, els, refreshViews) {
  els.blindIdBadge.textContent = "NONE";
  els.savedBadge.textContent = "Empty";
  els.savedBadge.className = "badge badge-muted";
  els.activePhoto.removeAttribute("src");
  els.prevBtn.disabled = true;
  els.nextBtn.disabled = true;
  els.saveStayBtn.disabled = true;
  els.saveNextBtn.disabled = true;
  if (els.resetBtn) els.resetBtn.disabled = true;
  if (els.layer1ScrollArea) els.layer1ScrollArea.inert = true;
  if (els.axisTablist) els.axisTablist.inert = true;
  if (els.taxonomySearchBar) els.taxonomySearchBar.inert = true;
  if (els.taxonomySearch) els.taxonomySearch.value = "";
  state.tabBeforeSearch = null;
  setSelectedRadio("stage0_usability", "");
  setSelectedRadio("stage0_viewpoint", "");
  state.selected.clear();
  state.expandedCardCode = null;
  state.dominantCode = "";
  state.dominantExplicit = false;
  state.dominantAutoAssigned = false;
  if (els.historicArchival) els.historicArchival.checked = false;
  if (els.flagUncertain) els.flagUncertain.checked = false;
  if (els.unmappedFeature) els.unmappedFeature.checked = false;
  if (els.notesInput) els.notesInput.value = "";
  state.dirty = false;
  state.clearedNotSaved = false;
  refreshViews();
}

export function populateFormFromSource(state, els, source) {
  state.selected.clear();
  state.expandedCardCode = null;
  state.dominantCode = "";
  state.dominantExplicit = false;
  state.dominantAutoAssigned = false;
  els.taxonomySearch.value = "";
  if (source) {
    setSelectedRadio("stage0_usability", source.stage0_usability || "");
    setSelectedRadio("stage0_viewpoint", source.stage0_viewpoint || "");
    for (const [code, details] of Object.entries(source.labels || {})) {
      state.selected.set(code, {
        certainty: details.certainty || "clear",
        subtypes: new Set(details.subtypes || []),
      });
    }
    state.dominantCode = source.dominant_code || "";
    const soleCode = state.selected.size === 1 ? state.selected.keys().next().value : "";
    const isSingletonDominant =
      Boolean(soleCode) &&
      state.dominantCode === soleCode &&
      !state.exclusiveFallbackCodes?.has(soleCode);
    state.dominantExplicit = Boolean(source.dominant_code || source.dominant_tie) || source.status === "submitted";
    state.dominantAutoAssigned = isSingletonDominant;
    if (els.historicArchival) els.historicArchival.checked = Boolean(source.historic_or_archival_photo);
    if (els.flagUncertain) els.flagUncertain.checked = Boolean(source.flagged_uncertain);
    if (els.unmappedFeature) els.unmappedFeature.checked = Boolean(source.unmapped_feature);
    if (els.notesInput) els.notesInput.value = source.notes || "";
  } else {
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    if (els.historicArchival) els.historicArchival.checked = false;
    if (els.flagUncertain) els.flagUncertain.checked = false;
    if (els.unmappedFeature) els.unmappedFeature.checked = false;
    if (els.notesInput) els.notesInput.value = "";
  }
}
