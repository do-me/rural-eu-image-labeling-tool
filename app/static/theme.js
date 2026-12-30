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
const DEMO_MODE =
  document.querySelector('meta[name="labeler-demo-mode"]')?.content === "true";
let demoModulePromise = null;

export function isDemoMode() {
  return DEMO_MODE;
}

export function resolveAssetUrl(path) {
  if (!DEMO_MODE || !path || !path.startsWith("/")) return path;
  return new URL(`../${path.replace(/^\/+/, "")}`, import.meta.url).href;
}

function resolveStore(store) {
  if (store === "local") return window.localStorage;
  if (store === "session") return window.sessionStorage;
  return store;
}

export function storageGet(store, key, fallback = null) {
  try {
    const target = resolveStore(store);
    const val = target ? target.getItem(key) : null;
    return val === null ? fallback : val;
  } catch (err) {
    console.warn("Storage read failed:", err);
    return fallback;
  }
}

export function storageSet(store, key, value) {
  try {
    const target = resolveStore(store);
    if (!target) return false;
    target.setItem(key, value);
    return true;
  } catch (err) {
    console.warn("Storage write failed:", err);
    return false;
  }
}

export function storageRemove(store, key) {
  try {
    const target = resolveStore(store);
    if (target) target.removeItem(key);
  } catch (err) {
    console.warn("Storage remove failed:", err);
  }
}

function getStoredColorScheme() {
  const v = storageGet("local", "color-scheme");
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
    storageRemove("local", "color-scheme");
    applyColorScheme(null);
  } else {
    storageSet("local", "color-scheme", target);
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
  if (DEMO_MODE && typeof url === "string" && url.startsWith("/api/")) {
    if (!demoModulePromise) {
      demoModulePromise = import("./demo_backend.js").catch((err) => {
        demoModulePromise = null;
        throw err;
      });
    }
    const mod = await demoModulePromise;
    const request = () => mod.handleDemoRequest(url, options);
    return navigator.locks ? navigator.locks.request("labeler-preview", request) : request();
  }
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
