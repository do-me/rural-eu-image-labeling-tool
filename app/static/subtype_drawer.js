// Docked zero-CLS subtype picker drawer (in-place sync) and on-demand Boundaries popover

export function getSubtypeLabel(lbl, slug) {
  if (lbl?.subtype_labels?.[slug]) return lbl.subtype_labels[slug];
  if (slug === "type_unclear") return "Unclear / cannot tell";
  return slug.replaceAll("_", " ");
}

function buildSubtypeTile(lbl, subSlug, state, callbacks) {
  const isExclusive = Boolean(lbl.exclusive_subtypes);
  const readOnly = Boolean(state.tutorialMode);
  const subLabel = getSubtypeLabel(lbl, subSlug);
  const subNote = lbl.subtype_notes?.[subSlug] || "";
  const subEx = (state.exemplars?._subtypes || {})[`${lbl.code}:${subSlug}`] || null;

  const tile = document.createElement("div");
  tile.className = `subtype-card${subSlug === "type_unclear" ? " is-unclear-opt" : ""}`;
  tile.dataset.subtypeSlug = subSlug;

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

function populateBoundariesContent(popoverEl, lbl, crossRefs, hide) {
  popoverEl.textContent = "";

  const head = document.createElement("div");
  head.className = "boundaries-pop-head";
  const title = document.createElement("strong");
  title.textContent = `${lbl.code} ${lbl.label}: boundaries & exclusions`;
  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "btn-icon-remove";
  closeBtn.setAttribute("aria-label", "Close boundaries");
  closeBtn.textContent = "\u00d7";
  closeBtn.addEventListener("click", () => hide(true));
  head.append(title, closeBtn);
  popoverEl.appendChild(head);

  if (lbl.exclude_bullets?.length) {
    const lblEx = document.createElement("div");
    lblEx.className = "boundaries-pop-sub";
    lblEx.textContent = "Do not use / exclude:";
    const ul = document.createElement("ul");
    ul.className = "card-bullets is-exclude";
    for (const item of lbl.exclude_bullets) {
      const li = document.createElement("li");
      crossRefs.renderRichText(li, item, lbl.code);
      ul.appendChild(li);
    }
    popoverEl.append(lblEx, ul);
  }

  if (lbl.regional_anchors?.length) {
    const lblReg = document.createElement("div");
    lblReg.className = "boundaries-pop-sub";
    lblReg.textContent = "Regional craft examples across Europe (6 macro-regions):";
    const ul = document.createElement("ul");
    ul.className = "card-bullets is-neutral";
    for (const anchor of lbl.regional_anchors) {
      const li = document.createElement("li");
      li.textContent = anchor;
      ul.appendChild(li);
    }
    popoverEl.append(lblReg, ul);
  }
  return closeBtn;
}

function positionPopoverNear(popoverEl, trigger) {
  popoverEl.style.insetBlockStart = "0px";
  popoverEl.style.insetInlineStart = "0px";
  const rect = trigger.getBoundingClientRect();
  const pad = 12;
  const maxW = Math.min(400, window.innerWidth - pad * 2);
  popoverEl.style.maxInlineSize = `${maxW}px`;
  const box = popoverEl.getBoundingClientRect();
  const h = box.height || 180;
  const w = box.width || maxW;
  let top = rect.bottom + 8;
  if (top + h > window.innerHeight - pad) top = Math.max(pad, rect.top - h - 8);
  const left = Math.max(pad, Math.min(rect.left, window.innerWidth - w - pad));
  popoverEl.style.insetBlockStart = `${Math.round(top)}px`;
  popoverEl.style.insetInlineStart = `${Math.round(left)}px`;
}

export function createBoundariesPopoverController(popoverEl, crossRefs) {
  let activeTrigger = null;
  let closedTrigger = null;
  let closedAt = 0;

  function isOpen() {
    if (!popoverEl || popoverEl.hidden) return false;
    if (typeof popoverEl.matches === "function" && typeof popoverEl.showPopover === "function") {
      try {
        return popoverEl.matches(":popover-open");
      } catch {
        return !popoverEl.hidden;
      }
    }
    return true;
  }

  function clearTriggerState(restoreFocus = false) {
    const prev = activeTrigger;
    if (prev) {
      prev.setAttribute("aria-expanded", "false");
      closedTrigger = prev;
      closedAt = Date.now();
      activeTrigger = null;
      if (restoreFocus) prev.focus({ preventScroll: true });
    }
  }

  function hide(restoreFocus = false) {
    if (!popoverEl) return;
    popoverEl.hidden = true;
    if (typeof popoverEl.hidePopover === "function") {
      try {
        if (popoverEl.matches(":popover-open")) popoverEl.hidePopover();
      } catch {
        // Ignore if popover API unsupported
      }
    }
    clearTriggerState(restoreFocus);
  }

  function openFor(trigger, lbl) {
    if (!popoverEl || !lbl) return;
    // Toggle closed cleanly when re-clicking the same ? button (handles auto light-dismiss on pointerdown)
    if (activeTrigger === trigger || (closedTrigger === trigger && Date.now() - closedAt < 250)) {
      closedTrigger = null;
      hide(true);
      return;
    }
    clearTriggerState(false);
    const closeBtn = populateBoundariesContent(popoverEl, lbl, crossRefs, hide);
    activeTrigger = trigger;
    trigger.setAttribute("aria-expanded", "true");
    popoverEl.hidden = false;
    popoverEl.scrollTop = 0;
    if (typeof popoverEl.showPopover === "function") {
      try {
        if (!popoverEl.matches(":popover-open")) popoverEl.showPopover();
      } catch {
        // Fallback to fixed positioning
      }
    }
    positionPopoverNear(popoverEl, trigger);
    closeBtn.focus({ preventScroll: true });
  }

  popoverEl?.addEventListener("toggle", (e) => {
    if (e.newState === "closed") {
      popoverEl.hidden = true;
      clearTriggerState(false);
    }
  });
  window.addEventListener(
    "scroll",
    (e) => {
      if (isOpen() && e.target !== popoverEl && !popoverEl.contains(e.target)) hide(false);
    },
    { capture: true, passive: true }
  );
  document.addEventListener("pointerdown", (e) => {
    if (typeof popoverEl?.showPopover === "function" || !isOpen()) return;
    if (!popoverEl.contains(e.target) && e.target !== activeTrigger) hide(false);
  });

  return { openFor, hide, isOpen };
}
