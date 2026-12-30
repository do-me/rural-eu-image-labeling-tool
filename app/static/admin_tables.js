// Admin dashboard tables for campaigns and labeler allocation management

function buildCampaignRow(c, handlers) {
  const tr = document.createElement("tr");
  const nameTd = document.createElement("td");
  const strong = document.createElement("strong");
  strong.textContent = c.name;
  const sub = document.createElement("div");
  sub.className = "field-hint";
  sub.textContent = `${c.id} (batch ${c.default_batch_size || 200}, lease ${c.lease_ttl_hours || 72}h)`;
  if (c.allow_overlap) sub.textContent += `, ${c.extra_assignments} extra overlap assignments`;
  nameTd.append(strong, sub);

  const covTd = document.createElement("td");
  const covMain = document.createElement("div");
  const covered = c.covered_images ?? 0;
  const pct = (c.coverage_pct ?? 0).toFixed(1);
  covMain.textContent = `${covered.toLocaleString()} / ${c.image_count.toLocaleString()} (${pct}%)`;
  const covSub = document.createElement("div");
  covSub.className = "field-hint";
  const irrPart = c.irr_target_images > 0 ? `, IRR ${c.irr_completed_images}/${c.irr_target_images}` : "";
  const anchorPart =
    c.anchor_target_images > 0
      ? `, anchors ${c.anchor_ratings_done ?? 0} ratings/${c.anchor_target_images}`
      : "";
  covSub.textContent =
    `${(c.untouched_images ?? 0).toLocaleString()} untouched, ` +
    `${(c.leased_in_progress ?? 0).toLocaleString()} leased${irrPart}${anchorPart}`;
  covTd.append(covMain, covSub);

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
  jsonA.dataset.baseHref = jsonA.getAttribute("href");
  jsonA.textContent = "JSON";

  const pqA = document.createElement("a");
  pqA.className = "btn btn-sm btn-secondary";
  pqA.href = `/api/admin/export/parquet?campaign_id=${encodeURIComponent(c.id)}`;
  pqA.dataset.baseHref = pqA.getAttribute("href");
  pqA.textContent = "Parquet";

  const staleCount = c.reclaimable_stale_leases ?? c.stale_leased_images ?? 0;
  const staleBtn = document.createElement("button");
  staleBtn.type = "button";
  staleBtn.className = "btn btn-sm btn-secondary";
  staleBtn.textContent = staleCount > 0 ? `Release stale (${staleCount})` : "Release stale";
  staleBtn.addEventListener("click", () => handlers.onReleaseStale(c.id, staleBtn));

  const toggleBtn = document.createElement("button");
  toggleBtn.type = "button";
  toggleBtn.className = "btn btn-sm btn-ghost";
  toggleBtn.textContent = c.is_active ? "Archive" : "Activate";
  toggleBtn.addEventListener("click", () => handlers.onToggleActive(c.id, !c.is_active, toggleBtn));

  wrap.append(jsonA, pqA, staleBtn, toggleBtn);
  actTd.appendChild(wrap);
  tr.append(nameTd, covTd, lblTd, ratTd, statusTd, actTd);
  return tr;
}

export function renderCampaignsTable(tbody, campaigns, handlers) {
  tbody.textContent = "";
  if (campaigns.length === 0) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 6;
    td.className = "empty-note";
    td.textContent = "No campaigns uploaded yet.";
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }
  for (const c of campaigns) tbody.appendChild(buildCampaignRow(c, handlers));
}

export function renderLabelersTable(tbody, labelers, handlers) {
  const onReleaseSession =
    typeof handlers === "function" ? handlers : handlers?.onReleaseSession;
  const onDeleteLabels =
    typeof handlers === "function" ? null : handlers?.onDeleteLabels;
  tbody.textContent = "";
  if (labelers.length === 0) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = 8;
    td.className = "empty-note";
    td.textContent = "No labeler sessions yet.";
    tr.appendChild(td);
    tbody.appendChild(tr);
    return;
  }

  for (const r of labelers) {
    const tr = document.createElement("tr");
    const lastTs = r.last_saved_at || r.last_activity_at || "";
    const cells = [
      `${r.labeler_name}${r.attempts > 1 ? ` (${r.attempts} attempts)` : ""}`,
      (r.assigned_images ?? 0).toLocaleString(),
      `${r.labels_saved.toLocaleString()} (${r.completion_pct.toFixed(1)}%)`,
      `${r.campaign_coverage_pct.toFixed(1)}%`,
      (r.unfinished_images ?? 0).toLocaleString(),
      `${r.median_sec.toFixed(1)} s`,
      lastTs ? lastTs.replace("T", " ").replace("+00:00", "") : "-",
    ];
    for (let i = 0; i < cells.length; i += 1) {
      const td = document.createElement("td");
      td.textContent = cells[i];
      if (i === 5 && r.mean_sec != null && r.p90_sec != null) {
        td.title = `Mean: ${Number(r.mean_sec).toFixed(1)} s | P90: ${Number(r.p90_sec).toFixed(1)} s`;
      }
      tr.appendChild(td);
    }

    const actTd = document.createElement("td");
    const wrap = document.createElement("div");
    wrap.className = "table-actions";
    if (r.unfinished_images > 0 && r.labeler_key && onReleaseSession) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn btn-sm btn-secondary";
      btn.textContent = "Release unfinished";
      btn.addEventListener("click", () => onReleaseSession(r, btn));
      wrap.appendChild(btn);
    }
    const hasRemovable =
      r.labels_saved > 0 ||
      (r.draft_count ?? 0) > 0 ||
      (r.assigned_images ?? 0) > 0 ||
      (r.unfinished_images ?? 0) > 0;
    if (hasRemovable && r.labeler_key && onDeleteLabels) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "btn btn-sm btn-ghost";
      delBtn.textContent = "Delete labels";
      delBtn.addEventListener("click", () => onDeleteLabels(r, delBtn));
      wrap.appendChild(delBtn);
    }
    if (wrap.childElementCount > 0) {
      actTd.appendChild(wrap);
    } else {
      actTd.textContent = "-";
      actTd.className = "field-hint";
    }
    tr.appendChild(actTd);
    tbody.appendChild(tr);
  }
}
