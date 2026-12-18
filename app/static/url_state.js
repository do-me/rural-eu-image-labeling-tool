// URL query-string state persistence for session, current photo, active tab, filter, and tutorial mode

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
    if (cur?.blind_id) params.set("img", cur.blind_id);
    if (state.activeTab) params.set("tab", state.activeTab);
    if (state.statusFilter && state.statusFilter !== "all") {
      params.set("filter", state.statusFilter);
    }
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
