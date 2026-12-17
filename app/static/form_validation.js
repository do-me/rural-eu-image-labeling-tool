// Accessible :user-invalid ARIA synchronization after user interaction

function linkError(el, shown) {
  const errorId = el.dataset.error;
  if (!errorId) return;
  const ids = (el.getAttribute("aria-describedby") || "")
    .split(/\s+/)
    .filter((id) => id && id !== errorId);
  if (shown) ids.push(errorId);
  if (ids.length) el.setAttribute("aria-describedby", ids.join(" "));
  else el.removeAttribute("aria-describedby");
}

function createErrorAnnouncer() {
  const announcer = document.createElement("div");
  announcer.setAttribute("aria-live", "polite");
  announcer.className = "visually-hidden";
  document.body.append(announcer);
  let timer = null;
  let lastField = null;

  return {
    announce(el) {
      const errorEl = el.dataset.error ? document.getElementById(el.dataset.error) : null;
      if (!errorEl) return;
      const labelText = el.labels?.[0]?.textContent?.trim();
      const prefix = labelText ? `${labelText}: ` : "";
      window.clearTimeout(timer);
      announcer.textContent = "";
      lastField = el;
      timer = window.setTimeout(() => {
        announcer.textContent = `${prefix}${errorEl.textContent.trim()}`;
      }, 350);
    },
    clearIfField(el) {
      if (lastField !== el) return;
      window.clearTimeout(timer);
      announcer.textContent = "";
    },
  };
}

export function initAccessibleValidation(root = document) {
  const flagged = new WeakSet();
  const announced = new WeakSet();
  const live = createErrorAnnouncer();

  const syncAria = (el, announce = false) => {
    if (!el || !el.matches?.("input, select, textarea")) return;
    let invalid = false;
    try {
      invalid = el.matches(":user-invalid");
    } catch {
      invalid = !el.validity.valid;
    }
    if (invalid) {
      if (announce && !announced.has(el)) {
        live.announce(el);
        announced.add(el);
      }
      el.setAttribute("aria-invalid", "true");
      linkError(el, true);
      flagged.add(el);
    } else if (flagged.has(el) || el.getAttribute("aria-invalid") !== "true") {
      el.setAttribute("aria-invalid", "false");
      linkError(el, false);
      flagged.delete(el);
      announced.delete(el);
      live.clearIfField(el);
    }
  };

  for (const el of root.querySelectorAll("input, select, textarea")) syncAria(el);
  root.addEventListener("blur", (e) => syncAria(e.target, true), true);
  root.addEventListener("input", (e) => {
    if (e.target?.hasAttribute?.("aria-invalid")) {
      announced.delete(e.target);
      syncAria(e.target);
    }
  });
  root.addEventListener("change", (e) => syncAria(e.target, true), true);
  root.addEventListener(
    "invalid",
    (e) => {
      syncAria(e.target, true);
    },
    true
  );
  root.addEventListener(
    "reset",
    (e) => {
      window.setTimeout(() => {
        for (const el of e.target?.elements || []) syncAria(el);
      }, 0);
    },
    true
  );
}
