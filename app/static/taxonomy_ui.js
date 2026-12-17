// Taxonomy tabs, Stage-0 options, exemplar/rules modals, and selected feature chips

import { STAGE0_LABELS } from "/static/theme.js";

const SHORT_VP_LABELS = {
  VP_GROUND: "Ground eye-level",
  VP_ROAD_CORRIDOR: "Road / dashcam",
  VP_ELEVATED: "Elevated / ridge",
  VP_AERIAL: "Aerial / drone",
  VP_WATERBORNE: "Waterborne",
  VP_UNCLEAR: "Unclear",
};

const GRANULAR_AXIS_SHORT = {
  land_cover_or_surface: "Land",
  built_feature: "Built",
  visible_activity: "Activity",
  visible_condition_or_management: "Condition",
  organism: "Organisms",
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
  const countVis = (ax) => (ax.labels || []).filter((l) => l.ui_placement !== "footer_safety_valve").length;
  const totalClasses = axes.reduce((acc, ax) => acc + countVis(ax), 0);
  els.layer1Heading.textContent = `Layer 1: Visible features (${axes.length} axes, ${totalClasses} classes)`;
  els.axisTablist.textContent = "";
  els.tabPanelsHost.textContent = "";

  axes.forEach((axis, idx) => {
    const shortName = GRANULAR_AXIS_SHORT[axis.id] || axis.label.split(":")[0].slice(0, 16);
    els.axisTablist.appendChild(
      buildTabButton(`tab-${idx}`, String(idx), shortName, `0/${countVis(axis)}`, String(idx + 1))
    );
    els.tabPanelsHost.appendChild(buildTabPanel(String(idx), idx === 0));
  });

  els.axisTablist.appendChild(buildTabButton("tab-all", "all", `All ${axes.length}`, `0/${totalClasses}`, null, true));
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
    label.textContent = STAGE0_LABELS[opt.code] || opt.label || opt.code;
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
    li.textContent = rule;
    els.rulesList.appendChild(li);
  }
}

export function renderSelectedSummary(state, els, onDominantChange, onCertaintyChange) {
  els.selectedCountBadge.textContent = `${state.selected.size} selected`;
  els.selectedList.textContent = "";

  if (state.selected.size === 0) {
    state.dominantCode = "";
    state.dominantExplicit = false;
    state.dominantAutoAssigned = false;
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = "Check visible features across the axes on the right.";
    els.selectedList.appendChild(p);
    els.dominantNone.checked = false;
    return;
  }

  if (state.selected.size === 1) {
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
  els.dominantNone.checked = state.dominantCode === "" && Boolean(state.dominantExplicit);
  if (state.selected.size >= 2 && !state.dominantCode && !state.dominantExplicit) {
    const warn = document.createElement("p");
    warn.className = "dominant-prompt-warn";
    warn.textContent = "Pick one dominant feature above or click 'No single dominant'.";
    els.selectedList.appendChild(warn);
  }
}
