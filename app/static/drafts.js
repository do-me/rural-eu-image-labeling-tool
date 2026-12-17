// Offline draft storage, payload assembly, and client-side annotation validation

import { getSelectedRadio } from "/static/taxonomy_ui.js";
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
    notes: els.notesInput.value.trim(),
    elapsed_ms: Math.min(3_600_000, Math.max(0, Date.now() - state.imageOpenedAt)),
  };
}

export function validateAnnotationPayload(payload, state, els, selectTab) {
  if (!payload.stage0_usability) {
    return { msg: "Select a Stage 0 usability gate first.", focusEl: els.usabilityOptions.querySelector("input") };
  }
  if (state.nonOutdoorGates.has(payload.stage0_usability)) return null;

  if (!payload.stage0_viewpoint) {
    return { msg: "Select a Stage 0 camera viewpoint.", focusEl: els.viewpointOptions.querySelector("input") };
  }
  const selectedCodes = Object.keys(payload.labels);
  if (state.requiresLayer1Gates.has(payload.stage0_usability) && selectedCodes.length === 0) {
    return { msg: "For Outdoor scene, select at least one visible Layer 1 feature.", focusEl: els.taxonomySearch };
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
