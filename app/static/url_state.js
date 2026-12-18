// URL query-string and sessionStorage workspace view persistence

import { storageGet, storageRemove, storageSet } from "/static/theme.js";

const WORKSPACE_VIEW_KEY = "rl_workspace_view";

export function readStoredWorkspaceView(expectedSessionId = null) {
  const raw = storageGet(sessionStorage, WORKSPACE_VIEW_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object") return null;
    if (expectedSessionId && parsed.sessionId !== expectedSessionId) return null;
    return {
      sessionId: String(parsed.sessionId || "").trim(),
      img: String(parsed.img || "").trim(),
      tab: String(parsed.tab || "").trim(),
      filter: String(parsed.filter || "").trim(),
    };
  } catch {
    return null;
  }
}

export function clearStoredWorkspaceView() {
  storageRemove(sessionStorage, WORKSPACE_VIEW_KEY);
}

export function readUrlState() {
  const params = new URLSearchParams(window.location.search);
  const tutorial = params.get("tutorial") === "1";
  const idxRaw = Number.parseInt(params.get("idx") || "", 10);
  return {
    tutorial,
    idx: Number.isInteger(idxRaw) && idxRaw >= 1 ? idxRaw : 1,
    sessionId: (params.get("session") || "").trim(),
    img: (params.get("img") || "").trim(),
    tab: (params.get("tab") || "").trim(),
    filter: (params.get("filter") || "").trim(),
  };
}

export function syncUrlState(state) {
  const params = new URLSearchParams();
  if (state.tutorialMode) {
    params.set("tutorial", "1");
    params.set("idx", String((state.currentIndex || 0) + 1));
    if (state.activeTab) params.set("tab", state.activeTab);
  } else if (state.session?.session_id) {
    params.set("session", state.session.session_id);
    const cur = state.filtered[state.currentIndex];
    const img = cur?.blind_id || "";
    const tab = state.activeTab || "";
    const filter = state.statusFilter || "all";
    if (img) params.set("img", img);
    if (tab) params.set("tab", tab);
    if (filter && filter !== "all") {
      params.set("filter", filter);
    }
    storageSet(
      sessionStorage,
      WORKSPACE_VIEW_KEY,
      JSON.stringify({ sessionId: state.session.session_id, img, tab, filter })
    );
  }
  const qs = params.toString();
  const nextUrl = qs ? `${window.location.pathname}?${qs}` : window.location.pathname;
  if (`${window.location.pathname}${window.location.search}` !== nextUrl) {
    try {
      window.history.replaceState(null, "", nextUrl);
    } catch {
      // Ignore in restricted history contexts
    }
  }
}

export function clearUrlState() {
  if (!window.location.search) return;
  try {
    window.history.replaceState(null, "", window.location.pathname);
  } catch {
    // Ignore in restricted history contexts
  }
}
