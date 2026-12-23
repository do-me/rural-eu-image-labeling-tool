// Docked zero-CLS subtype picker drawer (in-place sync preserves scroll & thumbnails)

import { resolveAssetUrl } from "./theme.js";

const UNCLEAR_SLUGS = new Set(["type_unclear", "role_unclear"]);

export function getSubtypeLabel(lbl, slug) {
  if (lbl?.subtype_labels?.[slug]) return lbl.subtype_labels[slug];
  if (UNCLEAR_SLUGS.has(slug)) return "Unclear / cannot tell";
  return slug.replaceAll("_", " ");
}

function buildSubtypeTile(lbl, subSlug, state, callbacks) {
  const isExclusive = Boolean(lbl.exclusive_subtypes);
  const readOnly = Boolean(state.tutorialMode);
  const subLabel = getSubtypeLabel(lbl, subSlug);
  const subNote = lbl.subtype_notes?.[subSlug] || "";
  const subEx = (state.exemplars?._subtypes || {})[`${lbl.code}:${subSlug}`] || null;

  const tile = document.createElement("div");
  tile.className = `subtype-card${UNCLEAR_SLUGS.has(subSlug) ? " is-unclear-opt" : ""}`;
  tile.dataset.subtypeSlug = subSlug;

  if (subEx) {
    const url = resolveAssetUrl(`/exemplars/${encodeURIComponent(subEx.filename)}`);
    const cap = `${lbl.code} ${lbl.label}: ${subLabel}`;
    const thumbBtn = document.createElement("button");
    thumbBtn.type = "button";
    thumbBtn.className = "subtype-thumb-btn";
    thumbBtn.title = `${cap} (click to zoom)`;
    thumbBtn.setAttribute("aria-label", `Zoom example for ${cap}`);
    thumbBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      callbacks.onZoomImage(url, cap, subEx);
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
  if (isExclusive || UNCLEAR_SLUGS.has(subSlug)) inp.className = "radio-style-toggle";
  inp.id = `drawer_sub_${lbl.code}_${subSlug}`;
  inp.dataset.code = lbl.code;
  inp.dataset.subtype = subSlug;
  inp.value = subSlug;
  inp.disabled = readOnly;
  inp.addEventListener("change", () => {
    const curEntry = state.selected.get(lbl.code);
    if (!curEntry) return;
    callbacks.onSubtypeToggle(lbl.code, curEntry, subSlug, inp.checked, isExclusive);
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

function syncSubtypeDrawerTiles(drawer, entry, readOnly) {
  for (const tile of drawer.querySelectorAll(".subtype-card")) {
    const slug = tile.dataset.subtypeSlug;
    const isChecked = Boolean(entry?.subtypes?.has(slug));
    tile.classList.toggle("is-checked", isChecked);
    const inp = tile.querySelector("input");
    if (inp) {
      inp.checked = isChecked;
      inp.disabled = readOnly;
    }
  }
}

export function renderSubtypeDrawer(state, els, callbacks) {
  const drawer = els.subtypeDrawer;
  if (!drawer) return;
  const code = state.expandedCardCode;
  const lbl = code ? state.labelIndex.get(code) : null;
  const entry = code ? state.selected.get(code) : null;
  const readOnly = Boolean(state.tutorialMode);
  const show = Boolean(lbl && entry && lbl.subtypes?.length);

  if (!show) {
    drawer.hidden = true;
    drawer.dataset.code = "";
    drawer.textContent = "";
    return;
  }

  // In-place sync when already displaying this class (preserves drawer scrollTop & images!)
  if (drawer.dataset.code === lbl.code && !drawer.hidden) {
    syncSubtypeDrawerTiles(drawer, entry, readOnly);
    return;
  }

  const reqSub = state.requiredSubtypeParents.has(lbl.code);
  drawer.hidden = false;
  drawer.dataset.code = lbl.code;
  drawer.textContent = "";
  drawer.scrollTop = 0;

  const head = document.createElement("div");
  head.className = "subtype-drawer-head";
  const titleWrap = document.createElement("div");
  titleWrap.className = "subtype-drawer-title";
  const codeSpan = document.createElement("span");
  codeSpan.className = "tax-code";
  codeSpan.textContent = lbl.code;
  const h3 = document.createElement("h3");
  h3.textContent = `Subtypes for ${lbl.label}`;
  const reqTag = document.createElement("span");
  reqTag.className = reqSub ? "req-pill" : "badge badge-muted";
  reqTag.textContent = reqSub
    ? "Required: choose at least one"
    : lbl.exclusive_subtypes
      ? "Optional: choose one"
      : "Optional";
  titleWrap.append(codeSpan, h3, reqTag);

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn btn-sm btn-secondary";
  closeBtn.textContent = "Done";
  closeBtn.title = "Close subtype picker (Esc)";
  closeBtn.addEventListener("click", () => callbacks.onCloseDrawer(lbl.code));
  head.append(titleWrap, closeBtn);
  drawer.appendChild(head);

  if (lbl.subtype_guide) {
    const guide = document.createElement("p");
    guide.className = "subtype-guide-text";
    guide.textContent = lbl.subtype_guide;
    drawer.appendChild(guide);
  }

  const grid = document.createElement("div");
  grid.className = "subtype-cards-grid";
  for (const subSlug of lbl.subtypes) {
    grid.appendChild(buildSubtypeTile(lbl, subSlug, state, callbacks));
  }
  drawer.appendChild(grid);
  syncSubtypeDrawerTiles(drawer, entry, readOnly);
}
