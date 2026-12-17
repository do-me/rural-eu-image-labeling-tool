// Offline draft storage, payload assembly, and client-side annotation validation

import { getSelectedRadio, setSelectedRadio } from "/static/taxonomy_ui.js";
import { storageGet, storageRemove, storageSet } from "/static/theme.js";

function generateRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
}

function draftKey(sessionId, imageId) {
  return `rl_draft:${sessionId}:${imageId}`;
}

export function saveLocalDraft(sessionId, imageId, payload, baseRevision = 0) {
  const stamped = { ...payload, base_revision: baseRevision, draft_saved_at: new Date().toISOString() };
  storageSet(localStorage, draftKey(sessionId, imageId), JSON.stringify(stamped));
}

export function loadLocalDraft(sessionId, imageId) {
  const raw = storageGet(localStorage, draftKey(sessionId, imageId));
  if (!raw) return null;
  try {
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function clearLocalDraft(sessionId, imageId) {
  storageRemove(localStorage, draftKey(sessionId, imageId));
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
  if (!state.pendingRequestId) state.pendingRequestId = generateRequestId();
  return {
    session_id: state.session.session_id,
    image_id: item.image_id,
    client_request_id: state.pendingRequestId,
    status,
    stage0_usability: usability,
    stage0_viewpoint: isNonOutdoor ? null : viewpoint || null,
    labels: isNonOutdoor ? {} : labelsObj,
    dominant_code: isNonOutdoor ? null : state.dominantCode || null,
    flagged_uncertain: els.flagUncertain.checked,
    unmapped_feature: Boolean(els.unmappedFeature?.checked),
    historic_or_archival_photo: Boolean(els.historicArchival?.checked),
    notes: els.notesInput.value.trim(),
    elapsed_ms: Math.min(3_600_000, Math.max(0, Date.now() - state.imageOpenedAt)),
  };
}

export function validateAnnotationPayload(payload, state, els, selectTab) {
  if (!payload.stage0_usability) {
    return { msg: "Select a Stage 0 usability gate first.", focusEl: els.usabilityOptions.querySelector("input") };
  }
  if (state.nonOutdoorGates.has(payload.stage0_usability)) return null;

  if (!state.viewpointOptionalGates.has(payload.stage0_usability) && !payload.stage0_viewpoint) {
    return { msg: "Select a Stage 0 camera viewpoint.", focusEl: els.viewpointOptions.querySelector("input") };
  }
  const selectedCodes = Object.keys(payload.labels);
  if (state.requiresLayer1Gates.has(payload.stage0_usability) && selectedCodes.length === 0) {
    return { msg: "For Outdoor scene, select at least one visible Layer 1 feature.", focusEl: els.taxonomySearch };
  }
  if (selectedCodes.length >= 2 && !payload.dominant_code && !state.dominantExplicit) {
    return {
      msg: "Choose one dominant feature or actively click 'No single dominant' before confirming.",
      focusEl: els.dominantNone,
    };
  }
  if (selectedCodes.length > 1) {
    for (const fb of state.exclusiveFallbackCodes || []) {
      if (payload.labels[fb]) {
        return {
          msg: `Code ${fb} must be selected alone (use Unmapped feature for notable extra landmarks).`,
          focusEl: els.taxonomySearch,
        };
      }
    }
  }
  for (const [code, val] of Object.entries(payload.labels)) {
    const subs = val.subtypes || [];
    if (state.requiredSubtypeParents.has(code) && subs.length === 0) {
      const meta = state.labelIndex.get(code);
      const prefix = state.activeTab === "all" ? "all" : `ax${meta?._axisIdx}`;
      if (meta && state.activeTab !== "all") selectTab(String(meta._axisIdx));
      return {
        msg: `Class ${code} requires selecting at least one subtype.`,
        focusEl: document.getElementById(`${prefix}_${code}`),
      };
    }
    if (subs.includes("type_unclear") && subs.length > 1) {
      const meta = state.labelIndex.get(code);
      const prefix = state.activeTab === "all" ? "all" : `ax${meta?._axisIdx}`;
      if (meta && state.activeTab !== "all") selectTab(String(meta._axisIdx));
      return {
        msg: `Class ${code}: select type_unclear alone or pick specific subtypes.`,
        focusEl: document.getElementById(`${prefix}_${code}`),
      };
    }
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
  els.zoomBtn.disabled = true;
  els.activePhotoBtn.disabled = true;
  els.saveStayBtn.disabled = true;
  els.saveNextBtn.disabled = true;
  state.selected.clear();
  state.dominantCode = "";
  state.dominantExplicit = false;
  state.dominantAutoAssigned = false;
  if (els.historicArchival) els.historicArchival.checked = false;
  els.flagUncertain.checked = false;
  if (els.unmappedFeature) els.unmappedFeature.checked = false;
  els.notesInput.value = "";
  state.dirty = false;
  refreshViews();
}

export function populateFormFromSource(state, els, source) {
  state.selected.clear();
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
    state.dominantExplicit = Boolean(source.dominant_code) || source.status === "submitted";
    state.dominantAutoAssigned = isSingletonDominant;
    if (els.historicArchival) els.historicArchival.checked = Boolean(source.historic_or_archival_photo);
    els.flagUncertain.checked = Boolean(source.flagged_uncertain);
    if (els.unmappedFeature) els.unmappedFeature.checked = Boolean(source.unmapped_feature);
    els.notesInput.value = source.notes || "";
  } else {
    setSelectedRadio("stage0_usability", state.defaultUsabilityCode);
    setSelectedRadio("stage0_viewpoint", state.defaultViewpointCode);
    if (els.historicArchival) els.historicArchival.checked = false;
    els.flagUncertain.checked = false;
    if (els.unmappedFeature) els.unmappedFeature.checked = false;
    els.notesInput.value = "";
  }
}
