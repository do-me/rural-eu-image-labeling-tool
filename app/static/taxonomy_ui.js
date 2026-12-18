// Right-hand workflow tabs (Scene & View, Axes 1-5, All, Summary & Confirm), Stage-0 cards, and Rules

import { STAGE0_LABELS } from "/static/theme.js";

const SHORT_VP_LABELS = {
  VP_GROUND: "Ground eye-level",
  VP_ROAD_CORRIDOR: "Road / dashcam",
  VP_ELEVATED: "Elevated / ridge",
  VP_AERIAL: "Aerial / drone",
  VP_WATERBORNE: "Waterborne",
  VP_UNCLEAR: "Viewpoint unclear",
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

export function getTabOrder(state) {
  const axesCount = state.taxonomy?.axes?.length || 0;
  const order = ["stage0"];
  for (let i = 0; i < axesCount; i += 1) order.push(String(i));
  order.push("summary");
  return order;
}

function buildTabButton(id, tabKey, shortName, countText, numText = null, extraClass = "") {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.role = "tab";
  btn.className = `axis-tab${extraClass ? ` ${extraClass}` : ""}`;
  btn.id = id;
  btn.dataset.axisIdx = String(tabKey);
  btn.setAttribute("aria-selected", tabKey === "stage0" ? "true" : "false");
  btn.setAttribute("aria-controls", `panel-${tabKey}`);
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
  count.id = `tabCount-${tabKey}`;
  count.textContent = countText;
  btn.append(name, count);
  return btn;
}

function buildTabPanel(tabKey, active) {
  const panel = document.createElement("div");
  panel.setAttribute("role", "tabpanel");
  panel.id = `panel-${tabKey}`;
  panel.setAttribute("aria-labelledby", `tab-${tabKey}`);
  if (!active) panel.hidden = "until-found";
  const inner = document.createElement("div");
  inner.className = "panel-inner";
  inner.id = `panelInner-${tabKey}`;
  panel.appendChild(inner);
  return panel;
}

export function buildDynamicTabs(state, els, selectTab) {
  const axes = state.taxonomy.axes || [];
  const countVis = (ax) => (ax.labels || []).filter((l) => l.ui_placement !== "footer_safety_valve").length;
  const totalClasses = axes.reduce((acc, ax) => acc + countVis(ax), 0);
  els.layer1Heading.textContent = `Annotation workspace (${axes.length} axes, ${totalClasses} classes)`;
  els.axisTablist.textContent = "";
  els.tabPanelsHost.textContent = "";

  els.axisTablist.appendChild(buildTabButton("tab-stage0", "stage0", "Scene & View", "0/2", "0", "axis-tab-stage0"));
  els.tabPanelsHost.appendChild(buildTabPanel("stage0", true));

  axes.forEach((axis, idx) => {
    const shortName = GRANULAR_AXIS_SHORT[axis.id] || axis.label.split(":")[0].slice(0, 16);
    els.axisTablist.appendChild(
      buildTabButton(`tab-${idx}`, String(idx), shortName, `0/${countVis(axis)}`, String(idx + 1))
    );
    els.tabPanelsHost.appendChild(buildTabPanel(String(idx), false));
  });

  els.axisTablist.appendChild(buildTabButton("tab-all", "all", `All ${axes.length}`, `0/${totalClasses}`, null, "axis-tab-all"));
  els.tabPanelsHost.appendChild(buildTabPanel("all", false));

  els.axisTablist.appendChild(buildTabButton("tab-summary", "summary", "Summary", "0", "\u2713", "axis-tab-summary"));
  els.tabPanelsHost.appendChild(buildTabPanel("summary", false));

  const tabBtns = [...els.axisTablist.querySelectorAll(".axis-tab")];
  tabBtns.forEach((tab) => {
    tab.addEventListener("click", () => selectTab(tab.dataset.axisIdx));
    tab.addEventListener("keydown", (e) => {
      if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        e.preventDefault();
        const enabled = tabBtns.filter((btn) => !btn.disabled);
        const curPos = enabled.indexOf(tab);
        if (curPos < 0 || enabled.length === 0) return;
        const delta = e.key === "ArrowRight" ? 1 : -1;
        const target = enabled[(curPos + delta + enabled.length) % enabled.length];
        target.focus();
        selectTab(target.dataset.axisIdx);
      }
    });
    const panel = document.getElementById(`panel-${tab.dataset.axisIdx}`);
    if (panel) panel.addEventListener("beforematch", () => selectTab(tab.dataset.axisIdx));
  });
}

function buildStage0OptionCard(opt, name, shortLabel, readOnly, required, onChange) {
  const row = document.createElement("div");
  row.className = "stage0-card";

  const input = document.createElement("input");
  input.type = "radio";
  input.name = name;
  input.id = `${name}_${opt.code}`;
  input.value = opt.code;
  input.setAttribute("form", "annotationForm");
  if (required) input.required = true;
  input.disabled = readOnly;
  input.addEventListener("change", onChange);

  const label = document.createElement("label");
  label.htmlFor = input.id;
  const title = document.createElement("span");
  title.className = "stage0-card-title";
  title.textContent = shortLabel;
  const desc = document.createElement("span");
  desc.className = "stage0-card-desc";
  desc.textContent = opt.definition || opt.label || "";
  label.append(title, desc);

  row.append(input, label);
  return row;
}

export function renderStage0Tab(state, els, onGateChange, onViewpointChange) {
  const host = document.getElementById("panelInner-stage0");
  if (!host) return;
  host.textContent = "";
  const readOnly = Boolean(state.tutorialMode);

  const usabilityFs = document.createElement("fieldset");
  usabilityFs.id = "usabilityFieldset";
  usabilityFs.className = "stage0-section";
  const uLeg = document.createElement("legend");
  uLeg.innerHTML = 'Stage 0A: Frame usability <span class="req-star" aria-hidden="true">*</span>';
  const uGrid = document.createElement("div");
  uGrid.id = "usabilityOptions";
  uGrid.className = "stage0-cards-grid";
  for (const opt of state.taxonomy.stage_0_photo_gate.scene_usability.options) {
    const lbl = STAGE0_LABELS[opt.code] || opt.label || opt.code;
    uGrid.appendChild(buildStage0OptionCard(opt, "stage0_usability", lbl, readOnly, true, onGateChange));
  }
  usabilityFs.append(uLeg, uGrid);

  const vpFs = document.createElement("fieldset");
  vpFs.id = "viewpointFieldset";
  vpFs.className = "stage0-section";
  const vpLeg = document.createElement("legend");
  vpLeg.innerHTML = 'Stage 0B: Camera viewpoint <span id="viewpointReqStar" class="req-star" aria-hidden="true">*</span>';
  const vpGrid = document.createElement("div");
  vpGrid.id = "viewpointOptions";
  vpGrid.className = "stage0-cards-grid";
  for (const opt of state.taxonomy.stage_0_photo_gate.viewpoint.options) {
    const lbl = SHORT_VP_LABELS[opt.code] || opt.label || opt.code;
    vpGrid.appendChild(buildStage0OptionCard(opt, "stage0_viewpoint", lbl, readOnly, false, onViewpointChange));
  }
  vpFs.append(vpLeg, vpGrid);

  host.append(usabilityFs, vpFs);

  els.usabilityOptions = uGrid;
  els.viewpointFieldset = vpFs;
  els.viewpointReqStar = document.getElementById("viewpointReqStar");
  els.viewpointOptions = vpGrid;
}

export function renderRulesModal(state, els, crossRefs) {
  els.rulesList.textContent = "";
  for (const rule of state.taxonomy.core_disambiguation_rules || []) {
    const li = document.createElement("li");
    if (crossRefs) crossRefs.renderRichText(li, rule, null);
    else li.textContent = rule;
    els.rulesList.appendChild(li);
  }
}
