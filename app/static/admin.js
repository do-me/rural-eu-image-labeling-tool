// Admin dashboard client with live SVG graphs, exports, and campaign upload

import { renderCampaignsTable, renderLabelersTable } from "./admin_tables.js";
import { featureAxisColor, renderDailyBarChart, renderHorizontalBarChart } from "./charts.js";
import { STAGE0_LABELS, fetchJson, initThemeControls, isDemoMode } from "./theme.js";

const DEFAULT_UPLOAD_HINT =
  "Select multiple JPG/PNG/WEBP files or a .zip archive. Original filenames are preserved.";
let refreshSeq = 0;

const els = {
  adminLoginView: document.getElementById("adminLoginView"),
  adminAppView: document.getElementById("adminAppView"),
  adminLoginForm: document.getElementById("adminLoginForm"),
  adminTokenInput: document.getElementById("adminTokenInput"),
  loginSubmitBtn: document.getElementById("loginSubmitBtn"),
  loginError: document.getElementById("loginError"),
  logoutBtn: document.getElementById("logoutBtn"),

  campaignFilter: document.getElementById("campaignFilter"),
  refreshStatsBtn: document.getElementById("refreshStatsBtn"),
  adminBanner: document.getElementById("adminBanner"),

  exportJsonLink: document.getElementById("exportJsonLink"),
  exportParquetLink: document.getElementById("exportParquetLink"),
  exportEventsLink: document.getElementById("exportEventsLink"),

  kpiTotalLabels: document.getElementById("kpiTotalLabels"),
  kpiTotalEvents: document.getElementById("kpiTotalEvents"),
  kpiCoveredImages: document.getElementById("kpiCoveredImages"),
  kpiDoubleCoded: document.getElementById("kpiDoubleCoded"),
  kpiLabelers: document.getElementById("kpiLabelers"),
  kpiCampaigns: document.getElementById("kpiCampaigns"),
  kpiMedianSec: document.getElementById("kpiMedianSec"),
  kpiFlagged: document.getElementById("kpiFlagged"),
  kpiBackups: document.getElementById("kpiBackups"),
  kpiLatestBackup: document.getElementById("kpiLatestBackup"),

  chartLabelers: document.getElementById("chartLabelers"),
  chartStage0: document.getElementById("chartStage0"),
  chartFeatures: document.getElementById("chartFeatures"),
  chartDaily: document.getElementById("chartDaily"),

  uploadCampaignForm: document.getElementById("uploadCampaignForm"),
  campaignNameInput: document.getElementById("campaignNameInput"),
  campaignDescInput: document.getElementById("campaignDescInput"),
  campaignBatchSize: document.getElementById("campaignBatchSize"),
  campaignIrrCount: document.getElementById("campaignIrrCount"),
  campaignLeaseTtl: document.getElementById("campaignLeaseTtl"),
  campaignFilesInput: document.getElementById("campaignFilesInput"),
  campaignTaxonomyInput: document.getElementById("campaignTaxonomyInput"),
  uploadSelectionHint: document.getElementById("uploadSelectionHint"),
  uploadSubmitBtn: document.getElementById("uploadSubmitBtn"),

  campaignsTableBody: document.getElementById("campaignsTableBody"),
  labelersTableBody: document.getElementById("labelersTableBody"),
};

function showAdminBanner(msg, type = "ok") {
  els.adminBanner.textContent = msg;
  els.adminBanner.className = `status-banner ${type === "ok" ? "is-ok" : "is-err"}`;
  els.adminBanner.hidden = !msg;
}

function showLoginView(message = "") {
  els.adminAppView.hidden = true;
  els.adminLoginView.hidden = false;
  els.loginError.textContent = message;
  els.loginError.hidden = !message;
  els.adminTokenInput.focus();
}

function showDashboardView() {
  els.adminLoginView.hidden = true;
  els.adminAppView.hidden = false;
}

function syncExportLinks() {
  const cid = els.campaignFilter.value;
  const q = cid ? `?campaign_id=${encodeURIComponent(cid)}` : "";
  const scope = document.getElementById("includeDrafts").checked ? q + (q ? "&" : "?") + "include_drafts=true" : q;
  const targets = [
    [els.exportJsonLink, `/api/admin/export/json${scope}`],
    [els.exportParquetLink, `/api/admin/export/parquet${scope}`],
    [els.exportEventsLink, `/api/admin/export/events.ndjson${q}`],
  ];
  for (const link of els.campaignsTableBody.querySelectorAll("a[data-base-href]")) {
    targets.push([link, link.dataset.baseHref + (scope === q ? "" : "&include_drafts=true")]);
  }
  for (const [el, url] of targets) {
    if (!el) continue;
    if (isDemoMode()) {
      el.dataset.exportHref = url;
      el.href = "#";
    } else {
      el.href = url;
    }
  }
}

function populateCampaignFilter(campaigns, selectedId) {
  els.campaignFilter.textContent = "";
  els.campaignFilter.appendChild(new Option("All campaigns", ""));
  for (const c of campaigns) {
    els.campaignFilter.appendChild(
      new Option(`${c.name} (${c.label_count.toLocaleString()} labels)`, c.id, false, c.id === selectedId)
    );
  }
  els.campaignFilter.value = selectedId || "";
  syncExportLinks();
}

async function releaseStaleLeases(campaignId, triggerBtn) {
  if (triggerBtn) triggerBtn.disabled = true;
  try {
    const res = await fetchJson(
      `/api/admin/campaigns/${encodeURIComponent(campaignId)}/release-stale`,
      { method: "POST" }
    );
    showAdminBanner(
      res.released_count > 0
        ? `Released ${res.released_count.toLocaleString()} stale unfinished images from ${res.affected_sessions} inactive session(s).`
        : `No stale unfinished leases older than ${res.lease_ttl_hours} hours found.`,
      "ok"
    );
    await refreshDashboard();
  } catch (err) {
    if (err.status === 401) showLoginView("Admin session expired. Sign in again to continue.");
    else showAdminBanner(err.message, "err");
  } finally {
    if (triggerBtn) triggerBtn.disabled = false;
  }
}

async function releaseLabelerSession(row, triggerBtn) {
  if (!row.labeler_key) return;
  const cid = els.campaignFilter.value || null;
  const scopeDesc = cid ? `campaign ${cid}` : "all campaigns";
  const sessNote =
    row.unfinished_sessions > 1 ? ` across ${row.unfinished_sessions} sessions` : "";
  const ok = window.confirm(
    `Release ${row.unfinished_images.toLocaleString()} unfinished image(s) from ${row.labeler_name}${sessNote} (${scopeDesc}) back to the shared pool? Saved labels will never be deleted.`
  );
  if (!ok) return;
  if (triggerBtn) triggerBtn.disabled = true;
  try {
    const res = await fetchJson("/api/admin/labelers/release-unfinished", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ labeler_key: row.labeler_key, campaign_id: cid }),
    });
    showAdminBanner(
      `Released ${res.released_count.toLocaleString()} unfinished images from ${row.labeler_name} (${res.affected_sessions} session(s)). ${res.completed_count.toLocaleString()} saved labels kept intact.`,
      "ok"
    );
    await refreshDashboard();
  } catch (err) {
    if (err.status === 401) showLoginView("Admin session expired. Sign in again to continue.");
    else showAdminBanner(err.message, "err");
  } finally {
    if (triggerBtn) triggerBtn.disabled = false;
  }
}

async function deleteLabelerLabels(row, triggerBtn) {
  if (!row.labeler_key) return;
  const cid = els.campaignFilter.value || null;
  const scopeDesc = cid ? `campaign ${cid}` : "all campaigns";
  const typed = window.prompt(
    `Delete all saved labels (${row.labels_saved.toLocaleString()}), drafts, and active assignments for "${row.labeler_name}" in ${scopeDesc}? Images will return to the shared pool (deletion events are preserved in the audit log).\n\nType "${row.labeler_name}" to confirm:`
  );
  if (typed === null) return;
  if (typed.trim().toLowerCase() !== row.labeler_name.trim().toLowerCase()) {
    showAdminBanner(
      `Deletion cancelled: typed name did not match "${row.labeler_name}".`,
      "err"
    );
    return;
  }
  if (triggerBtn) triggerBtn.disabled = true;
  try {
    const res = await fetchJson("/api/admin/labelers/delete-labels", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ labeler_key: row.labeler_key, campaign_id: cid }),
    });
    showAdminBanner(
      `Deleted ${res.deleted_annotations.toLocaleString()} label(s) and ${res.deleted_drafts.toLocaleString()} draft(s) from ${row.labeler_name}, and released ${res.released_assignments.toLocaleString()} assignment(s) across ${res.affected_sessions} session(s).`,
      "ok"
    );
    await refreshDashboard();
  } catch (err) {
    if (err.status === 401) showLoginView("Admin session expired. Sign in again to continue.");
    else showAdminBanner(err.message, "err");
  } finally {
    if (triggerBtn) triggerBtn.disabled = false;
  }
}

async function toggleCampaignStatus(campaignId, isActive, triggerBtn) {
  if (triggerBtn) triggerBtn.disabled = true;
  try {
    await fetchJson(`/api/admin/campaigns/${encodeURIComponent(campaignId)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ is_active: isActive }),
    });
    showAdminBanner(`Campaign ${campaignId} ${isActive ? "activated" : "archived"}.`, "ok");
    await refreshDashboard();
  } catch (err) {
    if (err.status === 401) showLoginView("Admin session expired. Sign in again to continue.");
    else showAdminBanner(err.message, "err");
  } finally {
    if (triggerBtn) triggerBtn.disabled = false;
  }
}

async function refreshDashboard() {
  const seq = ++refreshSeq;
  const cid = els.campaignFilter.value;
  const q = cid ? `?campaign_id=${encodeURIComponent(cid)}` : "";
  try {
    const data = await fetchJson(`/api/admin/stats${q}`);
    if (seq !== refreshSeq) return;
    const s = data.summary;

    els.kpiTotalLabels.textContent = s.total_labels.toLocaleString();
    els.kpiTotalEvents.textContent = `${s.total_events.toLocaleString()} immutable ${s.total_events === 1 ? "event" : "events"}`;
    const covPct = (s.coverage_pct ?? 0).toFixed(1);
    els.kpiCoveredImages.textContent = `${s.unique_labeled_images.toLocaleString()} / ${s.total_images.toLocaleString()} (${covPct}%)`;
    const irrText =
      s.irr_target_images > 0
        ? `, IRR ${s.irr_completed_images}/${s.irr_target_images}`
        : "";
    els.kpiDoubleCoded.textContent =
      `${(s.untouched_images ?? 0).toLocaleString()} untouched, ` +
      `${(s.leased_in_progress ?? 0).toLocaleString()} leased, ` +
      `${s.double_coded_images.toLocaleString()} double-coded${irrText}`;
    els.kpiLabelers.textContent = s.unique_labelers.toLocaleString();
    els.kpiCampaigns.textContent = `${s.campaign_count} ${s.campaign_count === 1 ? "campaign" : "campaigns"}`;
    els.kpiMedianSec.textContent = `${s.median_sec_per_image.toFixed(1)} s`;
    els.kpiFlagged.textContent = `${s.flagged_uncertain.toLocaleString()} flagged borderline`;
    els.kpiBackups.textContent = String(s.backup_count);
    els.kpiLatestBackup.textContent = s.latest_backup || `Auto every ${s.backup_every_n_saves} saves`;

    populateCampaignFilter(data.campaigns || [], cid);
    renderCampaignsTable(els.campaignsTableBody, data.campaigns || [], {
      onReleaseStale: releaseStaleLeases,
      onToggleActive: toggleCampaignStatus,
    });
    syncExportLinks();
    if (isDemoMode()) {
      for (const a of els.campaignsTableBody.querySelectorAll('a[href^="/api/admin/export/"]')) {
        a.dataset.exportHref = a.getAttribute("href") || "";
        a.href = "#";
      }
    }
    renderLabelersTable(els.labelersTableBody, data.labelers || [], {
      onReleaseSession: releaseLabelerSession,
      onDeleteLabels: deleteLabelerLabels,
    });

    renderHorizontalBarChart(
      els.chartLabelers,
      (data.labelers || []).slice(0, 15).map((r) => ({
        label: r.labeler_name,
        value: r.labels_saved,
        valueText: `${r.labels_saved} (${r.completion_pct.toFixed(0)}%)`,
        color: "var(--accent)",
      })),
      { ariaLabel: "Labels saved per labeler", emptyText: "No labelers yet." }
    );

    const stageTotal = Math.max(1, (data.stage0_distribution || []).reduce((acc, x) => acc + x.count, 0));
    renderHorizontalBarChart(
      els.chartStage0,
      (data.stage0_distribution || []).map((x) => ({
        label: STAGE0_LABELS[x.code] || x.code,
        value: x.count,
        valueText: `${x.count} (${((100 * x.count) / stageTotal).toFixed(0)}%)`,
        color: x.code === "PG_OUTDOOR_SCENE" ? "var(--ax-0)" : "var(--ax-2)",
      })),
      { ariaLabel: "Stage 0 usability breakdown" }
    );

    renderHorizontalBarChart(
      els.chartFeatures,
      (data.top_features || []).map((f) => ({
        label: f.code,
        value: f.count,
        valueText: String(f.count),
        color: featureAxisColor(f.code),
      })),
      { labelWidth: 80, ariaLabel: "Top 15 Layer 1 features", emptyText: "No Layer 1 features coded yet." }
    );

    renderDailyBarChart(els.chartDaily, data.daily_activity || []);
  } catch (err) {
    if (seq !== refreshSeq) return;
    if (err.status === 401) showLoginView("Admin session expired. Sign in again to continue.");
    else showAdminBanner(err.message, "err");
  }
}

async function handleUploadCampaign(e) {
  e.preventDefault();
  showAdminBanner("");
  const name = els.campaignNameInput.value.trim();
  const files = els.campaignFilesInput.files;
  if (!name || !files || files.length === 0) {
    showAdminBanner("Provide a campaign name and at least one image or ZIP archive.", "err");
    return;
  }

  const fd = new FormData();
  fd.append("name", name);
  fd.append("allow_overlap", String(document.getElementById("allowOverlap").checked));
  fd.append("description", els.campaignDescInput.value.trim());
  fd.append("batch_size", els.campaignBatchSize.value || "200");
  fd.append("irr_count", els.campaignIrrCount.value || "0");
  fd.append("lease_ttl_hours", els.campaignLeaseTtl.value || "72");
  for (const f of files) fd.append("files", f);
  if (els.campaignTaxonomyInput.files && els.campaignTaxonomyInput.files[0]) {
    fd.append("taxonomy_file", els.campaignTaxonomyInput.files[0]);
  }

  els.uploadSubmitBtn.disabled = true;
  els.uploadSubmitBtn.textContent = "Uploading...";
  try {
    const data = await fetchJson("/api/admin/campaigns", { method: "POST", body: fd });
    const skipNote = data.skipped_count > 0 ? ` (${data.skipped_count} unsupported files skipped)` : "";
    showAdminBanner(
      `Created campaign "${data.campaign.name}" with ${data.campaign.image_count.toLocaleString()} verified images${skipNote}.`,
      "ok"
    );
    els.uploadCampaignForm.reset();
    els.uploadSelectionHint.textContent = DEFAULT_UPLOAD_HINT;
    await refreshDashboard();
  } catch (err) {
    if (err.status === 401) showLoginView("Admin session expired. Sign in again to continue.");
    else showAdminBanner(err.message, "err");
  } finally {
    els.uploadSubmitBtn.disabled = false;
    els.uploadSubmitBtn.textContent = "Create campaign";
  }
}

async function handleLogin(e) {
  e.preventDefault();
  els.loginError.hidden = true;
  const token = els.adminTokenInput.value.trim();
  if (!token) return;
  els.loginSubmitBtn.disabled = true;
  try {
    await fetchJson("/api/admin/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    });
    els.adminTokenInput.value = "";
    showDashboardView();
    await refreshDashboard();
  } catch (err) {
    els.loginError.textContent = err.message;
    els.loginError.hidden = false;
  } finally {
    els.loginSubmitBtn.disabled = false;
  }
}

async function handleDemoExportClick(e) {
  const link = e.target.closest(
    'a[data-export-href], a[href^="/api/admin/export/"], a[href^="/api/admin/backup/"]'
  );
  if (!link) return;
  if (e.type === "auxclick" && e.button !== 1) return;
  e.preventDefault();
  const href = link.dataset.exportHref || link.getAttribute("href") || "";
  if (href.startsWith("/api/admin/export/parquet") || href.startsWith("/api/admin/backup/")) {
    showAdminBanner(
      "Parquet export and SQLite hot backups run on the self-hosted Python server. Use Export JSON or Audit log (NDJSON) in this browser preview.",
      "ok"
    );
    return;
  }
  try {
    const mod = await import("./demo_admin.js");
    const dl = await mod.buildDemoExportFile(href);
    const blob = new Blob([dl.content], { type: dl.mime });
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = blobUrl;
    a.download = dl.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000);
    showAdminBanner(`Downloaded ${dl.filename} from browser preview store.`, "ok");
  } catch (err) {
    showAdminBanner(err.message || "Export failed.", "err");
  }
}

async function init() {
  initThemeControls();
  document.getElementById("includeDrafts").addEventListener("change", syncExportLinks);
  if (isDemoMode()) {
    const pill = els.adminAppView?.querySelector(".brand-group .version-pill");
    const loginLead = els.adminLoginView?.querySelector(".entry-lead");
    const backupLink = document.getElementById("backupSqliteLink");
    if (pill) pill.textContent = "Browser Preview";
    if (loginLead) {
      loginLead.textContent = "Browser preview mode — enter any value (for example, demo) to open the dashboard.";
    }
    if (backupLink) {
      backupLink.dataset.exportHref = backupLink.getAttribute("href") || "/api/admin/backup/sqlite";
      backupLink.href = "#";
    }
    els.adminAppView?.addEventListener("click", (e) => void handleDemoExportClick(e));
    els.adminAppView?.addEventListener("auxclick", (e) => void handleDemoExportClick(e));
  }
  els.adminLoginForm.addEventListener("submit", handleLogin);
  els.logoutBtn.addEventListener("click", async () => {
    try {
      await fetchJson("/api/admin/logout", { method: "POST" });
    } catch (err) {
      showAdminBanner(err.message, "err");
    }
    showLoginView();
  });
  els.refreshStatsBtn.addEventListener("click", refreshDashboard);
  els.campaignFilter.addEventListener("change", () => {
    syncExportLinks();
    refreshDashboard();
  });
  els.uploadCampaignForm.addEventListener("submit", handleUploadCampaign);
  els.campaignFilesInput.addEventListener("change", () => {
    const fl = els.campaignFilesInput.files;
    if (!fl || fl.length === 0) {
      els.uploadSelectionHint.textContent = DEFAULT_UPLOAD_HINT;
      return;
    }
    let totalBytes = 0;
    for (const f of fl) totalBytes += f.size;
    els.uploadSelectionHint.textContent = `Selected ${fl.length.toLocaleString()} file(s), ${(totalBytes / (1024 * 1024)).toFixed(1)} MB total.`;
  });

  try {
    const me = await fetchJson("/api/admin/me");
    if (me.authenticated) {
      showDashboardView();
      await refreshDashboard();
      return;
    }
  } catch (err) {
    els.loginError.textContent = err.message;
    els.loginError.hidden = false;
  }
  showLoginView();
}

init();
