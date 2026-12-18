// Top-layer floating overlay toast notifications (zero layout shift, 5s auto-dismiss, close button)

const DEFAULT_DURATION_MS = 5000;

function announce(liveEl, message) {
  if (typeof document.ariaNotify === "function") {
    try {
      document.ariaNotify(message);
      return;
    } catch {
      // Fallback to live region below
    }
  }
  if (!liveEl) return;
  liveEl.textContent = "";
  window.requestAnimationFrame(() => {
    liveEl.textContent = message;
  });
}

function buildToastCard(message, type, action, onDismiss) {
  const card = document.createElement("div");
  const variant = type === "err" ? "is-err" : type === "info" ? "is-info" : "is-ok";
  card.className = `toast-card ${variant}`;

  const text = document.createElement("span");
  text.className = "toast-text";
  text.textContent = message;
  card.appendChild(text);

  if (action) {
    const isFn = typeof action === "function";
    const actBtn = document.createElement("button");
    actBtn.type = "button";
    actBtn.className = "btn btn-sm btn-secondary toast-action-btn";
    actBtn.textContent = isFn ? "Retry save" : action.label;
    actBtn.addEventListener("click", () => {
      onDismiss();
      if (isFn) action();
      else if (action.onClick) action.onClick();
    });
    card.appendChild(actBtn);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close-btn";
  closeBtn.setAttribute("aria-label", "Dismiss notification");
  closeBtn.textContent = "\u00d7";
  closeBtn.addEventListener("click", onDismiss);
  card.appendChild(closeBtn);
  return card;
}

function bindToastAutoDismiss(card, record, isCurrent, onDismiss) {
  const startTimer = () => {
    if (record.remaining <= 0 || !isCurrent()) return;
    record.startedAt = Date.now();
    record.timerId = window.setTimeout(() => {
      if (isCurrent()) onDismiss();
    }, record.remaining);
  };
  const pauseTimer = () => {
    if (record.timerId !== null) {
      window.clearTimeout(record.timerId);
      record.timerId = null;
      record.remaining = Math.max(800, record.remaining - (Date.now() - record.startedAt));
    }
  };
  card.addEventListener("pointerenter", pauseTimer);
  card.addEventListener("pointerleave", startTimer);
  card.addEventListener("focusin", pauseTimer);
  card.addEventListener("focusout", startTimer);
  startTimer();
}

export function createToastManager(regionEl, liveEl) {
  let activeToast = null;

  function dismissCurrent() {
    if (!activeToast) return;
    if (activeToast.timerId !== null) window.clearTimeout(activeToast.timerId);
    const node = activeToast.el;
    activeToast = null;
    if (node.parentNode) node.remove();
    if (regionEl.children.length === 0 && typeof regionEl.hidePopover === "function") {
      try {
        if (regionEl.matches(":popover-open")) regionEl.hidePopover();
      } catch {
        // Ignore if popover API unsupported
      }
    }
  }

  function show(message, type = "ok", action = null, durationMs = DEFAULT_DURATION_MS) {
    dismissCurrent();
    if (!message) return;
    const card = buildToastCard(message, type, action, dismissCurrent);
    regionEl.appendChild(card);
    if (typeof regionEl.showPopover === "function") {
      try {
        if (!regionEl.matches(":popover-open")) regionEl.showPopover();
      } catch {
        // Fallback to fixed CSS positioning
      }
    }
    const spoken = action ? `${message} Actions available.` : message;
    announce(liveEl, spoken);
    const record = { el: card, timerId: null, remaining: durationMs, startedAt: Date.now() };
    activeToast = record;
    bindToastAutoDismiss(card, record, () => activeToast === record, dismissCurrent);
  }

  return { show, hide: dismissCurrent };
}
