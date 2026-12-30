// In-browser mock labeler API for static GitHub Pages showcase (zero backend required).
// Dynamically imported only when <meta name="labeler-demo-mode" content="true"> is present.

import {
  computeCampaignCoverage,
  httpError,
  loadDemoBundle,
  loadDemoStore,
  makeHexId,
  normalizeLabelerName,
  nowIso,
  saveDemoStore,
} from "./demo_store.js";
import { countSubmittedInSession, handleSaveAnnotation } from "./demo_annotations.js";
import { resolveAssetUrl, storageGet, storageRemove, storageSet } from "./theme.js";

function getDemoImageMap(bundle) {
  const byId = new Map();
  for (const im of bundle.demo_images) byId.set(im.image_id, im);
  return byId;
}

function formatDemoQueueImages(bundle, assignedIds) {
  const byId = getDemoImageMap(bundle);
  const out = [];
  assignedIds.forEach((iid, idx) => {
    const im = byId.get(iid);
    if (!im) return;
    out.push({
      image_id: im.image_id,
      seq: im.seq,
      slot_order: idx + 1,
      blind_id: im.blind_id,
      batch: im.batch || 1,
      license_info: "Open-license archive (source, author, and location blinded during coding)",
      url: resolveAssetUrl(im.url),
    });
  });
  return out;
}

function allocateForSession(bundle, sess, count, allRemaining) {
  const already = new Set(sess.assigned_ids || []);
  const remaining = bundle.demo_images.filter((im) => !already.has(im.image_id));
  const want = allRemaining
    ? remaining.length
    : Math.min(remaining.length, Math.max(0, Number(count) || 0));
  const picked = remaining.slice(0, want).map((im) => im.image_id);
  sess.assigned_ids = [...(sess.assigned_ids || []), ...picked];
  sess.last_activity_at = nowIso();
  return {
    allocated_count: picked.length,
    total_assigned: sess.assigned_ids.length,
    remaining_available: Math.max(0, bundle.demo_images.length - sess.assigned_ids.length),
    allocated_image_ids: picked,
  };
}

function listLabelerSessions(store, campaignId, labelerKey) {
  return Object.values(store.sessions)
    .filter((s) => s.campaign_id === campaignId && s.labeler_key === labelerKey)
    .sort((a, b) => b.attempt_no - a.attempt_no);
}

function summarizeSession(sess) {
  const submitted = Object.values(sess.annotations || {}).filter((a) => a?.status === "submitted");
  const lastSaved = submitted.map((a) => a.updated_at).filter(Boolean).sort().at(-1) || null;
  const assignedCount = (sess.assigned_ids || []).length;
  const submittedIds = new Set(submitted.map((a) => a.image_id));
  const unfinished = (sess.assigned_ids || []).filter((id) => !submittedIds.has(id)).length;
  return {
    session_id: sess.session_id,
    campaign_id: sess.campaign_id,
    labeler_name: sess.labeler_name,
    attempt_no: sess.attempt_no,
    started_at: sess.started_at,
    last_activity_at: sess.last_activity_at,
    labeled_count: submitted.length,
    draft_count: Object.keys(sess.drafts || {}).length,
    assigned_count: assignedCount,
    unfinished_count: unfinished,
    last_saved_at: lastSaved,
  };
}

function handleLookup(store, bundle, body) {
  const camp = store.campaigns[body.campaign_id];
  if (!camp) throw httpError(404, `Unknown campaign: ${body.campaign_id}`);
  if (!camp.is_active) throw httpError(403, "This campaign is archived.");
  const { key, display } = normalizeLabelerName(body.labeler_name);
  const sessions = listLabelerSessions(store, camp.id, key)
    .filter((s) => !s.admin_deleted)
    .map(summarizeSession);
  const resumable = sessions.filter((s) => s.labeled_count > 0 || s.draft_count > 0);
  const coverage = computeCampaignCoverage(store, bundle, camp.id);
  return {
    campaign_id: camp.id,
    campaign_name: camp.name,
    total_images: coverage.total_images,
    default_batch_size: camp.default_batch_size,
    labeler_key: key,
    labeler_name: display,
    has_previous_labels: resumable.length > 0,
    latest_session: sessions[0] || null,
    sessions,
  };
}

function resumeExistingSession(store, bundle, ctx) {
  const { camp, key, existing, body, targetCount } = ctx;
  const chosen =
    (body.session_id && existing.find((s) => s.session_id === body.session_id)) ||
    existing[0];
  if (body.session_id && chosen.session_id !== body.session_id) throw httpError(404, "Unknown attempt.");
  chosen.assigned_ids = [...new Set([...chosen.assigned_ids, ...Object.keys(chosen.drafts || {})])];
  let allocation = null;
  if ((chosen.assigned_ids || []).length === 0) {
    allocation = allocateForSession(bundle, chosen, targetCount, Boolean(body.all_remaining));
  } else if (countSubmittedInSession(chosen) === 0 && !Object.keys(chosen.drafts || {}).length && (body.requested_count || body.all_remaining)) {
    if (targetCount < chosen.assigned_ids.length) {
      chosen.assigned_ids = chosen.assigned_ids.slice(0, targetCount);
    } else if (targetCount > chosen.assigned_ids.length) {
      allocation = allocateForSession(
        bundle,
        chosen,
        targetCount - chosen.assigned_ids.length,
        Boolean(body.all_remaining)
      );
    }
  }
  const now = nowIso();
  chosen.last_activity_at = now;
  saveDemoStore(store);
  return {
    session: {
      session_id: chosen.session_id,
      campaign_id: camp.id,
      labeler_key: key,
      labeler_name: chosen.labeler_name,
      attempt_no: chosen.attempt_no,
      started_at: chosen.started_at,
      last_activity_at: now,
      resumed: true,
      assigned_count: chosen.assigned_ids.length,
      allocation,
    },
  };
}

function handleStartSession(store, bundle, body) {
  const camp = store.campaigns[body.campaign_id];
  if (!camp) throw httpError(404, `Unknown campaign: ${body.campaign_id}`);
  if (!camp.is_active) throw httpError(403, "This campaign is archived.");
  const { key, display } = normalizeLabelerName(body.labeler_name);
  const mode = body.mode === "fresh" ? "fresh" : "continue";
  const totalImages = bundle.demo_images.length;
  const targetCount = body.all_remaining
    ? totalImages
    : Math.min(totalImages, Math.max(1, Number(body.requested_count) || camp.default_batch_size));
  const existing = listLabelerSessions(store, camp.id, key);
  const activeExisting = existing.filter((s) => !s.admin_deleted);
  if (mode === "continue" && activeExisting.length > 0) {
    return resumeExistingSession(store, bundle, {
      camp,
      key,
      existing: activeExisting,
      body,
      targetCount,
    });
  }
  if (mode === "continue" && body.session_id) {
    throw httpError(404, "Unknown attempt.");
  }

  for (const prior of existing) {
    const doneIds = new Set(
      Object.values(prior.annotations || {})
        .filter((a) => a?.status === "submitted")
        .map((a) => a.image_id)
    );
    prior.assigned_ids = (prior.assigned_ids || []).filter((id) => doneIds.has(id));
  }
  const now = nowIso();
  const attemptNo = existing.length > 0 ? existing[0].attempt_no + 1 : 1;
  const sid = makeHexId();
  const created = {
    session_id: sid,
    campaign_id: camp.id,
    labeler_key: key,
    labeler_name: display,
    attempt_no: attemptNo,
    started_at: now,
    last_activity_at: now,
    assigned_ids: [],
    annotations: {},
  };
  const allocation = allocateForSession(bundle, created, targetCount, Boolean(body.all_remaining));
  store.sessions[sid] = created;
  saveDemoStore(store);
  return {
    session: {
      session_id: sid,
      campaign_id: camp.id,
      labeler_key: key,
      labeler_name: display,
      attempt_no: attemptNo,
      started_at: now,
      last_activity_at: now,
      resumed: false,
      assigned_count: created.assigned_ids.length,
      allocation,
    },
  };
}

function handleWorkspace(store, bundle, sid) {
  const sess = store.sessions[sid];
  if (!sess || sess.admin_deleted) throw httpError(404, "Session not found.");
  const camp = store.campaigns[sess.campaign_id];
  if (!camp) throw httpError(404, "Campaign not found.");
  if (!camp.is_active) throw httpError(403, "This campaign is archived.");
  const images = formatDemoQueueImages(bundle, sess.assigned_ids || []);
  const saved = sess.annotations || {};
  const coverage = computeCampaignCoverage(store, bundle, camp.id);
  let firstUnlabeled = Math.max(0, images.length - 1);
  for (let i = 0; i < images.length; i += 1) {
    if (saved[images[i].image_id]?.status !== "submitted") {
      firstUnlabeled = i;
      break;
    }
  }
  return {
    session: {
      session_id: sess.session_id,
      campaign_id: sess.campaign_id,
      labeler_name: sess.labeler_name,
      attempt_no: sess.attempt_no,
      started_at: sess.started_at,
      last_activity_at: sess.last_activity_at,
    },
    campaign: {
      id: camp.id,
      name: camp.name,
      description: camp.description,
      image_count: coverage.total_images,
      assigned_count: images.length,
      remaining_unassigned_for_session: Math.max(0, coverage.total_images - images.length),
      default_batch_size: camp.default_batch_size,
      lease_ttl_hours: camp.lease_ttl_hours,
    },
    taxonomy: bundle.taxonomy,
    taxonomy_rules: bundle.taxonomy_rules,
    exemplars: bundle.exemplars,
    images,
    annotations: { ...saved },
    drafts: { ...sess.drafts },
    first_unlabeled_index: firstUnlabeled,
  };
}

function parseJsonBody(options) {
  if (!options?.body) return {};
  if (typeof options.body !== "string") return {};
  try {
    return JSON.parse(options.body);
  } catch {
    throw httpError(400, "Invalid JSON request body.");
  }
}

function handleSessionSubroute(store, bundle, method, match, body) {
  const sid = decodeURIComponent(match[1]);
  const action = match[2];
  if (action === "workspace" && method === "GET") return handleWorkspace(store, bundle, sid);
  const sess = store.sessions[sid];
  if (!sess || sess.admin_deleted) throw httpError(404, "Session not found.");
  const camp = store.campaigns[sess.campaign_id];
  if (!camp?.is_active) throw httpError(403, "This campaign is archived.");
  const coverage = computeCampaignCoverage(store, bundle, camp.id);

  if (action === "queue-status" && method === "GET") {
    const labeledCount = countSubmittedInSession(sess);
    const assignedCount = (sess.assigned_ids || []).length;
    return {
      assigned_count: assignedCount,
      labeled_count: labeledCount,
      unfinished_count: Math.max(0, assignedCount - labeledCount),
      campaign_total: coverage.total_images,
      remaining_unassigned_for_session: Math.max(0, coverage.total_images - assignedCount),
      };
  }
  if (action === "allocate" && method === "POST") {
    if (!body.all_remaining && (!Number.isInteger(body.count) || body.count < 1)) {
      throw httpError(400, "Specify a positive count or set all_remaining=true.");
    }
    const allocation = allocateForSession(bundle, sess, body.count, Boolean(body.all_remaining));
    saveDemoStore(store);
    return {
      ok: true,
      allocation,
      remaining_unassigned_for_session: bundle.demo_images.length - sess.assigned_ids.length,
      images: formatDemoQueueImages(bundle, sess.assigned_ids),
    };
  }
  if (action === "release-unfinished" && method === "POST") {
    const doneIds = new Set(
      Object.values(sess.annotations || {})
        .filter((a) => a?.status === "submitted")
        .map((a) => a.image_id)
    );
    const prevLen = (sess.assigned_ids || []).length;
    sess.assigned_ids = (sess.assigned_ids || []).filter((id) => doneIds.has(id));
    sess.last_activity_at = nowIso();
    saveDemoStore(store);
    return {
      ok: true,
      campaign_id: camp.id,
      released_count: prevLen - sess.assigned_ids.length,
      completed_count: doneIds.size,
      remaining_unassigned_for_session: bundle.demo_images.length - sess.assigned_ids.length,
      images: formatDemoQueueImages(bundle, sess.assigned_ids),
    };
  }
  throw httpError(404, `Unknown demo session route: ${action}`);
}

const grantKey = "rl_demo_grant";

async function demoLogin(bundle, body, register) {
  const { key } = normalizeLabelerName(body.labeler_name);
  if (Array.from(body.password || "").length < 4) throw httpError(400, "Use at least four characters.");
  if (!window.crypto?.subtle) {
    throw httpError(500, "Secure context (HTTPS or localhost) is required for browser preview sign-in.");
  }
  const name = "user:" + key;
  const prior = loadDemoStore(bundle).passwords?.[name];
  const salt = prior?.salt || makeHexId();
  const encode = (value) => new TextEncoder().encode(value);
  const secret = await crypto.subtle.importKey("raw", encode(body.password), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits({
    name: "PBKDF2", salt: encode(salt), iterations: 600000, hash: "SHA-256",
  }, secret, 256);
  const hash = btoa(String.fromCharCode(...new Uint8Array(bits)));
  const store = loadDemoStore(bundle);
  const current = store.passwords?.[name];
  if (current && current.hash !== hash) throw httpError(401, "Incorrect password for this name.");
  if (!register) return handleLookup(store, bundle, body);
  store.passwords ||= {};
  store.passwords[name] = { salt, hash };
  const result = handleStartSession(store, bundle, body);
  if (!storageSet("session", grantKey, result.session.session_id)) throw httpError(507, "Session storage unavailable.");
  return result;
}

function checkDemoSession(sid) {
  if (!sid || storageGet("session", grantKey) !== sid) throw httpError(401, "Sign in again.");
}

export async function handleDemoRequest(url, options = {}) {
  const bundle = await loadDemoBundle();
  const store = loadDemoStore(bundle);
  const method = String(options.method || "GET").toUpperCase();
  const [pathname, queryString = ""] = url.split("?");

  if (pathname.startsWith("/api/admin/")) {
    const adminMod = await import("./demo_admin.js");
    return adminMod.handleDemoAdminRequest(pathname, queryString, method, options, bundle, store);
  }
  if (pathname === "/api/health" && method === "GET") {
    return { status: "ok", campaigns: Object.keys(store.campaigns).length };
  }
  if (pathname === "/api/campaigns" && method === "GET") {
    const campaigns = Object.values(store.campaigns)
      .filter((c) => c.is_active)
      .map((c) => ({
        id: c.id, name: c.name, default_batch_size: c.default_batch_size,
        image_count: bundle.demo_images.length,
      }));
    return {
      campaigns,
      invite_code_required: false,
      allow_self_registration: true,
    };
  }
  if (pathname === "/api/tutorial" && method === "GET") {
    return {
      mode: "tutorial",
      taxonomy: bundle.taxonomy,
      taxonomy_rules: bundle.taxonomy_rules,
      exemplars: bundle.exemplars,
      items: bundle.tutorial_items.map((it) => ({ ...it, url: resolveAssetUrl(it.url) })),
    };
  }
  if (pathname === "/api/sessions/lookup" && method === "POST") {
    return demoLogin(bundle, parseJsonBody(options), false);
  }
  if (pathname === "/api/sessions/start" && method === "POST") {
    return demoLogin(bundle, parseJsonBody(options), true);
  }
  if (pathname === "/api/sessions/logout" && method === "POST") {
    storageRemove("session", grantKey);
    return { ok: true };
  }
  if (pathname === "/api/annotations" && method === "POST") {
    const body = parseJsonBody(options);
    checkDemoSession(body.session_id);
    return { ...handleSaveAnnotation(store, bundle, body), session_id: body.session_id };
  }
  const sessMatch = pathname.match(
    /^\/api\/sessions\/([^/]+)\/(workspace|queue-status|allocate|release-unfinished)$/
  );
  if (sessMatch) {
    checkDemoSession(sessMatch[1]);
    return handleSessionSubroute(store, bundle, method, sessMatch, parseJsonBody(options));
  }
  throw httpError(404, `Demo route not implemented: ${method} ${pathname}`);
}
