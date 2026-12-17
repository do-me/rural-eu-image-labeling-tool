// Taxonomy tabs, Stage-0 options, Layer-1 class cards, exemplar modal, and selected chips

const SHORT_GATE_LABELS = {
  PG_OUTDOOR_SCENE: "Outdoor scene",
  PG_OUTDOOR_CLOSEUP: "Outdoor close-up",
  PG_INDOOR: "Indoor",
  PG_PORTRAIT_SELFIE: "Portrait / selfie",
  PG_NON_PHOTO_GRAPHIC: "Non-photo / map",
  PG_UNUSABLE_TECHNICAL: "Unusable / blurry",
};

const SHORT_VP_LABELS = {
  VP_GROUND: "Ground eye-level",
  VP_ROAD_CORRIDOR: "Road / dashcam",
  VP_ELEVATED: "Elevated / ridge",
  VP_AERIAL: "Aerial / drone",
  VP_WATERBORNE: "Waterborne",
  VP_UNCLEAR: "Unclear",
};

const GRANULAR_AXIS_SHORT = {
  axis_1_land_cover_landforms: "Land",
  axis_2_built_infrastructure: "Built",
  axis_3_activities_uses: "Activity",
  axis_4_condition_character: "Condition",
  axis_5_organisms: "Organisms",
};

export function getSelectedRadio(name) {
  const checked = document.querySelector(`input[name="${name}"]:checked`);
  return checked ? checked.value : "";
}

export function setSelectedRadio(name, value) {
  for (const r of document.querySelectorAll(`input[name="${name}"]`)) {
    r.checked = r.value === value;
  }
}

function formatSubtypeLabel(slug) {
  return slug.replaceAll("_", " ");
}

function buildTabButton(id, axisIdx, shortName, countText, numText = null, isAll = false) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.role = "tab";
  btn.className = isAll ? "axis-tab axis-tab-all" : "axis-tab";
  btn.id = id;
  btn.dataset.axisIdx = String(axisIdx);
  btn.setAttribute("aria-selected", axisIdx === "0" ? "true" : "false");
  btn.setAttribute("aria-controls", `panel-${axisIdx}`);
  if (numText !== null) {
    const num = document.createElement("span");
    num.className = "tab-num";
    num.textContent = numText;
    btn.appendChild(num);
  }
  const name = document.createElement("span");
  name.className = "tab-name";
  name.textContent = shortName;
  const count = document.createElement("span");
  count.className = "tab-count";
  count.id = `tabCount-${axisIdx}`;
  count.textContent = countText;
  btn.append(name, count);
  return btn;
}

function buildTabPanel(axisIdx, active) {
  const panel = document.createElement("div");
  panel.setAttribute("role", "tabpanel");
  panel.id = `panel-${axisIdx}`;
  panel.setAttribute("aria-labelledby", `tab-${axisIdx}`);
  if (!active) panel.hidden = "until-found";
  const inner = document.createElement("div");
  inner.className = "panel-inner";
  inner.id = `panelInner-${axisIdx}`;
  panel.appendChild(inner);
  return panel;
}

export function buildDynamicTabs(state, els, selectTab) {
  const axes = state.taxonomy.axes || [];
  const totalClasses = axes.reduce((acc, ax) => acc + (ax.labels || []).length, 0);
  els.layer1Heading.textContent = `Layer 1: Visible features (${axes.length} axes, ${totalClasses} classes)`;
  els.axisTablist.textContent = "";
  els.tabPanelsHost.textContent = "";

  axes.forEach((axis, idx) => {
    const shortName = GRANULAR_AXIS_SHORT[axis.id] || axis.label.split(":")[0].slice(0, 16);
    els.axisTablist.appendChild(
      buildTabButton(`tab-${idx}`, String(idx), shortName, `0/${axis.labels.length}`, String(idx + 1))
    );
    els.tabPanelsHost.appendChild(buildTabPanel(String(idx), idx === 0));
  });

  els.axisTablist.appendChild(
    buildTabButton("tab-all", "all", `All ${axes.length}`, `0/${totalClasses}`, null, true)
  );
  els.tabPanelsHost.appendChild(buildTabPanel("all", false));

  const tabBtns = [...els.axisTablist.querySelectorAll(".axis-tab")];
  tabBtns.forEach((tab, pos) => {
    tab.addEventListener("click", () => selectTab(tab.dataset.axisIdx));
    tab.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const delta = e.key === "ArrowRight" ? 1 : -1;
        const target = tabBtns[(pos + delta + tabBtns.length) % tabBtns.length];
        target.focus();
        selectTab(target.dataset.axisIdx);
      }
    });
    const panel = document.getElementById(`panel-${tab.dataset.axisIdx}`);
    if (panel) panel.addEventListener("beforematch", () => selectTab(tab.dataset.axisIdx));
  });
}

export function renderStage0Options(state, els, onGateChange, onViewpointChange) {
  els.usabilityOptions.textContent = "";
  for (const opt of state.taxonomy.stage_0_photo_gate.scene_usability.options) {
    const row = document.createElement("div");
    row.className = "stage-pill";
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "stage0_usability";
    input.id = `gate_${opt.code}`;
    input.value = opt.code;
    input.setAttribute("form", "annotationForm");
    input.required = true;
    input.addEventListener("change", onGateChange);

    const label = document.createElement("label");
    label.htmlFor = input.id;
    label.textContent = SHORT_GATE_LABELS[opt.code] || opt.label || opt.code;
    label.title = `${opt.code}: ${opt.definition || opt.label || ""}`;
    row.append(input, label);
    els.usabilityOptions.appendChild(row);
  }

  els.viewpointOptions.textContent = "";
  for (const opt of state.taxonomy.stage_0_photo_gate.viewpoint.options) {
    const row = document.createElement("div");
    row.className = "stage-pill";
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "stage0_viewpoint";
    input.id = `vp_${opt.code}`;
    input.value = opt.code;
    input.setAttribute("form", "annotationForm");
    input.addEventListener("change", onViewpointChange);

    const label = document.createElement("label");
    label.htmlFor = input.id;
    label.textContent = SHORT_VP_LABELS[opt.code] || opt.label || opt.code;
    label.title = `${opt.code}: ${opt.label || ""}`;
    row.append(input, label);
    els.viewpointOptions.appendChild(row);
  }
}

export function openExemplarModal(state, els, code) {
  const lbl = state.labelIndex.get(code);
  if (!lbl) return;
  const items = state.exemplars[code] || [];
  els.exemplarDialogTitle.textContent = `${lbl.code}: ${lbl.label}`;
  els.exemplarDialogSub.textContent = `${lbl._axisLabel} (${items.length} reference photos)`;
  els.exemplarDefinition.textContent = lbl.definition || "";
  els.exemplarCompass.textContent = lbl.compass_components?.length
    ? `Compass mapping: ${lbl.compass_components.join(", ")} (${(lbl.compass_functions || []).join(", ")})`
    : "";

  els.exemplarGallery.textContent = "";
  if (items.length === 0) {
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = "No reference photos attached for this class.";
    els.exemplarGallery.appendChild(p);
  } else {
    for (const ex of items) {
      const fig = document.createElement("figure");
      fig.className = "exemplar-card";
      const img = document.createElement("img");
      img.src = `/exemplars/${encodeURIComponent(ex.filename)}`;
      img.alt = `Reference example of ${lbl.code} ${lbl.label}`;
      img.width = 360;
      img.height = 270;
      const cap = document.createElement("figcaption");
      const left = document.createElement("span");
      left.textContent = `${ex.source} (${ex.region})`;
      const right = document.createElement("span");
      right.textContent = typeof ex.score === "number" ? `Match ${ex.score.toFixed(2)}` : "";
      cap.append(left, right);
      fig.append(img, cap);
      els.exemplarGallery.appendChild(fig);
    }
  }
  els.exemplarDialog.showModal();
}

export function renderRulesModal(state, els) {
  els.rulesList.textContent = "";
  for (const rule of state.taxonomy.core_disambiguation_rules || []) {
    const li = document.createElement("li");
    li.textContent = rule.replaceAll("—", ", ");
    els.rulesList.appendChild(li);
  }
}

function buildSubtypesBox(lbl, idPrefix, reqSub, curEntry, onSubtypeToggle) {
  const subFs = document.createElement("fieldset");
  subFs.className = "subtypes-box";
  const subLeg = document.createElement("legend");
  subLeg.textContent = reqSub ? "Select at least 1 subtype (required)" : "Optional subtypes";
  subFs.appendChild(subLeg);

  const subGrid = document.createElement("div");
  subGrid.className = "subtypes-grid";
  for (const subSlug of lbl.subtypes) {
    const chip = document.createElement("div");
    chip.className = "subtype-chip";
    const subCb = document.createElement("input");
    subCb.type = "checkbox";
    subCb.id = `${idPrefix}_sub_${lbl.code}_${subSlug}`;
    subCb.value = subSlug;
    subCb.checked = curEntry.subtypes.has(subSlug);
    subCb.addEventListener("change", () => onSubtypeToggle(curEntry, subSlug, subCb.checked));
    const subLbl = document.createElement("label");
    subLbl.htmlFor = subCb.id;
    subLbl.textContent = formatSubtypeLabel(subSlug);
    chip.append(subCb, subLbl);
    subGrid.appendChild(chip);
  }
  subFs.appendChild(subGrid);
  return subFs;
}

function buildExemplarStrip(lbl, exItems, onExpand) {
  const strip = document.createElement("div");
  strip.className = "card-exemplars";
  for (const ex of exItems.slice(0, 3)) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exemplar-thumb-btn";
    btn.title = `${lbl.code} reference example - click image to expand`;
    btn.setAttribute("aria-label", `Expand reference examples for ${lbl.code} ${lbl.label}`);
    btn.addEventListener("click", () => onExpand(lbl.code));

    const img = document.createElement("img");
    img.src = `/exemplars/${encodeURIComponent(ex.filename)}`;
    img.alt = `${lbl.code} example`;
    img.loading = "lazy";
    img.decoding = "async";
    btn.appendChild(img);
    strip.appendChild(btn);
  }
  return strip;
}

function buildClassCard(lbl, allowedSubset, idPrefix, state, callbacks) {
  const isChecked = state.selected.has(lbl.code);
  const isLocked = allowedSubset !== null && !allowedSubset.has(lbl.code);
  const reqSub = state.requiredSubtypeParents.has(lbl.code);
  const exItems = state.exemplars[lbl.code] || [];

  const card = document.createElement("div");
  card.className = `tax-card${isChecked ? " is-checked" : ""}${isLocked ? " is-locked" : ""}`;

  const top = document.createElement("div");
  top.className = "tax-card-top";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  cb.id = `${idPrefix}_${lbl.code}`;
  cb.name = "layer1_code";
  cb.value = lbl.code;
  cb.checked = isChecked;
  cb.disabled = isLocked;
  cb.addEventListener("change", () => callbacks.onFeatureToggle(lbl.code, cb.checked, cb.id));

  const labelEl = document.createElement("label");
  labelEl.className = "tax-card-label";
  labelEl.htmlFor = cb.id;

  const head = document.createElement("span");
  head.className = "tax-card-head";
  const codePill = document.createElement("span");
  codePill.className = "tax-code";
  codePill.textContent = lbl.code;
  head.append(codePill, document.createTextNode(lbl.label));
  if (reqSub) {
    const reqBadge = document.createElement("span");
    reqBadge.className = "req-pill";
    reqBadge.textContent = "Req subtype";
    head.appendChild(reqBadge);
  }

  const defSpan = document.createElement("span");
  defSpan.className = "tax-def-short";
  defSpan.textContent = lbl.definition || "";
  labelEl.append(head, defSpan);
  top.append(cb, labelEl);
  card.appendChild(top);

  if (exItems.length > 0) {
    card.appendChild(buildExemplarStrip(lbl, exItems, callbacks.onExpandExemplar));
  }

  if (lbl.compass_components?.length) {
    const foot = document.createElement("div");
    foot.className = "tax-card-foot";
    const compass = document.createElement("span");
    compass.className = "tax-compass";
    compass.textContent = lbl.compass_components.join(", ");
    foot.appendChild(compass);
    card.appendChild(foot);
  }

  if (isChecked && lbl.subtypes && lbl.subtypes.length > 0 && !isLocked) {
    card.appendChild(
      buildSubtypesBox(lbl, idPrefix, reqSub, state.selected.get(lbl.code), callbacks.onSubtypeToggle)
    );
  }
  return card;
}

export function renderTaxonomyPanels(state, els, searchQuery, callbacks) {
  const q = searchQuery.trim().toLowerCase();
  const gate = getSelectedRadio("stage0_usability");
  const allowedSubset = state.restrictedGates.get(gate) || null;
  const allHost = document.getElementById("panelInner-all");
  allHost.textContent = "";

  let codedAxesCount = 0;
  let totalMatches = 0;
  let totalClasses = 0;

  state.taxonomy.axes.forEach((axis, idx) => {
    totalClasses += axis.labels.length;
    const panelInner = document.getElementById(`panelInner-${idx}`);
    panelInner.textContent = "";

    const matching = axis.labels.filter((lbl) => {
      if (!q) return true;
      const hay = [
        lbl.code, lbl.label, lbl.definition || "",
        ...(lbl.subtypes || []), ...(lbl.compass_components || []),
      ].join(" ").toLowerCase();
      return hay.includes(q);
    });

    const checkedCount = axis.labels.filter((l) => state.selected.has(l.code)).length;
    if (checkedCount > 0) codedAxesCount += 1;
    const tabEl = document.getElementById(`tab-${idx}`);
    const countEl = document.getElementById(`tabCount-${idx}`);
    if (countEl) countEl.textContent = `${checkedCount}/${axis.labels.length}`;
    if (tabEl) tabEl.classList.toggle("has-hits", checkedCount > 0);

    const banner = document.createElement("div");
    banner.className = "axis-banner";
    banner.dataset.ax = String(idx);
    const bLeft = document.createElement("span");
    bLeft.textContent = axis.label;
    const bRight = document.createElement("span");
    bRight.className = "meta-text";
    bRight.textContent = `${checkedCount} selected of ${axis.labels.length}`;
    banner.append(bLeft, bRight);
    panelInner.appendChild(banner);

    if (matching.length === 0) {
      const p = document.createElement("p");
      p.className = "empty-note";
      p.textContent = `No matches in Axis ${idx + 1} for "${searchQuery}".`;
      panelInner.appendChild(p);
    } else {
      const grid = document.createElement("div");
      grid.className = "cards-grid";
      for (const lbl of matching) grid.appendChild(buildClassCard(lbl, allowedSubset, `ax${idx}`, state, callbacks));
      panelInner.appendChild(grid);

      totalMatches += matching.length;
      allHost.appendChild(banner.cloneNode(true));
      const allGrid = document.createElement("div");
      allGrid.className = "cards-grid";
      for (const lbl of matching) allGrid.appendChild(buildClassCard(lbl, allowedSubset, "all", state, callbacks));
      allHost.appendChild(allGrid);
    }
  });

  if (totalMatches === 0) {
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = `No taxonomy classes match "${searchQuery}".`;
    allHost.appendChild(p);
  }

  const allTabCount = document.getElementById("tabCount-all");
  const allTabBtn = document.getElementById("tab-all");
  if (allTabCount) allTabCount.textContent = `${state.selected.size}/${totalClasses}`;
  if (allTabBtn) allTabBtn.classList.toggle("has-hits", state.selected.size > 0);
  els.axesSummaryText.textContent =
    `${codedAxesCount} of ${state.taxonomy.axes.length} axes coded, ${state.selected.size} classes selected`;
}

export function renderSelectedSummary(state, els, onDominantChange, onCertaintyChange) {
  els.selectedCountBadge.textContent = `${state.selected.size} selected`;
  els.selectedList.textContent = "";

  if (state.selected.size === 0) {
    state.dominantCode = "";
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = "Check visible features across the axes on the right.";
    els.selectedList.appendChild(p);
    els.dominantNone.checked = true;
    return;
  }

  for (const [code, entry] of state.selected.entries()) {
    const meta = state.labelIndex.get(code);
    const chip = document.createElement("div");
    chip.className = "sel-chip";

    const radio = document.createElement("input");
    radio.type = "radio";
    radio.name = "dominant_code";
    radio.id = `dom_${code}`;
    radio.value = code;
    radio.setAttribute("form", "annotationForm");
    radio.checked = state.dominantCode === code;
    radio.addEventListener("change", () => {
      if (radio.checked) onDominantChange(code);
    });

    const lbl = document.createElement("label");
    lbl.htmlFor = radio.id;
    lbl.title = meta ? `${code}: ${meta.label}` : code;
    const strong = document.createElement("strong");
    strong.textContent = code;
    lbl.append(strong, ` ${meta ? meta.label.split(" ").slice(0, 3).join(" ") : ""}`);

    const certSel = document.createElement("select");
    certSel.setAttribute("aria-label", `Certainty for ${code}`);
    certSel.append(
      new Option("Clear", "clear", false, entry.certainty === "clear"),
      new Option("Prob", "probable", false, entry.certainty === "probable")
    );
    certSel.addEventListener("change", () => onCertaintyChange(entry, certSel.value));

    chip.append(radio, lbl, certSel);
    if (state.requiredSubtypeParents.has(code) && entry.subtypes.size === 0) {
      const warn = document.createElement("span");
      warn.className = "sel-chip-warn";
      warn.textContent = "Subtype needed";
      chip.appendChild(warn);
    }
    els.selectedList.appendChild(chip);
  }
  els.dominantNone.checked = state.dominantCode === "";
}
