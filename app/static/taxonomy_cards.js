// Zero-CLS Layer-1 taxonomy cards: build DOM once, update in place, positive-only view & search,
// foreground hover expansion for exclusions/anchors, full-width exemplars, and reserved subtype bar

import { getSubtypeLabel } from "./subtype_drawer.js";
import { buildPositiveSearchHaystack, matchesSearchTokens, tokenizeSearchQuery } from "./taxonomy_search.js";
import { getAxisDisplayTitle, getSelectedRadio } from "./taxonomy_ui.js";
import { resolveAssetUrl } from "./theme.js";

function createConfidenceSlot(lbl, idPrefix, onCertaintyChange) {
  const sel = document.createElement("select");
  sel.id = `${idPrefix}_cert_${lbl.code}`;
  sel.className = "confidence-select is-hidden-slot";
  sel.setAttribute("aria-label", `Confidence for ${lbl.code}`);
  sel.disabled = true;
  sel.append(new Option("Certain", "clear", true, true), new Option("Likely", "probable", false, false));
  sel.addEventListener("click", (e) => e.stopPropagation());
  sel.addEventListener("change", (e) => {
    e.stopPropagation();
    onCertaintyChange(lbl.code, sel.value);
  });
  return sel;
}

function buildPositiveBody(lbl, crossRefs) {
  const wrap = document.createElement("div");
  wrap.className = "tax-card-body";

  const summary = document.createElement("p");
  summary.className = "tax-summary";
  crossRefs.renderRichText(summary, lbl.summary || lbl.definition || "", lbl.code);
  wrap.appendChild(summary);

  if (lbl.include_bullets?.length) {
    const inc = document.createElement("ul");
    inc.className = "card-bullets is-include";
    for (const item of lbl.include_bullets) {
      const li = document.createElement("li");
      crossRefs.renderRichText(li, item, lbl.code);
      inc.appendChild(li);
    }
    wrap.appendChild(inc);
  }
  return wrap;
}

function buildExemplarStrip(lbl, exItems, onZoomImage) {
  const strip = document.createElement("div");
  strip.className = "card-exemplars";
  for (const ex of exItems.slice(0, 3)) {
    const url = resolveAssetUrl(`/exemplars/${encodeURIComponent(ex.filename)}`);
    const caption = `${lbl.code} ${lbl.label}${ex.caption && ex.caption !== lbl.label ? ` — ${ex.caption}` : ""}`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exemplar-thumb-btn";
    btn.title = `${caption} (click to zoom)`;
    btn.setAttribute("aria-label", `Zoom example image for ${caption}`);
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      onZoomImage(url, caption, ex);
    });
    const img = document.createElement("img");
    img.src = url;
    img.alt = caption;
    img.loading = "lazy";
    img.decoding = "async";
    img.fetchPriority = "low";
    btn.appendChild(img);
    strip.appendChild(btn);
  }
  return strip;
}

function buildReservedSubtypesBar(lbl, idPrefix, onToggleExpand) {
  const bar = document.createElement("div");
  bar.className = "selected-subtypes-bar is-idle";

  const chipsWrap = document.createElement("div");
  chipsWrap.className = "selected-subtypes-chips";

  const toggleBtn = document.createElement("button");
  toggleBtn.type = "button";
  toggleBtn.id = `${idPrefix}_subtoggle_${lbl.code}`;
  toggleBtn.className = "btn-link-sm is-hidden-slot";
  toggleBtn.textContent = "Edit subtypes";
  toggleBtn.disabled = true;
  toggleBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    onToggleExpand(lbl.code);
  });

  bar.append(chipsWrap, toggleBtn);
  return { bar, chipsWrap, toggleBtn };
}

function buildExtraHoverDrawer(lbl, crossRefs) {
  const outer = document.createElement("div");
  outer.className = "tax-card-extra";
  outer.setAttribute("role", "region");
  outer.setAttribute("aria-label", `Exclusions and boundary rules for ${lbl.label}`);

  const inner = document.createElement("div");
  inner.className = "tax-card-extra-inner";
  const pad = document.createElement("div");
  pad.className = "tax-card-extra-pad";

  if (lbl.exclude_bullets?.length) {
    const heading = document.createElement("div");
    heading.className = "tax-extra-heading";
    heading.textContent = "Do not use / exclude:";
    const ul = document.createElement("ul");
    ul.className = "card-bullets is-exclude";
    for (const item of lbl.exclude_bullets) {
      const li = document.createElement("li");
      crossRefs.renderRichText(li, item, lbl.code);
      ul.appendChild(li);
    }
    pad.append(heading, ul);
  }

  if (lbl.regional_anchors?.length) {
    const heading = document.createElement("div");
    heading.className = "tax-extra-heading";
    heading.textContent = "Regional craft examples across Europe:";
    const ul = document.createElement("ul");
    ul.className = "card-bullets is-neutral";
    for (const anchor of lbl.regional_anchors) {
      const li = document.createElement("li");
      li.textContent = anchor;
      ul.appendChild(li);
    }
    pad.append(heading, ul);
  }

  inner.appendChild(pad);
  outer.appendChild(inner);
  return outer;
}

function buildClassCardNode(lbl, idPrefix, state, callbacks, crossRefs) {
  const reqSub = state.requiredSubtypeParents.has(lbl.code);
  const hasSubtypes = Boolean(lbl.subtypes?.length);
  const hasExtra = Boolean(lbl.exclude_bullets?.length || lbl.regional_anchors?.length);
  const exItems = state.exemplars?.[lbl.code] || [];

  const card = document.createElement("article");
  card.className = hasExtra ? "tax-card has-extra" : "tax-card";
  card.dataset.cardCode = lbl.code;

  const top = document.createElement("div");
  top.className = "tax-card-top";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  if (lbl.exclusive_group) cb.className = "radio-style-toggle";
  cb.id = `${idPrefix}_${lbl.code}`;
  cb.name = "layer1_code";
  cb.value = lbl.code;
  cb.addEventListener("change", () => callbacks.onFeatureToggle(lbl.code, cb.checked, cb.id));

  const labelEl = document.createElement("label");
  labelEl.className = "tax-card-label";
  labelEl.htmlFor = cb.id;
  const head = document.createElement("span");
  head.className = "tax-card-head";
  const codePill = document.createElement("span");
  codePill.className = "tax-code";
  codePill.textContent = lbl.code;
  head.append(codePill, document.createTextNode(` ${lbl.label}`));
  if (reqSub) {
    const reqBadge = document.createElement("span");
    reqBadge.className = "req-pill";
    reqBadge.textContent = "Subtype required";
    head.append(document.createTextNode(" "), reqBadge);
  }
  labelEl.appendChild(head);

  const actionsWrap = document.createElement("div");
  actionsWrap.className = "tax-card-actions";
  const certSelect = createConfidenceSlot(lbl, idPrefix, callbacks.onCertaintyChange);
  actionsWrap.appendChild(certSelect);

  top.append(cb, labelEl, actionsWrap);

  if (exItems.length > 0) {
    card.appendChild(buildExemplarStrip(lbl, exItems, callbacks.onZoomImage));
  }

  const content = document.createElement("div");
  content.className = "tax-card-content";
  content.append(top, buildPositiveBody(lbl, crossRefs));

  let subtypeBar = null;
  if (hasSubtypes) {
    subtypeBar = buildReservedSubtypesBar(lbl, idPrefix, callbacks.onToggleExpand);
    content.appendChild(subtypeBar.bar);
  }
  card.appendChild(content);

  if (hasExtra) {
    card.appendChild(buildExtraHoverDrawer(lbl, crossRefs));
    card.addEventListener("pointerleave", () => card.classList.remove("is-hover-suppressed"));
    card.addEventListener("focusout", (e) => {
      if (!card.contains(e.relatedTarget)) card.classList.remove("is-hover-suppressed");
    });
  }

  return {
    code: lbl.code,
    lbl,
    reqSub,
    hasSubtypes,
    searchHay: buildPositiveSearchHaystack(lbl),
    card,
    cb,
    certSelect,
    subtypeBar,
  };
}

export function buildTaxonomyPanels(state, els, callbacks, crossRefs) {
  const allHost = document.getElementById("panelInner-all");
  if (!allHost) return;
  allHost.textContent = "";

  const cardsByCode = new Map();
  const axisGroups = [];

  state.taxonomy.axes.forEach((axis, idx) => {
    const visibleLabels = axis.labels.filter((l) => l.ui_placement !== "footer_safety_valve");
    const panelInner = document.getElementById(`panelInner-${idx}`);
    if (!panelInner) return;
    panelInner.textContent = "";

    const grid = document.createElement("div");
    grid.className = "cards-grid";
    const emptyNote = document.createElement("p");
    emptyNote.className = "empty-note";
    emptyNote.hidden = true;

    const allSec = document.createElement("section");
    allSec.className = "all-axis-group";
    const allDiv = document.createElement("div");
    allDiv.className = "all-axis-divider";
    allDiv.dataset.ax = String(idx);
    allDiv.textContent = getAxisDisplayTitle(axis);
    const allGrid = document.createElement("div");
    allGrid.className = "cards-grid";
    allSec.append(allDiv, allGrid);

    const axisRefs = [];
    const allRefs = [];
    for (const lbl of visibleLabels) {
      const refSingle = buildClassCardNode(lbl, `ax${idx}`, state, callbacks, crossRefs);
      const refAll = buildClassCardNode(lbl, "all", state, callbacks, crossRefs);
      grid.appendChild(refSingle.card);
      allGrid.appendChild(refAll.card);
      axisRefs.push(refSingle);
      allRefs.push(refAll);
      cardsByCode.set(lbl.code, [refSingle, refAll]);
    }

    panelInner.append(grid, emptyNote);
    allHost.appendChild(allSec);
    axisGroups.push({ idx, axis, visibleLabels, axisRefs, allRefs, emptyNote, allSec });
  });

  const allEmptyNote = document.createElement("p");
  allEmptyNote.className = "empty-note";
  allEmptyNote.hidden = true;
  allHost.appendChild(allEmptyNote);

  state.taxonomyDom = { cardsByCode, axisGroups, allEmptyNote };
}

function isSubtypeSpotlightActive(state, qTokens, allowedSubset) {
  const code = state.expandedCardCode;
  if (!code || state.activeTab === "stage0" || state.activeTab === "summary") return false;
  const lbl = state.labelIndex.get(code);
  if (!lbl?.subtypes?.length || !state.selected.has(code)) return false;
  if (state.activeTab !== "all" && state.activeTab !== String(lbl._axisIdx)) return false;
  if (allowedSubset !== null && !allowedSubset.has(code)) return false;
  const refs = state.taxonomyDom?.cardsByCode?.get(code);
  if (!refs?.length) return false;
  return matchesSearchTokens(refs[0].searchHay, qTokens);
}

function syncCardNode(ref, state, allowedSubset, readOnly, visible, spotlightActive) {
  const { code, lbl, reqSub, card, cb, certSelect, subtypeBar } = ref;
  const entry = state.selected.get(code) || null;
  const isChecked = Boolean(entry);
  const isLocked = allowedSubset !== null && !allowedSubset.has(code);
  const isActiveDrawer = isChecked && !isLocked && state.expandedCardCode === code;

  card.hidden = !visible;
  card.inert = Boolean(spotlightActive && !isActiveDrawer);
  card.classList.toggle("is-checked", isChecked);
  card.classList.toggle("is-locked", isLocked);
  card.classList.toggle("is-drawer-active", isActiveDrawer);

  cb.checked = isChecked;
  cb.disabled = isLocked || readOnly;

  const showCert = isChecked && !isLocked;
  certSelect.classList.toggle("is-hidden-slot", !showCert);
  certSelect.disabled = !showCert || readOnly;
  certSelect.tabIndex = showCert ? 0 : -1;
  certSelect.value = entry?.certainty === "probable" ? "probable" : "clear";

  if (!subtypeBar) return;
  const { bar, chipsWrap, toggleBtn } = subtypeBar;
  bar.classList.toggle("is-idle", !showCert);
  chipsWrap.textContent = "";

  if (!showCert) {
    const idleTxt = document.createElement("span");
    idleTxt.className = "meta-text";
    idleTxt.textContent = reqSub ? "Subtype required when selected" : "Optional subtypes on select";
    chipsWrap.appendChild(idleTxt);
    toggleBtn.classList.add("is-hidden-slot");
    toggleBtn.disabled = true;
    toggleBtn.tabIndex = -1;
    return;
  }

  if (entry.subtypes.size > 0) {
    for (const s of entry.subtypes) {
      const pill = document.createElement("span");
      pill.className = "subtype-summary-pill";
      pill.textContent = getSubtypeLabel(lbl, s);
      chipsWrap.appendChild(pill);
    }
  } else if (reqSub) {
    const warn = document.createElement("span");
    warn.className = "req-pill";
    warn.textContent = "Subtype required";
    chipsWrap.appendChild(warn);
  } else {
    const hint = document.createElement("span");
    hint.className = "meta-text";
    hint.textContent = "No subtype selected (optional)";
    chipsWrap.appendChild(hint);
  }

  toggleBtn.classList.remove("is-hidden-slot");
  toggleBtn.disabled = false;
  toggleBtn.tabIndex = 0;
  toggleBtn.textContent = isActiveDrawer ? "Hide subtypes" : readOnly ? "View subtypes" : "Edit subtypes";
}

function syncHeaderTabBadges(state, els, codedAxesCount, totalClasses) {
  const allTabCount = document.getElementById("tabCount-all");
  const allTabBtn = document.getElementById("tab-all");
  if (allTabCount) {
    allTabCount.textContent = String(state.selected.size);
    allTabCount.hidden = state.selected.size === 0;
  }
  if (allTabBtn) {
    allTabBtn.classList.toggle("has-hits", state.selected.size > 0);
    allTabBtn.title = `Show all ${totalClasses} classes (${state.selected.size} selected)`;
  }

  const gate = getSelectedRadio("stage0_usability");
  const vp = getSelectedRadio("stage0_viewpoint");
  const stage0Done =
    Boolean(gate) &&
    (state.nonOutdoorGates.has(gate) || state.viewpointOptionalGates.has(gate) || Boolean(vp));
  const stage0Tab = document.getElementById("tab-stage0");
  const stage0Count = document.getElementById("tabCount-stage0");
  if (stage0Tab) {
    stage0Tab.classList.toggle("has-hits", stage0Done);
    stage0Tab.classList.toggle("is-visited", Boolean(gate));
  }
  if (stage0Count) stage0Count.hidden = true;
  const clsWord = state.selected.size === 1 ? "class" : "classes";
  els.axesSummaryText.textContent = `${codedAxesCount} of ${state.taxonomy.axes.length} axes coded, ${state.selected.size} ${clsWord} selected`;
}

export function syncTaxonomyPanels(state, els, searchQuery) {
  const dom = state.taxonomyDom;
  if (!dom) return;
  const qTokens = tokenizeSearchQuery(searchQuery);
  const allowedSubset = state.restrictedGates.get(getSelectedRadio("stage0_usability")) || null;
  const readOnly = Boolean(state.tutorialMode);
  const spotlightActive = isSubtypeSpotlightActive(state, qTokens, allowedSubset);
  if (els.layer1ScrollArea) {
    els.layer1ScrollArea.classList.toggle("is-subtype-focus", spotlightActive);
  }

  let codedAxesCount = 0;
  let totalMatches = 0;
  let totalClasses = 0;

  for (const grp of dom.axisGroups) {
    totalClasses += grp.visibleLabels.length;
    let axisMatches = 0;
    let checkedCount = 0;

    grp.axisRefs.forEach((ref, i) => {
      const visible = matchesSearchTokens(ref.searchHay, qTokens);
      if (visible) axisMatches += 1;
      if (state.selected.has(ref.code)) checkedCount += 1;
      syncCardNode(ref, state, allowedSubset, readOnly, visible, spotlightActive);
      syncCardNode(grp.allRefs[i], state, allowedSubset, readOnly, visible, spotlightActive);
    });

    if (checkedCount > 0) codedAxesCount += 1;
    totalMatches += axisMatches;

    const countEl = document.getElementById(`tabCount-${grp.idx}`);
    const tabEl = document.getElementById(`tab-${grp.idx}`);
    if (countEl) {
      countEl.textContent = String(checkedCount);
      countEl.hidden = checkedCount === 0;
    }
    if (tabEl) {
      tabEl.classList.toggle("has-hits", checkedCount > 0);
      tabEl.classList.toggle("is-visited", Boolean(state.visitedTabs?.has(String(grp.idx))));
      tabEl.title = `${getAxisDisplayTitle(grp.axis)} (${checkedCount}/${grp.visibleLabels.length} selected, Alt+${grp.idx + 1})`;
    }

    grp.emptyNote.hidden = axisMatches > 0;
    if (axisMatches === 0) {
      grp.emptyNote.textContent = `No visible features match "${searchQuery.trim()}" in ${getAxisDisplayTitle(grp.axis)}.`;
    }
    grp.allSec.hidden = axisMatches === 0;
  }

  dom.allEmptyNote.hidden = totalMatches > 0;
  if (totalMatches === 0) dom.allEmptyNote.textContent = `No taxonomy classes match "${searchQuery.trim()}".`;
  if (els.searchMatchBadge) {
    els.searchMatchBadge.hidden = qTokens.length === 0;
    if (qTokens.length > 0) els.searchMatchBadge.textContent = `${totalMatches} match${totalMatches === 1 ? "" : "es"}`;
  }
  syncHeaderTabBadges(state, els, codedAxesCount, totalClasses);
}
