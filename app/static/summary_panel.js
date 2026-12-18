// Summary & Confirm tab: Selected features, Dominant feature radios, scene flags, notes, and QA00

import { initVerticalSplitter } from "/static/splitter.js";
import { getSelectedRadio } from "/static/taxonomy_ui.js";

const FLAG_SPECS = [
  {
    id: "historicArchival",
    name: "historic_or_archival_photo",
    title: "Historic / archival photo",
    desc: "Check for 19th/20th-century archival prints or vintage scans (modern B&W alone does not qualify).",
  },
  {
    id: "flagUncertain",
    name: "flagged_uncertain",
    title: "Flag borderline / uncertain",
    desc: "Flag when framing, occlusion, or class boundaries leave genuine doubt for review.",
  },
  {
    id: "unmappedFeature",
    name: "unmapped_feature",
    title: "Unmapped notable rural feature",
    desc: "Check when a prominent feature is outside the 62 classes and note it below.",
  },
];

function createConfidenceSelect(code, certainty, readOnly, onChange) {
  const sel = document.createElement("select");
  sel.id = `sum_cert_${code}`;
  sel.className = "confidence-select";
  sel.setAttribute("aria-label", `Confidence for ${code}`);
  sel.disabled = readOnly;
  sel.append(
    new Option("Certain", "clear", false, certainty !== "probable"),
    new Option("Likely", "probable", false, certainty === "probable")
  );
  sel.addEventListener("change", () => onChange(sel.value));
  return sel;
}

function getSubtypeLabel(meta, slug) {
  if (meta?.subtype_labels?.[slug]) return meta.subtype_labels[slug];
  if (slug === "type_unclear") return "Unclear / cannot tell";
  return slug.replaceAll("_", " ");
}

function buildSelectedColumn(onDominantNone) {
  const leftCol = document.createElement("section");
  leftCol.className = "summary-card";
  leftCol.setAttribute("aria-labelledby", "summarySelectedHeading");

  const leftHead = document.createElement("div");
  leftHead.className = "summary-card-head";
  const h3 = document.createElement("h3");
  h3.id = "summarySelectedHeading";
  h3.textContent = "Selected features & dominant focus";
  const countBadge = document.createElement("span");
  countBadge.id = "selectedCountBadge";
  countBadge.className = "badge badge-accent";
  countBadge.textContent = "0 selected";
  leftHead.append(h3, countBadge);

  const domHint = document.createElement("p");
  domHint.id = "dominantGuideText";
  domHint.className = "field-hint";
  domHint.textContent = "Pick the single visually dominant feature using the radio button, or choose 'No single dominant' for ties.";

  const selectedList = document.createElement("div");
  selectedList.id = "selectedList";
  selectedList.className = "summary-selected-list";

  const noneRow = document.createElement("div");
  noneRow.id = "dominantNoneRow";
  noneRow.className = "dominant-none-card";
  const noneRadio = document.createElement("input");
  noneRadio.type = "radio";
  noneRadio.id = "dominant_none";
  noneRadio.name = "dominant_code";
  noneRadio.value = "";
  noneRadio.setAttribute("form", "annotationForm");
  noneRadio.addEventListener("change", () => {
    if (noneRadio.checked) onDominantNone();
  });
  const noneLbl = document.createElement("label");
  noneLbl.htmlFor = "dominant_none";
  noneLbl.textContent = "No single dominant feature (visual tie across selected features)";
  noneRow.append(noneRadio, noneLbl);

  leftCol.append(leftHead, domHint, selectedList, noneRow);
  return { leftCol, countBadge, selectedList, noneRadio, noneRow };
}

function buildFlagsColumn(callbacks) {
  const rightCol = document.createElement("section");
  rightCol.className = "summary-card";
  rightCol.setAttribute("aria-labelledby", "summaryFlagsHeading");

  const h3 = document.createElement("h3");
  h3.id = "summaryFlagsHeading";
  h3.textContent = "Scene flags & notes";

  const flagsList = document.createElement("div");
  flagsList.className = "summary-flags-list";
  for (const spec of FLAG_SPECS) {
    const row = document.createElement("div");
    row.className = "summary-flag-row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.id = spec.id;
    cb.name = spec.name;
    cb.setAttribute("form", "annotationForm");
    cb.addEventListener("change", () => callbacks.onFlagChange());
    const lbl = document.createElement("label");
    lbl.htmlFor = spec.id;
    const t = document.createElement("span");
    t.className = "summary-flag-title";
    t.textContent = spec.title;
    const d = document.createElement("span");
    d.className = "summary-flag-desc";
    d.textContent = spec.desc;
    lbl.append(t, d);
    row.append(cb, lbl);
    flagsList.appendChild(row);
  }

  const noteGroup = document.createElement("div");
  noteGroup.className = "field-group";
  const noteLbl = document.createElement("label");
  noteLbl.htmlFor = "notesInput";
  noteLbl.textContent = "Optional visual note";
  const noteInput = document.createElement("textarea");
  noteInput.id = "notesInput";
  noteInput.name = "notes";
  noteInput.rows = 3;
  noteInput.maxLength = 600;
  noteInput.placeholder = "Describe any unmapped feature or borderline cue...";
  noteInput.setAttribute("form", "annotationForm");
  noteInput.addEventListener("input", () => callbacks.onNotesInput());
  noteInput.addEventListener("blur", () => callbacks.onNotesBlur());
  noteGroup.append(noteLbl, noteInput);

  const qaBox = document.createElement("div");
  qaBox.className = "summary-qa00-box";
  const qaTitle = document.createElement("div");
  qaTitle.className = "summary-qa00-title";
  qaTitle.textContent = "Fallback if nothing matches";
  const qaDesc = document.createElement("p");
  qaDesc.className = "field-hint";
  qaDesc.textContent = "Only after checking all 5 feature axes: select this alone if a usable outdoor scene matches zero classes.";
  const qaBtn = document.createElement("button");
  qaBtn.id = "qa00FooterBtn";
  qaBtn.type = "button";
  qaBtn.className = "btn btn-sm btn-secondary qa00-btn";
  qaBtn.setAttribute("aria-pressed", "false");
  qaBtn.textContent = "No matching feature (QA00)";
  qaBtn.addEventListener("click", () => callbacks.onToggleQa00());
  qaBox.append(qaTitle, qaDesc, qaBtn);

  rightCol.append(h3, flagsList, noteGroup, qaBox);
  return { rightCol, noteInput, qaBtn };
}

export function buildSummaryPanelSkeleton(panelInner, _state, callbacks) {
  panelInner.textContent = "";
  const split = document.createElement("div");
  split.id = "summarySplitGrid";
  split.className = "summary-split-grid";

  const left = buildSelectedColumn(callbacks.onDominantNone);
  const right = buildFlagsColumn(callbacks);

  const splitter = document.createElement("div");
  splitter.id = "summarySplitter";
  splitter.className = "panel-splitter summary-splitter";
  splitter.setAttribute("role", "separator");
  splitter.setAttribute("aria-orientation", "vertical");
  splitter.setAttribute("aria-label", "Resize selected features and scene flags columns");
  splitter.tabIndex = 0;
  splitter.title = "Drag to resize columns (double-click to reset)";

  split.append(left.leftCol, splitter, right.rightCol);
  panelInner.appendChild(split);

  initVerticalSplitter(split, splitter, {
    storageKey: "rl_summary_split_ratio",
    cssVar: "--summary-left-pct",
    defaultPct: 56,
    minPct: 34,
    maxPct: 72,
  });

  return {
    selectedCountBadge: left.countBadge,
    selectedList: left.selectedList,
    dominantNone: left.noneRadio,
    dominantNoneRow: left.noneRow,
    historicArchival: document.getElementById("historicArchival"),
    flagUncertain: document.getElementById("flagUncertain"),
    unmappedFeature: document.getElementById("unmappedFeature"),
    notesInput: right.noteInput,
    qa00FooterBtn: right.qaBtn,
  };
}

function buildSummaryFeatureRow(code, entry, state, readOnly, callbacks) {
  const meta = state.labelIndex.get(code);
  const isFallback = state.exclusiveFallbackCodes?.has(code);
  const row = document.createElement("div");
  row.className = `summary-feat-row${state.dominantCode === code ? " is-dominant" : ""}`;

  const radio = document.createElement("input");
  radio.type = "radio";
  radio.name = "dominant_code";
  radio.id = `dom_${code}`;
  radio.value = code;
  radio.setAttribute("form", "annotationForm");
  radio.checked = state.dominantCode === code;
  radio.disabled = readOnly || isFallback;
  radio.title = "Mark as visually dominant feature";
  radio.addEventListener("change", () => {
    if (radio.checked) callbacks.onDominantChange(code);
  });

  const info = document.createElement("div");
  info.className = "summary-feat-info";

  const titleLine = document.createElement("div");
  titleLine.className = "summary-feat-titleline";
  const lbl = document.createElement("label");
  lbl.htmlFor = radio.id;
  lbl.className = "summary-feat-label";
  const codeSpan = document.createElement("span");
  codeSpan.className = "tax-code";
  codeSpan.textContent = code;
  lbl.append(codeSpan, document.createTextNode(meta ? meta.label : code));
  titleLine.appendChild(lbl);

  if (!isFallback) {
    const jumpBtn = document.createElement("button");
    jumpBtn.type = "button";
    jumpBtn.className = "btn-link-sm";
    jumpBtn.textContent = "View card";
    jumpBtn.addEventListener("click", () => callbacks.onJumpToCode(code));
    titleLine.appendChild(jumpBtn);
  }
  info.appendChild(titleLine);

  if (entry.subtypes.size > 0) {
    const subRow = document.createElement("div");
    subRow.className = "selected-subtypes-chips";
    for (const s of entry.subtypes) {
      const pill = document.createElement("span");
      pill.className = "subtype-summary-pill";
      pill.textContent = getSubtypeLabel(meta, s);
      subRow.appendChild(pill);
    }
    info.appendChild(subRow);
  } else if (state.requiredSubtypeParents.has(code)) {
    const missBtn = document.createElement("button");
    missBtn.type = "button";
    missBtn.className = "btn-warn-chip";
    missBtn.textContent = "Subtype required — click to pick";
    missBtn.addEventListener("click", () => callbacks.onJumpToCode(code, true));
    info.appendChild(missBtn);
  }

  const controls = document.createElement("div");
  controls.className = "summary-feat-controls";
  if (!isFallback) {
    controls.appendChild(
      createConfidenceSelect(code, entry.certainty, readOnly, (val) => callbacks.onCertaintyChange(entry, val))
    );
  }
  if (!readOnly) {
    const rmBtn = document.createElement("button");
    rmBtn.type = "button";
    rmBtn.className = "btn-icon-remove";
    rmBtn.setAttribute("aria-label", `Remove ${code}`);
    rmBtn.title = `Remove ${code}`;
    rmBtn.textContent = "\u00d7";
    rmBtn.addEventListener("click", () => callbacks.onRemoveCode(code));
    controls.appendChild(rmBtn);
  }

  row.append(radio, info, controls);
  return row;
}

function reconcileDominantState(state) {
  const count = state.selected.size;
  if (count === 0) {
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
    return;
  }
  if (count === 1) {
    const [onlyCode] = state.selected.keys();
    if (state.exclusiveFallbackCodes?.has(onlyCode)) {
      state.dominantCode = "";
      state.dominantExplicit = true;
      state.dominantAutoAssigned = false;
    } else if (state.dominantCode !== onlyCode) {
      state.dominantCode = onlyCode;
      state.dominantExplicit = true;
      state.dominantAutoAssigned = true;
    }
  } else if (state.dominantAutoAssigned) {
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
  }
}

export function renderSummarySelectedList(state, els, callbacks) {
  if (!els.selectedList || !els.selectedCountBadge) return;
  const readOnly = Boolean(state.tutorialMode);
  const count = state.selected.size;
  els.selectedCountBadge.textContent = `${count} selected`;

  const sumTabCount = document.getElementById("tabCount-summary");
  const sumTabBtn = document.getElementById("tab-summary");
  if (sumTabCount) sumTabCount.textContent = String(count);

  reconcileDominantState(state);
  const needsDominance = count >= 2 && !state.dominantCode && !state.dominantExplicit;
  if (sumTabBtn) {
    sumTabBtn.classList.toggle("has-hits", count > 0);
    sumTabBtn.classList.toggle("needs-attention", needsDominance);
  }

  els.selectedList.textContent = "";
  if (count === 0) {
    const gate = getSelectedRadio("stage0_usability");
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = state.nonOutdoorGates.has(gate)
      ? "Non-outdoor scene — Layer 1 features are skipped."
      : "No Layer 1 features selected yet. Pick visible features across tabs 1 to 5.";
    els.selectedList.appendChild(p);
    if (els.dominantNone) {
      els.dominantNone.checked = false;
      els.dominantNone.disabled = true;
    }
    els.dominantNoneRow?.classList.remove("needs-attention");
    return;
  }

  const onlyFallback = count === 1 && state.exclusiveFallbackCodes?.has(state.selected.keys().next().value);
  if (els.dominantNone) {
    els.dominantNone.disabled = readOnly || onlyFallback || count < 2;
    els.dominantNone.checked = state.dominantCode === "" && Boolean(state.dominantExplicit) && !onlyFallback;
  }
  els.dominantNoneRow?.classList.toggle("needs-attention", needsDominance);

  if (needsDominance) {
    const warn = document.createElement("div");
    warn.className = "inline-alert is-warn";
    warn.textContent = "Multiple features selected: pick one dominant feature below or click 'No single dominant feature'.";
    els.selectedList.appendChild(warn);
  }

  for (const [code, entry] of state.selected.entries()) {
    els.selectedList.appendChild(buildSummaryFeatureRow(code, entry, state, readOnly, callbacks));
  }
}
