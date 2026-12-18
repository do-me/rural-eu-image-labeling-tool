// Layer-1 taxonomy cards: scannable bullet rules, hoverable cross-refs, zoomable exemplars,
// progressive subtype expansion with subtype images, and always-visible selected subtype chips

import { getSelectedRadio } from "/static/taxonomy_ui.js";

function getSubtypeLabel(lbl, slug) {
  if (lbl.subtype_labels?.[slug]) return lbl.subtype_labels[slug];
  if (slug === "type_unclear") return "Unclear / cannot tell";
  return slug.replaceAll("_", " ");
}

function createCardConfidenceSelect(code, idPrefix, entry, readOnly, onCertaintyChange) {
  const sel = document.createElement("select");
  sel.id = `${idPrefix}_cert_${code}`;
  sel.className = "confidence-select";
  sel.setAttribute("aria-label", `Confidence for ${code}`);
  sel.disabled = readOnly;
  sel.append(
    new Option("Certain", "clear", false, entry.certainty !== "probable"),
    new Option("Likely", "probable", false, entry.certainty === "probable")
  );
  sel.addEventListener("click", (e) => e.stopPropagation());
  sel.addEventListener("change", (e) => {
    e.stopPropagation();
    onCertaintyChange(code, sel.value);
  });
  return sel;
}

function buildBulletsSection(lbl, crossRefs, state) {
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

  if (lbl.exclude_bullets?.length) {
    const exc = document.createElement("ul");
    exc.className = "card-bullets is-exclude";
    for (const item of lbl.exclude_bullets) {
      const li = document.createElement("li");
      crossRefs.renderRichText(li, item, lbl.code);
      exc.appendChild(li);
    }
    wrap.appendChild(exc);
  }

  if (lbl.regional_anchors?.length) {
    const det = document.createElement("details");
    det.className = "regional-anchors";
    det.open = Boolean(state.openDetailsCodes?.has(lbl.code));
    det.addEventListener("toggle", () => {
      if (det.open) state.openDetailsCodes?.add(lbl.code);
      else state.openDetailsCodes?.delete(lbl.code);
    });
    const sum = document.createElement("summary");
    sum.textContent = "Regional craft examples across Europe (6 macro-regions)";
    det.appendChild(sum);
    const ul = document.createElement("ul");
    ul.className = "card-bullets is-neutral";
    for (const anchor of lbl.regional_anchors) {
      const li = document.createElement("li");
      li.textContent = anchor;
      ul.appendChild(li);
    }
    det.appendChild(ul);
    wrap.appendChild(det);
  }

  return wrap;
}

function buildExemplarStrip(lbl, exItems, onZoomImage) {
  const strip = document.createElement("div");
  strip.className = "card-exemplars";
  for (const ex of exItems.slice(0, 3)) {
    const url = `/exemplars/${encodeURIComponent(ex.filename)}`;
    const caption = `${lbl.code} ${lbl.label}${ex.caption && ex.caption !== lbl.label ? ` — ${ex.caption}` : ""}`;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "exemplar-thumb-btn";
    btn.title = `${caption} (click to zoom)`;
    btn.setAttribute("aria-label", `Zoom example image for ${caption}`);
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      onZoomImage(url, caption);
    });
    const img = document.createElement("img");
    img.src = url;
    img.alt = caption;
    img.loading = "lazy";
    img.decoding = "async";
    btn.appendChild(img);
    strip.appendChild(btn);
  }
  return strip;
}

function buildSelectedSubtypesBar(lbl, entry, opts) {
  const { idPrefix, reqSub, isExpanded, readOnly, onToggleExpand } = opts;
  const bar = document.createElement("div");
  bar.className = "selected-subtypes-bar";

  const chipsWrap = document.createElement("div");
  chipsWrap.className = "selected-subtypes-chips";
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

  const toggleBtn = document.createElement("button");
  toggleBtn.type = "button";
  toggleBtn.id = `${idPrefix}_subtoggle_${lbl.code}`;
  toggleBtn.className = "btn-link-sm";
  toggleBtn.textContent = isExpanded ? "Hide subtype picker" : readOnly ? "View subtypes" : "Edit subtypes";
  toggleBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    onToggleExpand(lbl.code);
  });

  bar.append(chipsWrap, toggleBtn);
  return bar;
}

function buildSubtypeTile(lbl, subSlug, idPrefix, state, callbacks) {
  const entry = state.selected.get(lbl.code);
  const isExclusive = Boolean(lbl.exclusive_subtypes);
  const readOnly = Boolean(state.tutorialMode);
  const isChecked = entry.subtypes.has(subSlug);
  const subLabel = getSubtypeLabel(lbl, subSlug);
  const subNote = lbl.subtype_notes?.[subSlug] || "";
  const subEx = (state.exemplars?._subtypes || {})[`${lbl.code}:${subSlug}`] || null;

  const tile = document.createElement("div");
  tile.className = `subtype-card${isChecked ? " is-checked" : ""}${subSlug === "type_unclear" ? " is-unclear-opt" : ""}`;

  if (subEx) {
    const url = `/exemplars/${encodeURIComponent(subEx.filename)}`;
    const cap = `${lbl.code} ${lbl.label}: ${subLabel}`;
    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "subtype-thumb-btn";
    thumbBtn.title = `${cap} (click to zoom)`;
    thumbBtn.setAttribute("aria-label", `Zoom example for ${cap}`);
    thumbBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      callbacks.onZoomImage(url, cap);
    });
    const img = document.createElement("img");
    img.src = url;
    img.alt = cap;
    img.loading = "lazy";
    img.decoding = "async";
    thumbBtn.appendChild(img);
    tile.appendChild(thumbBtn);
  }

  const row = document.createElement("div");
  row.className = "subtype-card-row";
  const inp = document.createElement("input");
  inp.type = "checkbox";
  if (isExclusive || subSlug === "type_unclear") inp.className = "radio-style-toggle";
  inp.id = `${idPrefix}_sub_${lbl.code}_${subSlug}`;
  inp.dataset.code = lbl.code;
  inp.dataset.subtype = subSlug;
  inp.value = subSlug;
  inp.checked = isChecked;
  inp.disabled = readOnly;
  inp.addEventListener("change", () => {
    callbacks.onSubtypeToggle(lbl.code, entry, subSlug, inp.checked, isExclusive);
  });

  const labelEl = document.createElement("label");
  labelEl.htmlFor = inp.id;
  const nameEl = document.createElement("span");
  nameEl.className = "subtype-card-name";
  nameEl.textContent = subLabel;
  labelEl.appendChild(nameEl);
  if (subNote) {
    const noteEl = document.createElement("span");
    noteEl.className = "subtype-card-note";
    noteEl.textContent = subNote;
    labelEl.appendChild(noteEl);
  }

  row.append(inp, labelEl);
  tile.appendChild(row);
  return tile;
}

function buildExpandedSubtypesPanel(lbl, idPrefix, state, callbacks) {
  const reqSub = state.requiredSubtypeParents.has(lbl.code);
  const panel = document.createElement("fieldset");
  panel.className = "subtypes-expanded-panel";

  const legend = document.createElement("legend");
  legend.textContent = reqSub
    ? "Subtypes (required: choose at least one)"
    : lbl.exclusive_subtypes
      ? "Subtypes (optional: choose one)"
      : "Subtypes (optional)";
  panel.appendChild(legend);

  if (lbl.subtype_guide) {
    const guide = document.createElement("p");
    guide.className = "subtype-guide-text";
    guide.textContent = lbl.subtype_guide;
    panel.appendChild(guide);
  }

  const grid = document.createElement("div");
  grid.className = "subtype-cards-grid";
  for (const subSlug of lbl.subtypes) {
    grid.appendChild(buildSubtypeTile(lbl, subSlug, idPrefix, state, callbacks));
  }
  panel.appendChild(grid);
  return panel;
}

function buildClassCard(lbl, allowedSubset, idPrefix, state, callbacks, crossRefs) {
  const isChecked = state.selected.has(lbl.code);
  const isLocked = allowedSubset !== null && !allowedSubset.has(lbl.code);
  const readOnly = Boolean(state.tutorialMode);
  const reqSub = state.requiredSubtypeParents.has(lbl.code);
  const hasSubtypes = Boolean(lbl.subtypes && lbl.subtypes.length > 0);
  const isExpanded = isChecked && hasSubtypes && !isLocked && state.expandedCardCode === lbl.code;
  const exItems = state.exemplars?.[lbl.code] || [];

  const card = document.createElement("article");
  card.className = `tax-card${isChecked ? " is-checked" : ""}${isLocked ? " is-locked" : ""}${isExpanded ? " is-expanded" : ""}`;
  card.dataset.cardCode = lbl.code;

  const top = document.createElement("div");
  top.className = "tax-card-top";
  const cb = document.createElement("input");
  cb.type = "checkbox";
  if (lbl.exclusive_group) cb.className = "radio-style-toggle";
  cb.id = `${idPrefix}_${lbl.code}`;
  cb.name = "layer1_code";
  cb.value = lbl.code;
  cb.checked = isChecked;
  cb.disabled = isLocked || readOnly;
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
    reqBadge.textContent = "Subtype required";
    head.appendChild(reqBadge);
  }
  labelEl.appendChild(head);
  top.append(cb, labelEl);

  if (isChecked && !isLocked) {
    top.appendChild(
      createCardConfidenceSelect(lbl.code, idPrefix, state.selected.get(lbl.code), readOnly, callbacks.onCertaintyChange)
    );
  }
  card.append(top, buildBulletsSection(lbl, crossRefs, state));

  if (exItems.length > 0 && !isExpanded) {
    card.appendChild(buildExemplarStrip(lbl, exItems, callbacks.onZoomImage));
  }
  if (isChecked && hasSubtypes && !isLocked) {
    card.appendChild(
      buildSelectedSubtypesBar(lbl, state.selected.get(lbl.code), {
        idPrefix,
        reqSub,
        isExpanded,
        readOnly,
        onToggleExpand: callbacks.onToggleExpand,
      })
    );
    if (isExpanded) card.appendChild(buildExpandedSubtypesPanel(lbl, idPrefix, state, callbacks));
  }
  return card;
}

function matchesSearchQuery(lbl, q) {
  if (!q) return true;
  const hay = [
    lbl.code,
    lbl.label,
    lbl.summary || "",
    lbl.definition || "",
    ...(lbl.subtypes || []),
    ...Object.values(lbl.subtype_labels || {}),
    ...(lbl.regional_anchors || []),
  ]
    .join(" ")
    .toLowerCase();
  return hay.includes(q);
}

function syncHeaderTabBadges(state, els, codedAxesCount, totalClasses) {
  const allTabCount = document.getElementById("tabCount-all");
  const allTabBtn = document.getElementById("tab-all");
  if (allTabCount) allTabCount.textContent = `${state.selected.size}/${totalClasses}`;
  if (allTabBtn) allTabBtn.classList.toggle("has-hits", state.selected.size > 0);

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
  if (stage0Count) stage0Count.textContent = stage0Done ? "Done" : gate ? "1/2" : "0/2";
  els.axesSummaryText.textContent = `${codedAxesCount} of ${state.taxonomy.axes.length} axes coded, ${state.selected.size} classes selected`;
}

export function renderTaxonomyPanels(state, els, searchQuery, callbacks, crossRefs) {
  const q = searchQuery.trim().toLowerCase();
  const allowedSubset = state.restrictedGates.get(getSelectedRadio("stage0_usability")) || null;
  const allHost = document.getElementById("panelInner-all");
  if (!allHost) return;
  allHost.textContent = "";

  let codedAxesCount = 0;
  let totalMatches = 0;
  let totalClasses = 0;

  state.taxonomy.axes.forEach((axis, idx) => {
    const visibleLabels = axis.labels.filter((l) => l.ui_placement !== "footer_safety_valve");
    totalClasses += visibleLabels.length;
    const panelInner = document.getElementById(`panelInner-${idx}`);
    if (!panelInner) return;
    panelInner.textContent = "";

    const matching = visibleLabels.filter((lbl) => matchesSearchQuery(lbl, q));
    const checkedCount = visibleLabels.filter((l) => state.selected.has(l.code)).length;
    if (checkedCount > 0) codedAxesCount += 1;

    const countEl = document.getElementById(`tabCount-${idx}`);
    const tabEl = document.getElementById(`tab-${idx}`);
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
      return;
    }

    const grid = document.createElement("div");
    grid.className = "cards-grid";
    for (const lbl of matching) grid.appendChild(buildClassCard(lbl, allowedSubset, `ax${idx}`, state, callbacks, crossRefs));
    panelInner.appendChild(grid);

    totalMatches += matching.length;
    allHost.appendChild(banner.cloneNode(true));
    const allGrid = document.createElement("div");
    allGrid.className = "cards-grid";
    for (const lbl of matching) allGrid.appendChild(buildClassCard(lbl, allowedSubset, "all", state, callbacks, crossRefs));
    allHost.appendChild(allGrid);
  });

  if (totalMatches === 0) {
    const p = document.createElement("p");
    p.className = "empty-note";
    p.textContent = `No taxonomy classes match "${searchQuery}".`;
    allHost.appendChild(p);
  }
  syncHeaderTabBadges(state, els, codedAxesCount, totalClasses);
}
