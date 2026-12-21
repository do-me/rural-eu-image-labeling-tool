// Offline draft storage, payload assembly, and client-side annotation validation

import { getSelectedRadio, setSelectedRadio } from "./taxonomy_ui.js";
import { storageGet, storageRemove, storageSet } from "./theme.js";

function generateRequestId() {
  if (window.crypto && typeof window.crypto.randomUUID === "function") {
    return window.crypto.randomUUID();
  }
  return `req_${Date.now()}_${Math.random().toString(36).slice(2, 12)}`;
}

function prefix(sessionId, imageId) {
  return `rl_draft:${sessionId}:${imageId}`;
}

function validCopy(value, sessionId, imageId) {
  function valid(payload) {
    return payload?.session_id === sessionId && payload.image_id === imageId &&
      typeof payload.client_request_id === "string" && payload.client_request_id.length > 0 &&
      ["draft", "submitted"].includes(payload.status) &&
      Number.isSafeInteger(payload.base_revision) && payload.base_revision >= 0 &&
      payload.labels && typeof payload.labels === "object" &&
      Object.values(payload.labels).every((label) => Array.isArray(label?.subtypes));
  }
  if (!valid(value)) return false;
  if (value.pending === undefined) return true;
  return Array.isArray(value.pending) && Number.isSafeInteger(value.seq) &&
    value.pending.every((op) => Number.isSafeInteger(op?.seq) && op.seq >= 0 &&
      op.seq <= value.seq && valid(op.payload));
}

function copiesFor(sessionId, imageId = "") {
  const name = prefix(sessionId, imageId);
  try {
    return Object.keys(localStorage)
      .filter((k) => imageId ? k === name || k.startsWith(name + ":") : k.startsWith(name))
      .map((key) => {
        const raw = localStorage.getItem(key);
        try {
          const value = JSON.parse(raw);
          if (validCopy(value, sessionId, key.split(":")[2])) {
            return { ...value, key };
          }
        } catch (error) {
          console.warn("Unreadable local edits", error);
        }
        return { key, unreadable: true, raw };
      });
  } catch (error) {
    console.warn("Could not read local edits", error);
    return [];
  }
}

export function loadLocalDraft(sessionId, imageId) {
  return copiesFor(sessionId, imageId).filter((copy) => !copy.unreadable)
    .sort((a, b) => String(b.draft_saved_at).localeCompare(a.draft_saved_at))[0] || null;
}

export function findPendingImage(sessionId, images) {
  const copies = copiesFor(sessionId);
  const known = new Set(images.map((item) => item.image_id));
  const pending = copies.filter((c) => known.has(c.image_id));
  if (copies.length > 1 || copies.length !== pending.length) {
    const dialog = document.createElement("dialog");
    dialog.className = "recovery-dialog";
    const msg = document.createElement("p");
    msg.textContent =
      "Multiple, unreadable, or unassigned local edits were found in this browser. Download a copy for review before discarding.";
    const actions = document.createElement("div");
    actions.className = "recovery-actions";
    const link = document.createElement("a");
    link.className = "btn btn-sm btn-secondary";
    link.download = "recovered-edits.json";
    link.href = URL.createObjectURL(new Blob([JSON.stringify(copies, null, 2)], { type: "application/json" }));
    link.textContent = "Download recovered edits";
    const discard = document.createElement("button");
    discard.type = "button";
    discard.className = "btn btn-sm btn-ghost";
    discard.textContent = "Discard recovered copies";
    discard.onclick = () => {
      if (!window.confirm("Remove these recovered local copies from this browser? Saved server labels are untouched.")) return;
      for (const copy of copies) clearLocalDraft(copy.key);
      dialog.close();
    };
    const close = document.createElement("button");
    close.type = "button";
    close.className = "btn btn-sm btn-primary";
    close.textContent = "Continue";
    close.onclick = () => dialog.close();
    dialog.onclose = () => {
      URL.revokeObjectURL(link.href);
      dialog.remove();
    };
    actions.append(link, discard, close);
    dialog.append(msg, actions);
    document.body.append(dialog);
    dialog.showModal();
  }
  return pending[0]?.image_id;
}

export function clearLocalDraft(key) {
  if (key) storageRemove("local", key);
}

export function persistEdits(state, els) {
  const pending = state.operations;
  const last = pending.at(-1);
  const latest = last?.seq === state.editSeq ? last.payload : buildAnnotationPayload(state, els, "draft");
  const key = `${prefix(latest.session_id, latest.image_id)}:${generateRequestId()}`;
  const raw = JSON.stringify({ ...latest, conflict: state.conflicted, pending, seq: state.editSeq, draft_saved_at: new Date().toISOString() });
  if (!storageSet("local", key, raw) || storageGet("local", key) !== raw) return false;
  clearLocalDraft(state.localId);
  state.localId = key;
  return true;
}

export function restoreOperations(state, draft) {
  state.localId = draft?.key || null;
  state.editSeq = draft?.seq || 0;
  if (!draft) return [];
  if (draft.pending) return draft.pending;
  const { key: _key, draft_saved_at: _date, ...payload } = draft;
  return payload.client_request_id ? [{ payload, seq: 0 }] : [];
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
    if ((subs.includes("type_unclear") || subs.includes("role_unclear")) && subs.length > 1) {
      return buildErr(
        code,
        meta,
        axisTab,
        `${labelStr}: select the unclear subtype alone or pick specific subtypes.`,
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
    state.dominantExplicit =
      Boolean(source.dominant_code || source.dominant_tie) ||
      (source.status === "submitted" && state.selected.size >= 2);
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
