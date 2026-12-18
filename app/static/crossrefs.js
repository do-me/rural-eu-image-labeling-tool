// Interactive class cross-reference links with WCAG 1.4.13 hovercards and click-to-jump navigation

const CODE_REF_RE = /\(([A-Z]{2}\d{2}[ab]?)(?::([a-z0-9_]+))?\)/g;

function positionHovercardNear(hovercardEl, trigger) {
  hovercardEl.style.insetBlockStart = "0px";
  hovercardEl.style.insetInlineStart = "0px";
  const rect = trigger.getBoundingClientRect();
  const pad = 10;
  const cardW = Math.min(340, window.innerWidth - pad * 2);
  hovercardEl.style.maxInlineSize = `${cardW}px`;
  const cardRect = hovercardEl.getBoundingClientRect();
  const h = cardRect.height || 140;
  const w = cardRect.width || cardW;

  let top = rect.bottom + 8;
  if (top + h > window.innerHeight - pad) top = Math.max(pad, rect.top - h - 8);
  let left = rect.left;
  if (left + w > window.innerWidth - pad) left = Math.max(pad, window.innerWidth - w - pad);
  hovercardEl.style.insetBlockStart = `${Math.round(top)}px`;
  hovercardEl.style.insetInlineStart = `${Math.round(left)}px`;
}

function populateHovercardContent(hovercardEl, meta) {
  hovercardEl.textContent = "";
  const head = document.createElement("div");
  head.className = "hovercard-head";
  const badge = document.createElement("span");
  badge.className = "tax-code";
  badge.textContent = meta.code;
  const title = document.createElement("strong");
  title.textContent = meta.label;
  head.append(badge, title);

  const axis = document.createElement("div");
  axis.className = "hovercard-axis";
  axis.textContent = meta._axisLabel || "";

  const summary = document.createElement("p");
  summary.className = "hovercard-summary";
  summary.textContent = meta.summary || meta.definition || "";

  hovercardEl.append(head, axis, summary);
  if (meta.include_bullets?.length) {
    const ul = document.createElement("ul");
    ul.className = "hovercard-bullets";
    for (const b of meta.include_bullets.slice(0, 2)) {
      const li = document.createElement("li");
      li.textContent = b;
      ul.appendChild(li);
    }
    hovercardEl.appendChild(ul);
  }
  const hint = document.createElement("div");
  hint.className = "hovercard-hint";
  hint.textContent = "Click to jump to this class";
  hovercardEl.appendChild(hint);
}

function buildCodeRefButton(code, meta, handlers) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "code-ref";
  btn.dataset.refCode = code;
  btn.textContent = code;
  btn.setAttribute("aria-label", `Jump to ${meta.label} (${code})`);
  btn.addEventListener("pointerenter", () => handlers.showFor(btn, code));
  btn.addEventListener("pointerleave", handlers.scheduleHide);
  btn.addEventListener("focus", () => handlers.showFor(btn, code));
  btn.addEventListener("blur", handlers.scheduleHide);
  btn.addEventListener("click", (e) => {
    e.preventDefault();
    e.stopPropagation();
    handlers.hideNow();
    handlers.onJumpToCode(code);
  });
  return btn;
}

export function createCrossRefController(state, hovercardEl, onJumpToCode) {
  let hideTimer = null;
  let activeTrigger = null;

  const clearHideTimer = () => {
    if (hideTimer !== null) {
      window.clearTimeout(hideTimer);
      hideTimer = null;
    }
  };

  const hideNow = () => {
    clearHideTimer();
    if (activeTrigger) {
      activeTrigger.removeAttribute("aria-describedby");
      activeTrigger = null;
    }
    hovercardEl.hidden = true;
    if (typeof hovercardEl.hidePopover === "function") {
      try {
        if (hovercardEl.matches(":popover-open")) hovercardEl.hidePopover();
      } catch {
        // Ignore if popover unsupported
      }
    }
  };

  const scheduleHide = () => {
    clearHideTimer();
    hideTimer = window.setTimeout(hideNow, 160);
  };

  const showFor = (trigger, code) => {
    const meta = state.labelIndex.get(code);
    if (!meta) return;
    clearHideTimer();
    activeTrigger = trigger;
    trigger.setAttribute("aria-describedby", hovercardEl.id);
    populateHovercardContent(hovercardEl, meta);
    hovercardEl.hidden = false;
    if (typeof hovercardEl.showPopover === "function") {
      try {
        if (!hovercardEl.matches(":popover-open")) hovercardEl.showPopover();
      } catch {
        // Fallback to fixed positioning
      }
    }
    positionHovercardNear(hovercardEl, trigger);
  };

  hovercardEl.addEventListener("pointerenter", clearHideTimer);
  hovercardEl.addEventListener("pointerleave", scheduleHide);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !hovercardEl.hidden) hideNow();
  });
  window.addEventListener("scroll", hideNow, { capture: true, passive: true });

  const handlers = { showFor, scheduleHide, hideNow, onJumpToCode };

  function renderRichText(container, text, selfCode = null) {
    container.textContent = "";
    const str = String(text || "");
    CODE_REF_RE.lastIndex = 0;
    let lastIdx = 0;
    let match = CODE_REF_RE.exec(str);
    while (match !== null) {
      const [fullToken, code] = match;
      const meta = state.labelIndex.get(code);
      if (meta && code !== selfCode) {
        if (match.index > lastIdx) container.appendChild(document.createTextNode(str.slice(lastIdx, match.index)));
        container.appendChild(buildCodeRefButton(code, meta, handlers));
        lastIdx = match.index + fullToken.length;
      }
      match = CODE_REF_RE.exec(str);
    }
    if (lastIdx < str.length) container.appendChild(document.createTextNode(str.slice(lastIdx)));
  }

  return { renderRichText, hideNow };
}
