// In-browser admin dashboard mock API and client-side JSON/NDJSON exports for static preview mode.

import {
  computeCampaignCoverage,
  httpError,
  loadDemoBundle,
  loadDemoStore,
  saveDemoStore,
} from "./demo_store.js";

const MAX_ELAPSED_STAT_MS = 600_000;

function elapsedStatsSeconds(msList) {
  if (!msList.length) return { median: 0, mean: 0, p90: 0 };
  const sorted = [...msList].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  const med = sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  const mean = sorted.reduce((acc, v) => acc + v, 0) / sorted.length;
  const p90Idx = Math.min(sorted.length - 1, Math.max(0, Math.round(0.9 * (sorted.length - 1))));
  return {
    median: Number((med / 1000).toFixed(1)),
    mean: Number((mean / 1000).toFixed(1)),
    p90: Number((sorted[p90Idx] / 1000).toFixed(1)),
  };
}

function collectRows(store, bundle, campaignFilter, includeDrafts = false) {
  const byId = new Map(bundle.demo_images.map((im) => [im.image_id, im]));
  const rows = [];
  for (const sess of Object.values(store.sessions)) {
    if (sess.admin_deleted) continue;
    if (campaignFilter && sess.campaign_id !== campaignFilter) continue;
    const answers = Object.values(sess.annotations || {});
    if (includeDrafts) answers.push(...Object.values(sess.drafts || {}));
    for (const ann of answers) {
      const meta = byId.get(ann.image_id);
      rows.push({
        image_id: ann.image_id,
        blind_id: ann.blind_id,
        image_seq: meta?.seq || 0,
        batch: meta?.batch || 1,
        campaign_id: sess.campaign_id,
        campaign_name: store.campaigns[sess.campaign_id]?.name || sess.campaign_id,
        session_id: sess.session_id,
        attempt_no: sess.attempt_no,
        labeler_key: sess.labeler_key,
        labeler_name: sess.labeler_name,
        status: ann.status,
        stage0_usability: ann.stage0_usability,
        stage0_viewpoint: ann.stage0_viewpoint,
        labels: ann.labels,
        dominant_code: ann.dominant_code,
        dominant_tie: Boolean(ann.dominant_tie),
        taxonomy_version: bundle.taxonomy.version,
        layer1_code_count: Object.keys(ann.labels).filter((code) =>
          !bundle.taxonomy_rules.exclusive_fallback_codes.includes(code)).length,
        flagged_uncertain: ann.flagged_uncertain,
        unmapped_feature: ann.unmapped_feature,
        historic_or_archival_photo: ann.historic_or_archival_photo,
        notes: ann.notes,
        elapsed_ms: ann.elapsed_ms,
        revision: ann.revision,
        created_at: ann.created_at,
        updated_at: ann.updated_at,
      });
    }
  }
  return rows;
}

function buildLabelersSummary(store, totalImages, campaignFilter) {
  const byKey = new Map();
  for (const sess of Object.values(store.sessions)) {
    if (sess.admin_deleted) continue;
    if (campaignFilter && sess.campaign_id !== campaignFilter) continue;
    let entry = byKey.get(sess.labeler_key);
    if (!entry) {
      entry = {
        labeler_key: sess.labeler_key,
        labeler_name: sess.labeler_name,
        labels_saved: 0,
        draft_count: 0,
        unique_images: new Set(),
        assigned: new Set(),
        unfinished: new Set(),
        unfinished_sessions: new Set(),
        attempts: new Set(),
        elapsed_ms: [],
        last_saved_at: null,
        last_activity_at: sess.last_activity_at,
      };
      byKey.set(sess.labeler_key, entry);
    }
    entry.attempts.add(`${sess.campaign_id}:${sess.attempt_no}`);
    entry.draft_count += Object.keys(sess.drafts || {}).length;
    if (sess.last_activity_at > (entry.last_activity_at || "")) {
      entry.last_activity_at = sess.last_activity_at;
    }
    const doneIds = new Set();
    for (const ann of Object.values(sess.annotations || {})) {
      if (ann?.status !== "submitted") continue;
      doneIds.add(ann.image_id);
      entry.labels_saved += 1;
      entry.unique_images.add(ann.image_id);
      if (ann.elapsed_ms > 0 && ann.elapsed_ms <= MAX_ELAPSED_STAT_MS) {
        entry.elapsed_ms.push(ann.elapsed_ms);
      }
      if (ann.updated_at > (entry.last_saved_at || "")) entry.last_saved_at = ann.updated_at;
    }
    for (const iid of sess.assigned_ids || []) {
      entry.assigned.add(`${sess.session_id}:${iid}`);
      if (!doneIds.has(iid)) {
        entry.unfinished.add(`${sess.session_id}:${iid}`);
        entry.unfinished_sessions.add(sess.session_id);
      }
    }
  }
  return [...byKey.values()]
    .map((e) => {
      const stats = elapsedStatsSeconds(e.elapsed_ms);
      return {
        labeler_key: e.labeler_key,
        labeler_name: e.labeler_name,
        labels_saved: e.labels_saved,
        draft_count: e.draft_count,
        unique_images: e.unique_images.size,
        assigned_images: e.assigned.size,
        unfinished_images: e.unfinished.size,
        unfinished_sessions: e.unfinished_sessions.size,
        completion_pct: Math.min(100, Number((100 * e.labels_saved / Math.max(1, e.assigned.size)).toFixed(1))),
        campaign_coverage_pct: Math.min(100, Number(((100 * e.unique_images.size) / Math.max(totalImages, 1)).toFixed(1))),
        attempts: e.attempts.size,
        median_sec: stats.median,
        mean_sec: stats.mean,
        p90_sec: stats.p90,
        last_saved_at: e.last_saved_at,
        last_activity_at: e.last_activity_at,
      };
    })
    .sort((a, b) => b.labels_saved - a.labels_saved || b.assigned_images - a.assigned_images);
}

function aggregateDemoRows(rows, bundle) {
  const stage0Map = new Map();
  const featureMap = new Map();
  const dailyMap = new Map();
  const elapsed = [];
  let flagged = 0;

  for (const r of rows) {
    if (r.stage0_usability) {
      stage0Map.set(r.stage0_usability, (stage0Map.get(r.stage0_usability) || 0) + 1);
    }
    for (const code of Object.keys(r.labels || {})) {
      if (bundle.taxonomy_rules.exclusive_fallback_codes.includes(code)) continue;
      featureMap.set(code, (featureMap.get(code) || 0) + 1);
    }
    const day = (r.updated_at || "").slice(0, 10);
    if (day) dailyMap.set(day, (dailyMap.get(day) || 0) + 1);
    if (r.elapsed_ms > 0 && r.elapsed_ms <= MAX_ELAPSED_STAT_MS) elapsed.push(r.elapsed_ms);
    if (r.flagged_uncertain) flagged += 1;
  }
  return { stage0Map, featureMap, dailyMap, elapsed, flagged };
}

function buildAdminStats(store, bundle, campaignFilter) {
  const allCampaigns = Object.values(store.campaigns).map((c) => {
    const cov = computeCampaignCoverage(store, bundle, c.id);
    const cRows = collectRows(store, bundle, c.id);
    const raters = new Set(
      Object.values(store.sessions)
        .filter((s) => s.campaign_id === c.id && !s.admin_deleted)
        .map((s) => s.labeler_key)
    );
    return {
      ...c,
      image_count: cov.total_images,
      ...cov,
      label_count: cRows.length,
      labeler_count: raters.size,
      reclaimable_stale_leases: 0,
    };
  });
  const scopedCampaigns = campaignFilter
    ? allCampaigns.filter((c) => c.id === campaignFilter)
    : allCampaigns;
  const rows = collectRows(store, bundle, campaignFilter);
  const events = campaignFilter
    ? store.events.filter((e) => e.campaign_id === campaignFilter)
    : store.events;

  const { stage0Map, featureMap, dailyMap, elapsed, flagged } = aggregateDemoRows(rows, bundle);
  const totalImages = scopedCampaigns.reduce((acc, c) => acc + c.image_count, 0);
  const covered = scopedCampaigns.reduce((acc, c) => acc + c.covered_images, 0);
  const untouched = scopedCampaigns.reduce((acc, c) => acc + c.untouched_images, 0);
  const leased = scopedCampaigns.reduce((acc, c) => acc + c.leased_in_progress, 0);
  const doubleCoded = scopedCampaigns.reduce((acc, c) => acc + c.double_coded_images, 0);
  const labelers = buildLabelersSummary(store, totalImages, campaignFilter);
  const globalElapsed = elapsedStatsSeconds(elapsed);

  return {
    summary: {
      total_labels: rows.length,
      total_events: events.length,
      total_images: totalImages,
      unique_labeled_images: covered,
      coverage_pct: totalImages > 0 ? Number(((100 * covered) / totalImages).toFixed(1)) : 0,
      untouched_images: untouched,
      leased_in_progress: leased,
      double_coded_images: doubleCoded,
      irr_target_images: 0,
      irr_completed_images: 0,
      anchor_target_images: 0,
      anchor_ratings_done: 0,
      unique_labelers: labelers.length,
      campaign_count: allCampaigns.length,
      median_sec_per_image: globalElapsed.median,
      mean_sec_per_image: globalElapsed.mean,
      p90_sec_per_image: globalElapsed.p90,
      flagged_uncertain: flagged,
      backup_count: 0,
      latest_backup: "Browser preview (localStorage)",
      backup_every_n_saves: 25,
    },
    campaigns: allCampaigns,
    labelers,
    stage0_distribution: [...stage0Map.entries()]
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count),
    top_features: [...featureMap.entries()]
      .map(([code, count]) => ({ code, count }))
      .sort((a, b) => b.count - a.count)
      .slice(0, 15),
    daily_activity: [...dailyMap.entries()]
      .map(([date, count]) => ({ date, count }))
      .sort((a, b) => a.date.localeCompare(b.date))
      .slice(-30),
  };
}

export async function buildDemoExportFile(href) {
  const bundle = await loadDemoBundle();
  const store = loadDemoStore(bundle);
  const [pathname, qs = ""] = href.split("?");
  const params = new URLSearchParams(qs);
  const cid = params.get("campaign_id") || "";
  const evs = cid ? store.events.filter((e) => e.campaign_id === cid) : store.events;
  if (pathname.endsWith("/events.ndjson")) {
    return {
      filename: cid ? `${cid}-demo-events.ndjson` : "rural-eu-demo-events.ndjson",
      mime: "application/x-ndjson",
      content: evs.map((e) => JSON.stringify(e)).join("\n") + (evs.length ? "\n" : ""),
    };
  }
  const includeDrafts = params.get("include_drafts") === "true";
  const rows = collectRows(store, bundle, cid || null, includeDrafts);
  const campaigns = Object.values(store.campaigns)
    .filter((c) => !cid || c.id === cid)
    .map((c) => ({ ...c, image_count: bundle.demo_images.length }));
  return {
    filename: cid ? `${cid}-demo-annotations.json` : "rural-eu-demo-annotations.json",
    mime: "application/json",
    content: JSON.stringify(
      {
        schema_version: "1.1",
        scope: includeDrafts ? "all" : "submitted",
        event_watermark: store.next_event_id - 1,
        exported_at: new Date().toISOString(),
        campaign_filter: cid || null,
        campaigns,
        annotation_count: rows.length,
        event_count: evs.length,
        annotations: rows,
      },
      null,
      2
    ),
  };
}

function parseBody(options) {
  if (!options?.body || typeof options.body !== "string") return {};
  try {
    return JSON.parse(options.body);
  } catch {
    throw httpError(400, "Invalid JSON request body.");
  }
}

export function handleDemoAdminRequest(pathname, queryString, method, options, bundle, store) {
  if (pathname === "/api/admin/me" && method === "GET") {
    return { authenticated: Boolean(store.admin_authenticated) };
  }
  if (pathname === "/api/admin/login" && method === "POST") {
    store.admin_authenticated = true;
    saveDemoStore(store);
    return { ok: true };
  }
  if (pathname === "/api/admin/logout" && method === "POST") {
    store.admin_authenticated = false;
    saveDemoStore(store);
    return { ok: true };
  }
  if (!store.admin_authenticated) throw httpError(401, "Admin session expired.");

  const params = new URLSearchParams(queryString);
  if (pathname === "/api/admin/stats" && method === "GET") {
    return buildAdminStats(store, bundle, params.get("campaign_id") || null);
  }
  if (pathname === "/api/admin/campaigns" && method === "POST") {
    throw httpError(
      400,
      "Campaign uploads require the self-hosted Python + SQLite server. This browser preview showcases the 10-image sample campaign."
    );
  }
  if (pathname === "/api/admin/labelers/release-unfinished" && method === "POST") {
    const body = parseBody(options);
    let released = 0;
    let completed = 0;
    let affected = 0;
    for (const sess of Object.values(store.sessions)) {
      if (sess.labeler_key !== body.labeler_key) continue;
      if (body.campaign_id && sess.campaign_id !== body.campaign_id) continue;
      const done = new Set(
        Object.values(sess.annotations || {})
          .filter((a) => a?.status === "submitted")
          .map((a) => a.image_id)
      );
      const before = (sess.assigned_ids || []).length;
      sess.assigned_ids = (sess.assigned_ids || []).filter((id) => done.has(id));
      completed += done.size;
      if (before > sess.assigned_ids.length) {
        released += before - sess.assigned_ids.length;
        affected += 1;
      }
    }
    saveDemoStore(store);
    return { ok: true, released_count: released, completed_count: completed, affected_sessions: affected };
  }
  if (pathname === "/api/admin/labelers/delete-labels" && method === "POST") {
    const body = parseBody(options);
    const key = String(body.labeler_key || "").trim().toLowerCase();
    const now = new Date().toISOString();
    let deletedAnnotations = 0;
    let deletedDrafts = 0;
    let releasedAssignments = 0;
    let affectedSessions = 0;
    let deleteEvents = 0;
    for (const sess of Object.values(store.sessions)) {
      if (sess.labeler_key !== key) continue;
      if (body.campaign_id && sess.campaign_id !== body.campaign_id) continue;
      const annMap = sess.annotations || {};
      const draftMap = sess.drafts || {};
      const imageIds = new Set([...Object.keys(annMap), ...Object.keys(draftMap)]);
      let touched = false;
      for (const iid of imageIds) {
        const hadAnn = Object.prototype.hasOwnProperty.call(annMap, iid);
        const hadDraft = Object.prototype.hasOwnProperty.call(draftMap, iid);
        const prevRev = Math.max(annMap[iid]?.revision || 0, draftMap[iid]?.revision || 0);
        store.events.push({
          event_id: store.next_event_id++,
          client_request_id: `demo-delete-${store.next_event_id}`,
          campaign_id: sess.campaign_id,
          session_id: sess.session_id,
          attempt_no: sess.attempt_no,
          labeler_key: sess.labeler_key,
          labeler_name: sess.labeler_name,
          image_id: iid,
          blind_id: annMap[iid]?.blind_id || draftMap[iid]?.blind_id || iid.slice(0, 12),
          action: "delete",
          revision: prevRev + 1,
          payload: { deleted_by: "admin", deleted_draft: hadDraft, deleted_submitted: hadAnn },
          created_at: now,
        });
        deleteEvents += 1;
        if (hadAnn) deletedAnnotations += 1;
        if (hadDraft) deletedDrafts += 1;
        touched = true;
      }
      sess.annotations = {};
      sess.drafts = {};
      const assignedBefore = (sess.assigned_ids || []).length;
      if (assignedBefore > 0) {
        releasedAssignments += assignedBefore;
        sess.assigned_ids = [];
        touched = true;
      }
      if (touched) {
        sess.admin_deleted = true;
        affectedSessions += 1;
      }
    }
    saveDemoStore(store);
    return {
      ok: true,
      labeler_key: key,
      campaign_id: body.campaign_id || null,
      deleted_annotations: deletedAnnotations,
      deleted_drafts: deletedDrafts,
      released_assignments: releasedAssignments,
      affected_sessions: affectedSessions,
      delete_events: deleteEvents,
    };
  }
  const staleMatch = pathname.match(/^\/api\/admin\/campaigns\/([^/]+)\/release-stale$/);
  if (staleMatch && method === "POST") {
    const cid = decodeURIComponent(staleMatch[1]);
    const camp = store.campaigns[cid];
    if (!camp) throw httpError(404, "Campaign not found.");
    return { ok: true, released_count: 0, affected_sessions: 0, lease_ttl_hours: camp.lease_ttl_hours || 72 };
  }
  const patchMatch = pathname.match(/^\/api\/admin\/campaigns\/([^/]+)$/);
  if (patchMatch && method === "PATCH") {
    const cid = decodeURIComponent(patchMatch[1]);
    const camp = store.campaigns[cid];
    if (!camp) throw httpError(404, "Campaign not found.");
    const body = parseBody(options);
    if (typeof body.is_active === "boolean") camp.is_active = body.is_active;
    saveDemoStore(store);
    return {
      ok: true,
      campaign_id: camp.id,
      is_active: camp.is_active,
      lease_ttl_hours: camp.lease_ttl_hours,
      default_batch_size: camp.default_batch_size,
    };
  }
  throw httpError(404, `Demo admin route not implemented: ${method} ${pathname}`);
}
