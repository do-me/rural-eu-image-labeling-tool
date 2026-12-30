import { httpError, makeHexId, nowIso, saveDemoStore, validateDemoAnnotationPayload } from "./demo_store.js";

function canonicalJson(value) {
  if (Array.isArray(value)) return `[${value.map(canonicalJson).join(",")}]`;
  if (value && typeof value === "object") {
    return `{${Object.keys(value).sort().map((k) => `${JSON.stringify(k)}:${canonicalJson(value[k])}`).join(",")}}`;
  }
  return JSON.stringify(value);
}

export function countSubmittedInSession(sess) {
  return Object.values(sess.annotations || {}).filter((a) => a?.status === "submitted").length;
}

export function handleSaveAnnotation(store, bundle, body) {
  const sess = store.sessions[body.session_id];
  if (!sess) throw httpError(404, "Unknown labeling session.");
  const camp = store.campaigns[sess.campaign_id];
  if (!camp?.is_active) throw httpError(403, "This campaign is archived.");
  if (sess.admin_deleted) {
    throw httpError(
      409,
      "This session was cleared by an administrator. Sign in again to start a new session."
    );
  }
  const img = bundle.demo_images.find((item) => item.image_id === body.image_id);
  if (!img) throw httpError(404, "Image not found.");

  const cleaned = validateDemoAnnotationPayload(body, bundle);
  const reqId = String(body.client_request_id || "").trim() || makeHexId();
  if (!sess.assigned_ids.includes(img.image_id)) throw httpError(404, "Image outside this queue.");
  sess.drafts ||= {};
  const confirmed = sess.annotations[img.image_id];
  const prev = sess.drafts[img.image_id] || confirmed;
  const revision = prev?.revision || 0;
  const base = body.base_revision || 0;
  const priorEv = store.events.find((ev) => ev.client_request_id === reqId);
  if (priorEv) {
    if (priorEv.session_id !== sess.session_id || priorEv.image_id !== img.image_id ||
        priorEv.revision !== base + 1 || priorEv.revision !== revision ||
        canonicalJson(priorEv.payload) !== canonicalJson(cleaned)) {
      throw httpError(409, "client_request_id already used for a different session or image.");
    }
    return {
      ok: true,
      saved: prev,
      total_saved: countSubmittedInSession(sess),
      event_id: priorEv.event_id,
      deduplicated: true,
    };
  }

  if (base !== revision) throw httpError(409, "A newer revision exists.");
  const now = nowIso();
  const action =
    cleaned.status === "draft" ? "draft" : confirmed ? "update" : "create";
  const saved = {
    image_id: img.image_id,
    blind_id: img.blind_id,
    ...cleaned,
    client_request_id: reqId,
    revision: (prev?.revision || 0) + 1,
    created_at: cleaned.status === "draft" ? now : (confirmed?.created_at || now),
    updated_at: now,
  };

  if (cleaned.status === "draft") {
    sess.drafts[img.image_id] = saved;
  } else {
    if (confirmed) saved.elapsed_ms = confirmed.elapsed_ms;
    sess.annotations[img.image_id] = saved;
    delete sess.drafts[img.image_id];
  }
  sess.last_activity_at = now;
  const eventId = store.next_event_id++;
  store.events.push({
    event_id: eventId,
    client_request_id: reqId,
    campaign_id: sess.campaign_id,
    session_id: sess.session_id,
    attempt_no: sess.attempt_no,
    labeler_key: sess.labeler_key,
    labeler_name: sess.labeler_name,
    image_id: img.image_id,
    blind_id: img.blind_id,
    action,
    revision: saved.revision,
    payload: cleaned,
    created_at: now,
  });
  saveDemoStore(store);
  return {
    ok: true,
    saved,
    total_saved: countSubmittedInSession(sess),
    event_id: eventId,
    deduplicated: false,
  };
}
