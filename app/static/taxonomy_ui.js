// Right-hand workflow tabs (expanded axis titles, zero duplicate banners), Stage-0 cards with examples, and Rules

import { resolveAssetUrl, STAGE0_LABELS } from "./theme.js";

const SHORT_VP_LABELS = {
  VP_GROUND: "Ground eye-level",
  VP_ROAD_CORRIDOR: "Road / dashcam",
  VP_ELEVATED: "Elevated / ridge",
  VP_AERIAL: "Aerial / drone",
  VP_WATERBORNE: "Waterborne",
  VP_UNCLEAR: "Viewpoint unclear",
};

const GRANULAR_AXIS_TITLES = {
  land_cover_or_surface: "Land cover",
  built_feature: "Built features",
  visible_activity: "Activity",
  visible_condition_or_management: "Condition & care",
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

export function getAxisDisplayTitle(axis) {
  if (GRANULAR_AXIS_TITLES[axis.id]) return GRANULAR_AXIS_TITLES[axis.id];
  return String(axis.label || "").replace(/^Axis\s*\d+\s*:\s*/i, "").trim() || axis.id;
}

function buildTabButton(opts) {
  const { id, tabKey, labelText, countText, numText = null, extraClass = "", title = "" } = opts;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.role = "tab";
  btn.className = `axis-tab${extraClass ? ` ${extraClass}` : ""}`;
  btn.id = id;
  btn.dataset.axisIdx = String(tabKey);
  if (title) btn.title = title;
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
  name.textContent = labelText;
  const count = document.createElement("span");
  count.className = "tab-count";
  count.id = `tabCount-${tabKey}`;
  count.textContent = countText;
  if (tabKey !== "summary") count.hidden = true;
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

  const specs = [
    {
      id: "tab-stage0",
      tabKey: "stage0",
      labelText: "Scene & View",
      countText: "0/2",
      numText: "0",
      extraClass: "axis-tab-stage0",
      title: "Scene usability & camera viewpoint (Alt+0)",
    },
    ...axes.map((axis, idx) => {
      const displayTitle = getAxisDisplayTitle(axis);
      return {
        id: `tab-${idx}`,
        tabKey: String(idx),
        labelText: displayTitle,
        countText: `0/${countVis(axis)}`,
        numText: String(idx + 1),
        title: `${displayTitle} (Alt+${idx + 1})`,
      };
    }),
    {
      id: "tab-all",
      tabKey: "all",
      labelText: "All",
      countText: `0/${totalClasses}`,
      extraClass: "axis-tab-all",
      title: "Show all feature classes together",
    },
    {
      id: "tab-summary",
      tabKey: "summary",
      labelText: "Summary",
      countText: "0",
      numText: "\u2713",
      extraClass: "axis-tab-summary",
      title: "Selected features, dominant focus, and flags (Alt+S)",
    },
  ];

  for (const spec of specs) {
    els.axisTablist.appendChild(buildTabButton(spec));
    els.tabPanelsHost.appendChild(buildTabPanel(spec.tabKey, spec.tabKey === "stage0"));
  }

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

function buildStage0OptionCard(opt, opts) {
  const { name, shortLabel, readOnly, required, stage0Ex, onChange, onZoomImage } = opts;
  const row = document.createElement("article");
  row.className = "stage0-card";

  const exList = Array.isArray(stage0Ex) ? stage0Ex : stage0Ex ? [stage0Ex] : [];
  if (exList.length > 0) {
    const strip = document.createElement("div");
    strip.className = "card-exemplars";
    for (const ex of exList.slice(0, 3)) {
      const url = resolveAssetUrl(`/exemplars/${encodeURIComponent(ex.filename)}`);
      const cap = ex.caption || shortLabel;
      const thumbBtn = document.createElement("button");
      thumbBtn.type = "button";
      thumbBtn.className = "exemplar-thumb-btn";
      thumbBtn.title = `${cap} (click to zoom)`;
      thumbBtn.setAttribute("aria-label", `Zoom example image for ${cap}`);
      thumbBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        onZoomImage?.(url, cap, ex);
      });
      const img = document.createElement("img");
      img.src = url;
      img.alt = cap;
      img.loading = "lazy";
      img.decoding = "async";
      thumbBtn.appendChild(img);
      strip.appendChild(thumbBtn);
    }
    row.appendChild(strip);
  }

  const body = document.createElement("div");
  body.className = "stage0-card-body";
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

  body.append(input, label);
  row.appendChild(body);
  return row;
}

export function renderStage0Tab(state, els, hooks) {
  const { onGateChange, onViewpointChange, onZoomImage } = hooks;
  const host = document.getElementById("panelInner-stage0");
  if (!host) return;
  host.textContent = "";
  const readOnly = Boolean(state.tutorialMode);
  const stage0Map = state.exemplars?._stage0 || {};

  const usabilityFs = document.createElement("fieldset");
  usabilityFs.id = "usabilityFieldset";
  usabilityFs.className = "stage0-section";
  const uLeg = document.createElement("legend");
  const uStar = document.createElement("span");
  uStar.className = "req-star";
  uStar.setAttribute("aria-hidden", "true");
  uStar.textContent = "*";
  uLeg.append(document.createTextNode("Stage 0A: Frame usability "), uStar);
  const uGrid = document.createElement("div");
  uGrid.id = "usabilityOptions";
  uGrid.className = "stage0-cards-grid";
  for (const opt of state.taxonomy.stage_0_photo_gate.scene_usability.options) {
    const lbl = STAGE0_LABELS[opt.code] || opt.label || opt.code;
    uGrid.appendChild(
      buildStage0OptionCard(opt, {
        name: "stage0_usability",
        shortLabel: lbl,
        readOnly,
        required: true,
        stage0Ex: stage0Map[opt.code] || null,
        onChange: onGateChange,
        onZoomImage,
      })
    );
  }
  usabilityFs.append(uLeg, uGrid);

  const vpFs = document.createElement("fieldset");
  vpFs.id = "viewpointFieldset";
  vpFs.className = "stage0-section";
  const vpLeg = document.createElement("legend");
  const vpStar = document.createElement("span");
  vpStar.id = "viewpointReqStar";
  vpStar.className = "req-star";
  vpStar.setAttribute("aria-hidden", "true");
  vpStar.textContent = "*";
  vpLeg.append(document.createTextNode("Stage 0B: Camera viewpoint "), vpStar);
  const vpGrid = document.createElement("div");
  vpGrid.id = "viewpointOptions";
  vpGrid.className = "stage0-cards-grid";
  for (const opt of state.taxonomy.stage_0_photo_gate.viewpoint.options) {
    const lbl = SHORT_VP_LABELS[opt.code] || opt.label || opt.code;
    vpGrid.appendChild(
      buildStage0OptionCard(opt, {
        name: "stage0_viewpoint",
        shortLabel: lbl,
        readOnly,
        required: false,
        stage0Ex: stage0Map[opt.code] || null,
        onChange: onViewpointChange,
        onZoomImage,
      })
    );
  }
  vpFs.append(vpLeg, vpGrid);

  const columns = document.createElement("div");
  columns.className = "stage0-two-col";
  columns.append(usabilityFs, vpFs);
  host.appendChild(columns);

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
