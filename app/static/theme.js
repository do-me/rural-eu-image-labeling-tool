// Shared theme management, Stage-0 display labels, safe storage, and resilient JSON fetch

export const STAGE0_LABELS = {
  PG_OUTDOOR_SCENE: "Outdoor scene",
  PG_OUTDOOR_CLOSEUP: "Outdoor close-up",
  PG_INDOOR: "Indoor",
  PG_PORTRAIT_SELFIE: "Portrait / selfie",
  PG_NON_PHOTO_GRAPHIC: "Non-photo, map, or collage",
  PG_UNUSABLE_TECHNICAL: "Unusable / unreadable",
};

const colorSchemeMeta = document.querySelector('meta[name="color-scheme"]');
const darkQuery = window.matchMedia("(prefers-color-scheme: dark)");

export function storageGet(store, key, fallback = null) {
  try {
    const val = store.getItem(key);
    return val === null ? fallback : val;
  } catch (err) {
    console.warn("Storage read failed:", err);
    return fallback;
  }
}

export function storageSet(store, key, value) {
  try {
    store.setItem(key, value);
  } catch (err) {
    console.warn("Storage write failed:", err);
  }
}

export function storageRemove(store, key) {
  try {
    store.removeItem(key);
  } catch (err) {
    console.warn("Storage remove failed:", err);
  }
}

function getStoredColorScheme() {
  const v = storageGet(localStorage, "color-scheme");
  return v === "light" || v === "dark" ? v : null;
}

function getSystemColorScheme() {
  return darkQuery.matches ? "dark" : "light";
}

function applyColorScheme(value) {
  if (colorSchemeMeta) {
    colorSchemeMeta.content = value === "light" || value === "dark" ? value : "light dark";
  }
}

export function toggleColorScheme() {
  const rendered = getStoredColorScheme() || getSystemColorScheme();
  const target = rendered === "dark" ? "light" : "dark";
  const system = getSystemColorScheme();
  if (target === system) {
    storageRemove(localStorage, "color-scheme");
    applyColorScheme(null);
  } else {
    storageSet(localStorage, "color-scheme", target);
    applyColorScheme(target);
  }
}

export function initThemeControls() {
  for (const btn of document.querySelectorAll(".js-theme-toggle")) {
    btn.addEventListener("click", toggleColorScheme);
  }
  window.addEventListener("storage", (e) => {
    if (e.key === "color-scheme") applyColorScheme(e.newValue);
  });
}

export async function fetchJson(url, options = {}) {
  const resp = await fetch(url, options);
  const contentType = resp.headers.get("content-type") || "";
  let data = null;
  if (contentType.includes("application/json")) {
    try {
      data = await resp.json();
    } catch {
      data = null;
    }
  }
  if (!resp.ok) {
    const rawDetail = data && (data.detail || data.error);
    const message = Array.isArray(rawDetail)
      ? rawDetail.map((d) => d?.msg || JSON.stringify(d)).join("; ")
      : rawDetail || `Request failed (HTTP ${resp.status}).`;
    const err = new Error(message);
    err.status = resp.status;
    err.data = data;
    throw err;
  }
  return data;
}
