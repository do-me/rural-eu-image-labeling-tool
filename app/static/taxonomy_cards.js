// Layer-1 taxonomy cards, inline exemplar thumbnails, and subtype checkboxes

import { getSelectedRadio } from "/static/taxonomy_ui.js";

function formatSubtypeLabel(slug) {
  return slug.replaceAll("_", " ");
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
    subCb.dataset.code = lbl.code;
    subCb.dataset.subtype = subSlug;
    subCb.value = subSlug;
    subCb.checked = curEntry.subtypes.has(subSlug);
    subCb.addEventListener("change", () => onSubtypeToggle(lbl.code, curEntry, subSlug, subCb.checked));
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
  if (isChecked && !isLocked && callbacks.onCertaintyToggle) {
    const entry = state.selected.get(lbl.code);
    const isProb = entry?.certainty === "probable";
    const certBtn = document.createElement("button");
    certBtn.type = "button";
    certBtn.className = `cert-pill-btn${isProb ? " is-probable" : ""}`;
    certBtn.textContent = isProb ? "Prob" : "Clear";
    certBtn.title = "Click to toggle Clear vs. Probable certainty";
    certBtn.addEventListener("click", () => callbacks.onCertaintyToggle(lbl.code));
    top.appendChild(certBtn);
  }
  card.appendChild(top);

  if (exItems.length > 0) {
    card.appendChild(buildExemplarStrip(lbl, exItems, callbacks.onExpandExemplar));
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
    const visibleLabels = axis.labels.filter((l) => l.ui_placement !== "footer_safety_valve");
    totalClasses += visibleLabels.length;
    const panelInner = document.getElementById(`panelInner-${idx}`);
    panelInner.textContent = "";

    const matching = visibleLabels.filter((lbl) => {
      if (!q) return true;
      const hay = [
        lbl.code,
        lbl.label,
        lbl.definition || "",
        ...(lbl.subtypes || []),
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });

    const checkedCount = visibleLabels.filter((l) => state.selected.has(l.code)).length;
    if (checkedCount > 0) codedAxesCount += 1;
    const tabEl = document.getElementById(`tab-${idx}`);
    const countEl = document.getElementById(`tabCount-${idx}`);
    if (countEl) countEl.textContent = `${checkedCount}/${visibleLabels.length}`;
    if (tabEl) {
      tabEl.classList.toggle("has-hits", checkedCount > 0);
      tabEl.classList.toggle("is-visited", Boolean(state.visitedTabs?.has(String(idx))));
    }

    const banner = document.createElement("div");
    banner.className = "axis-banner";
    banner.dataset.ax = String(idx);
    const bLeft = document.createElement("span");
    bLeft.textContent = axis.label;
    const bRight = document.createElement("span");
    bRight.className = "meta-text";
    bRight.textContent = `${checkedCount} selected of ${visibleLabels.length}`;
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
  els.axesSummaryText.textContent = `${codedAxesCount} of ${state.taxonomy.axes.length} axes coded, ${state.selected.size} classes selected`;
}
