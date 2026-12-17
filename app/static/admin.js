// Admin dashboard client with live SVG graphs, exports, and campaign upload

import { featureAxisColor, renderDailyBarChart, renderHorizontalBarChart } from "/static/charts.js";
import { STAGE0_LABELS, fetchJson, initThemeControls } from "/static/theme.js";

const DEFAULT_UPLOAD_HINT =
  "Select multiple JPG/PNG/WEBP files or a .zip archive. Original filenames are preserved.";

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
  els.exportJsonLink.href = `/api/admin/export/json${q}`;
  els.exportParquetLink.href = `/api/admin/export/parquet${q}`;
  els.exportEventsLink.href = `/api/admin/export/events.ndjson${q}`;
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

function renderCampaignsTable(campaigns) {
  els.campaignsTableBody.textContent = "";
  if (campaigns.length === 0) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "empty-note";
    td.textContent = "No campaigns uploaded yet.";
    tr.appendChild(td);
    els.campaignsTableBody.appendChild(tr);
    return;
  }

  for (const c of campaigns) {
    const tr = document.createElement("tr");
    const nameTd = document.createElement("td");
    const strong = document.createElement("strong");
    strong.textContent = c.name;
    const sub = document.createElement("div");
    sub.className = "field-hint";
    sub.textContent = c.id;
    nameTd.append(strong, sub);

    const imgTd = document.createElement("td");
    imgTd.textContent = c.image_count.toLocaleString();
    const lblTd = document.createElement("td");
    lblTd.textContent = c.label_count.toLocaleString();
    const ratTd = document.createElement("td");
    ratTd.textContent = c.labeler_count.toLocaleString();

    const statusTd = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `badge ${c.is_active ? "badge-ok" : "badge-muted"}`;
    badge.textContent = c.is_active ? "Active" : "Archived";
    statusTd.appendChild(badge);

    const actTd = document.createElement("td");
    const wrap = document.createElement("div");
    wrap.className = "table-actions";

    const jsonA = document.createElement("a");
    jsonA.className = "btn btn-sm btn-secondary";
    jsonA.href = `/api/admin/export/json?campaign_id=${encodeURIComponent(c.id)}`;
    jsonA.textContent = "JSON";

    const pqA = document.createElement("a");
    pqA.className = "btn btn-sm btn-secondary";
    pqA.href = `/api/admin/export/parquet?campaign_id=${encodeURIComponent(c.id)}`;
    pqA.textContent = "Parquet";

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "btn btn-sm btn-ghost";
    toggleBtn.textContent = c.is_active ? "Archive" : "Activate";
    toggleBtn.addEventListener("click", () => toggleCampaignStatus(c.id, !c.is_active));

    wrap.append(jsonA, pqA, toggleBtn);
    actTd.appendChild(wrap);
    tr.append(nameTd, imgTd, lblTd, ratTd, statusTd, actTd);
    els.campaignsTableBody.appendChild(tr);
  }
}

function renderLabelersTable(labelers) {
  els.labelersTableBody.textContent = "";
  if (labelers.length === 0) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "empty-note";
    td.textContent = "No labels saved yet.";
    tr.appendChild(td);
    els.labelersTableBody.appendChild(tr);
    return;
  }

  for (const r of labelers) {
    const tr = document.createElement("tr");
    const cells = [
      r.labeler_name,
      r.labels_saved.toLocaleString(),
      `${r.unique_images.toLocaleString()} (${r.completion_pct.toFixed(1)}%)`,
      String(r.attempts),
      `${r.median_sec.toFixed(1)} s`,
      r.last_saved_at ? r.last_saved_at.replace("T", " ").replace("+00:00", "") : "-",
    ];
    for (const text of cells) {
      const td = document.createElement("td");
      td.textContent = text;
      tr.appendChild(td);
    }
    els.labelersTableBody.appendChild(tr);
  }
}

async function toggleCampaignStatus(campaignId, isActive) {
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
  }
}

async function refreshDashboard() {
  const cid = els.campaignFilter.value;
  const q = cid ? `?campaign_id=${encodeURIComponent(cid)}` : "";
  try {
    const data = await fetchJson(`/api/admin/stats${q}`);
    const s = data.summary;

    els.kpiTotalLabels.textContent = s.total_labels.toLocaleString();
    els.kpiTotalEvents.textContent = `${s.total_events.toLocaleString()} immutable ${s.total_events === 1 ? "event" : "events"}`;
    els.kpiCoveredImages.textContent = `${s.unique_labeled_images.toLocaleString()} / ${s.total_images.toLocaleString()}`;
    els.kpiDoubleCoded.textContent = `${s.double_coded_images.toLocaleString()} double-coded`;
    els.kpiLabelers.textContent = s.unique_labelers.toLocaleString();
    els.kpiCampaigns.textContent = `${s.campaign_count} ${s.campaign_count === 1 ? "campaign" : "campaigns"}`;
    els.kpiMedianSec.textContent = `${s.median_sec_per_image.toFixed(1)} s`;
    els.kpiFlagged.textContent = `${s.flagged_uncertain.toLocaleString()} flagged borderline`;
    els.kpiBackups.textContent = String(s.backup_count);
    els.kpiLatestBackup.textContent = s.latest_backup || `Auto every ${s.backup_every_n_saves} saves`;

    populateCampaignFilter(data.campaigns || [], cid);
    renderCampaignsTable(data.campaigns || []);
    renderLabelersTable(data.labelers || []);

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
  fd.append("description", els.campaignDescInput.value.trim());
  fd.append("batch_size", els.campaignBatchSize.value || "200");
  for (const f of files) fd.append("files", f);
  if (els.campaignTaxonomyInput.files && els.campaignTaxonomyInput.files[0]) {
    fd.append("taxonomy_file", els.campaignTaxonomyInput.files[0]);
  }

  els.uploadSubmitBtn.disabled = true;
  els.uploadSubmitBtn.textContent = "Uploading...";
  try {
    const data = await fetchJson("/api/admin/campaigns", { method: "POST", body: fd });
    const skipNote = data.skipped_count > 0 ? ` (${data.skipped_count} non-image files skipped)` : "";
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

async function init() {
  initThemeControls();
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
