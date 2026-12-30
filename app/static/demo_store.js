// Multi-tab synced browser store, coverage analytics, and taxonomy payload validation for demo mode.

import { storageSet } from "./theme.js";

export const DEMO_STORE_KEY = "rl_demo_store_v1";
const LABELER_NAME_RE = /^[\p{L}\p{N}_ .\-@'()]{1,64}$/u;
const UNCLEAR_SUBTYPES = new Set(["type_unclear", "role_unclear"]);
const BOOLEAN_FLAGS = [
  "dominant_tie",
  "flagged_uncertain",
  "unmapped_feature",
  "historic_or_archival_photo",
];

let bundlePromise = null;
let memoryStore = null;
let lastPersistedRaw = null;
let storageSyncBound = false;

export function nowIso() {
  return new Date().toISOString().replace(/\.\d{3}Z$/, "+00:00");
}

export function makeHexId() {
  const bytes = new Uint8Array(16);
  if (window.crypto?.getRandomValues) {
    window.crypto.getRandomValues(bytes);
  } else {
    for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
  }
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

export function httpError(status, detail) {
  const err = new Error(detail);
  err.status = status;
  err.data = { detail };
  return err;
}

export function normalizeLabelerName(raw) {
  const display = String(raw || "").normalize("NFC").trim().replace(/\s+/g, " ");
  if (!display || display.length > 64 || !LABELER_NAME_RE.test(display)) {
    throw httpError(
      400,
      "Name must be 1 to 64 characters using letters, numbers, spaces, dots, hyphens, or underscores."
    );
  }
  return { key: display.toLowerCase(), display };
}

export async function loadDemoBundle() {
  if (!bundlePromise) {
    const bundleUrl = new URL("../demo-bundle.json", import.meta.url).href;
    bundlePromise = fetch(bundleUrl)
      .then(async (resp) => {
        if (!resp.ok) throw httpError(500, "Could not load demo-bundle.json.");
        return resp.json();
      })
      .catch((err) => {
        bundlePromise = null;
        throw err;
      });
  }
  return bundlePromise;
}

function createInitialStore(bundle) {
  const camp = bundle.campaign;
  const seed = bundle.seed || null;
  const store = {
    version: 1,
    admin_authenticated: true,
    next_event_id: 1,
    campaigns: {
      [camp.id]: {
        id: camp.id,
        name: camp.name,
        description: camp.description,
        is_active: true,
        default_batch_size: camp.default_batch_size || 10,
        lease_ttl_hours: camp.lease_ttl_hours || 72,
      },
    },
    sessions: {},
    events: [],
  };
  if (seed?.session && Array.isArray(seed.annotations)) {
    const sid = seed.session.session_id;
    const annMap = {};
    for (const ann of seed.annotations) {
      annMap[ann.image_id] = ann;
      store.events.push({
        event_id: store.next_event_id++,
        client_request_id: `seed-${ann.image_id}`,
        campaign_id: camp.id,
        session_id: sid,
        attempt_no: 1,
        labeler_key: seed.session.labeler_key,
        labeler_name: seed.session.labeler_name,
        image_id: ann.image_id,
        blind_id: ann.blind_id,
        action: "create",
        revision: 1,
        payload: {
          status: ann.status,
          stage0_usability: ann.stage0_usability,
          stage0_viewpoint: ann.stage0_viewpoint,
          labels: ann.labels,
          dominant_code: ann.dominant_code,
          dominant_tie: ann.dominant_tie,
          flagged_uncertain: ann.flagged_uncertain,
          unmapped_feature: ann.unmapped_feature,
          historic_or_archival_photo: ann.historic_or_archival_photo,
          notes: ann.notes,
          elapsed_ms: ann.elapsed_ms,
        },
        created_at: ann.updated_at,
      });
    }
    store.sessions[sid] = {
      ...seed.session,
      assigned_ids: seed.annotations.map((a) => a.image_id),
      annotations: annMap,
    };
  }
  return store;
}

function bindStorageSync() {
  if (storageSyncBound) return;
  storageSyncBound = true;
  window.addEventListener("storage", (e) => {
    if (e.key === DEMO_STORE_KEY) {
      memoryStore = null;
      lastPersistedRaw = null;
    }
  });
}

function parseStoredSnapshot(raw) {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && parsed.version === 1 && parsed.campaigns && parsed.sessions && Array.isArray(parsed.events) && Number.isInteger(parsed.next_event_id)) return parsed;
  } catch {
    return null;
  }
  return null;
}

function recoverSnapshot(raw) {
  if (!document.getElementById("recoverDemo")) {
    const dialog = document.createElement("dialog");
    dialog.id = "recoverDemo";
    dialog.textContent = "The preview data could not be read. Save the original before resetting. ";
    const download = document.createElement("a");
    download.download = "preview-recovery.json";
    download.href = URL.createObjectURL(new Blob([raw]));
    download.textContent = "Download original";
    const reset = document.createElement("button");
    reset.textContent = "Reset preview";
    reset.onclick = () => {
      if (!confirm("Permanently discard the unreadable preview data?")) return;
      if (localStorage.getItem(DEMO_STORE_KEY) === raw) localStorage.removeItem(DEMO_STORE_KEY);
      window.location.reload();
    };
    dialog.append(download, reset);
    document.body.append(dialog);
    dialog.showModal();
  }
  throw httpError(409, "Unreadable preview. Original data preserved.");
}

export function loadDemoStore(bundle) {
  bindStorageSync();
  const raw = localStorage.getItem(DEMO_STORE_KEY);
  if (raw !== null && raw !== lastPersistedRaw) {
    const parsed = parseStoredSnapshot(raw);
    if (!parsed) return recoverSnapshot(raw);
    if (parsed) {
      for (const session of Object.values(parsed.sessions)) {
        session.drafts ||= {};
        for (const [imageId, answer] of Object.entries(session.annotations)) {
          if (answer.status !== "draft") continue;
          session.drafts[imageId] = answer;
          delete session.annotations[imageId];
          const prior = parsed.events.findLast((event) => event.session_id === session.session_id &&
            event.image_id === imageId && event.payload.status === "submitted");
          if (prior) {
            session.annotations[imageId] = { ...answer, ...prior.payload, updated_at: prior.created_at,
              revision: prior.revision, client_request_id: prior.client_request_id };
          }
        }
      }
      memoryStore = parsed;
      lastPersistedRaw = raw;
      return memoryStore;
    }
  }
  if (memoryStore) return memoryStore;
  memoryStore = createInitialStore(bundle);
  saveDemoStore(memoryStore);
  return memoryStore;
}

export function saveDemoStore(store) {
  if (localStorage.getItem(DEMO_STORE_KEY) !== lastPersistedRaw) {
    memoryStore = null;
    lastPersistedRaw = null;
    throw httpError(409, "Preview changed in another tab. Reload before continuing.");
  }
  memoryStore = store;
  const serialized = JSON.stringify(store);
  if (storageSet("local", DEMO_STORE_KEY, serialized)) {
    lastPersistedRaw = serialized;
  } else {
    memoryStore = null;
    lastPersistedRaw = null;
    throw httpError(507, "Browser storage is unavailable or full.");
  }
}

export function computeCampaignCoverage(store, bundle, campaignId) {
  const totalImages = bundle.demo_images.length;
  const labeledByImg = new Map();
  const leasedImgs = new Set();
  for (const sess of Object.values(store.sessions)) {
    if (sess.campaign_id !== campaignId) continue;
    for (const iid of sess.assigned_ids || []) {
      const ann = sess.annotations?.[iid];
      if (ann?.status === "submitted") {
        const raters = labeledByImg.get(iid) || new Set();
        raters.add(sess.labeler_key);
        labeledByImg.set(iid, raters);
      } else {
        leasedImgs.add(iid);
      }
    }
    for (const [iid, ann] of Object.entries(sess.annotations || {})) {
      if (ann?.status === "submitted") {
        const raters = labeledByImg.get(iid) || new Set();
        raters.add(sess.labeler_key);
        labeledByImg.set(iid, raters);
      }
    }
  }
  const covered = labeledByImg.size;
  const doubleCoded = [...labeledByImg.values()].filter((s) => s.size >= 2).length;
  const leasedOnly = [...leasedImgs].filter((iid) => !labeledByImg.has(iid)).length;
  return {
    total_images: totalImages,
    covered_images: covered,
    untouched_images: Math.max(0, totalImages - covered - leasedOnly),
    leased_in_progress: leasedOnly,
    double_coded_images: doubleCoded,
    irr_target_images: 0,
    irr_completed_images: 0,
    coverage_pct: totalImages > 0 ? Number(((100 * covered) / totalImages).toFixed(1)) : 0,
  };
}

function buildTaxonomyLookup(bundle) {
  const validUsability = new Set(
    (bundle.taxonomy?.stage_0_photo_gate?.scene_usability?.options || []).map((o) => o.code)
  );
  const validViewpoint = new Set(
    (bundle.taxonomy?.stage_0_photo_gate?.viewpoint?.options || []).map((o) => o.code)
  );
  const labelMap = new Map();
  for (const ax of bundle.taxonomy?.axes || []) {
    for (const lbl of ax.labels || []) {
      labelMap.set(lbl.code, {
        label: lbl.label || lbl.code,
        subtypes: new Set(lbl.subtypes || []),
      });
    }
  }
  return { validUsability, validViewpoint, labelMap, rules: bundle.taxonomy_rules || {} };
}

function validateDemoLabels(rawLabels, usability, isDraft, lookup) {
  const { labelMap, rules } = lookup;
  const allowedList = rules.restricted_gates?.[usability];
  const allowedSubset = Array.isArray(allowedList) ? new Set(allowedList) : null;
  const requiredSubs = new Set(rules.required_subtype_parents || []);
  const exclusiveSubs = new Set(rules.exclusive_subtypes_parents || []);
  const exclusiveFallbacks = new Set(rules.exclusive_fallback_codes || []);
  const cleaned = {};

  for (const [rawCode, val] of Object.entries(rawLabels || {})) {
    const code = String(rawCode).trim();
    const meta = labelMap.get(code);
    if (!meta) throw httpError(400, `Unknown taxonomy code: ${code}`);
    const name = `${meta.label} (${code})`;
    if (allowedSubset && !allowedSubset.has(code)) {
      throw httpError(400, `${name} is locked for this Stage 0 scene gate.`);
    }
    if (!val || typeof val !== "object" || Array.isArray(val)) {
      throw httpError(400, `Invalid label entry for ${name}.`);
    }
    const rawCert = val.certainty === undefined ? "clear" : val.certainty;
    if (typeof rawCert !== "string" || !["clear", "probable"].includes(rawCert.trim())) {
      throw httpError(400, `Invalid certainty for ${name}.`);
    }
    const cert = rawCert.trim();
    const rawSubs = val.subtypes === undefined || val.subtypes === null ? [] : val.subtypes;
    if (!Array.isArray(rawSubs) || rawSubs.some((s) => typeof s !== "string" || !s.trim())) {
      throw httpError(400, `Invalid subtypes list for ${name}.`);
    }
    const normalizedSubs = [...new Set(rawSubs.map((s) => s.trim()))].sort();
    const unknownSubs = normalizedSubs.filter((s) => !meta.subtypes.has(s));
    if (unknownSubs.length > 0) {
      throw httpError(400, `Unknown subtype(s) for ${name}: ${unknownSubs.join(", ")}.`);
    }
    const subtypes = normalizedSubs;
    if (!isDraft && requiredSubs.has(code) && subtypes.length === 0) {
      throw httpError(400, `${name} requires selecting at least one subtype.`);
    }
    if (!isDraft && subtypes.some((s) => UNCLEAR_SUBTYPES.has(s)) && subtypes.length > 1) {
      throw httpError(400, `${name}: select the unclear subtype alone or choose specific subtypes.`);
    }
    if (!isDraft && exclusiveSubs.has(code) && subtypes.length > 1) {
      throw httpError(400, `${name}: select at most one subtype.`);
    }
    cleaned[code] = { certainty: cert, subtypes };
  }

  if (!isDraft) {
    for (const [grpName, grpCodes] of Object.entries(rules.exclusive_groups || {})) {
      const chosen = grpCodes.filter((c) => c in cleaned);
      if (chosen.length > 1) {
        throw httpError(400, `Mutually exclusive group '${grpName}': select only one.`);
      }
    }
    if (Object.keys(cleaned).length > 1) {
      for (const fb of exclusiveFallbacks) {
        if (fb in cleaned) {
          throw httpError(400, `${fb} must be selected alone.`);
        }
      }
    }
  }
  return cleaned;
}

export function validateDemoAnnotationPayload(body, bundle) {
  const lookup = buildTaxonomyLookup(bundle);
  const { validUsability, validViewpoint, rules } = lookup;
  const rawStatus = body.status === undefined || body.status === null || body.status === "" ? "submitted" : String(body.status).trim().toLowerCase();
  if (rawStatus !== "draft" && rawStatus !== "submitted") {
    throw httpError(400, "Annotation status must be 'draft' or 'submitted'.");
  }
  const status = rawStatus;
  const isDraft = status === "draft";
  for (const flag of BOOLEAN_FLAGS) {
    if (body[flag] !== undefined && typeof body[flag] !== "boolean") {
      throw httpError(400, `Field '${flag}' must be a boolean.`);
    }
  }
  if (body.labels !== undefined && body.labels !== null && (typeof body.labels !== "object" || Array.isArray(body.labels))) {
    throw httpError(400, "Labels must be a JSON object.");
  }
  const usability = String(body.stage0_usability || "").trim();
  if (usability && !validUsability.has(usability)) {
    throw httpError(400, `Invalid stage0_usability: ${usability}`);
  }
  if (!isDraft && !usability) {
    throw httpError(400, "stage0_usability is required to submit.");
  }

  const nonOutdoor = new Set(rules.non_outdoor_gates || []);
  const reqLayer1 = new Set(rules.requires_layer1_gates || []);
  const vpOptional = new Set(rules.viewpoint_optional_gates || []);

  let viewpoint = body.stage0_viewpoint ? String(body.stage0_viewpoint).trim() : null;
  if (viewpoint && !validViewpoint.has(viewpoint)) {
    throw httpError(400, `Invalid stage0_viewpoint: ${viewpoint}`);
  }
  if (nonOutdoor.has(usability)) {
    if (!isDraft && body.labels && Object.keys(body.labels).length > 0) {
      throw httpError(400, "Layer 1 features cannot be submitted for non-outdoor frames.");
    }
    if (!isDraft && body.dominant_code) {
      throw httpError(400, "Dominant feature is not allowed for non-outdoor frames.");
    }
    return {
      status,
      stage0_usability: usability,
      stage0_viewpoint: null,
      labels: {},
      dominant_code: null,
      dominant_tie: false,
      flagged_uncertain: Boolean(body.flagged_uncertain),
      unmapped_feature: Boolean(body.unmapped_feature),
      historic_or_archival_photo: Boolean(body.historic_or_archival_photo),
      notes: String(body.notes || "").trim().slice(0, 600),
      elapsed_ms: Math.max(0, Math.min(3_600_000, Number(body.elapsed_ms) || 0)),
    };
  }
  if (!isDraft && !vpOptional.has(usability) && !viewpoint) {
    throw httpError(400, "stage0_viewpoint is required for outdoor scenes.");
  }
  const labels = validateDemoLabels(body.labels, usability, isDraft, lookup);
  if (!isDraft && reqLayer1.has(usability) && Object.keys(labels).length === 0) {
    throw httpError(400, "Select at least one visible feature before submitting.");
  }
  let dominant = body.dominant_code ? String(body.dominant_code).trim() : null;
  if ((rules.exclusive_fallback_codes || []).includes(dominant)) dominant = null;
  if (dominant && !(dominant in labels)) {
    if (!isDraft) throw httpError(400, "dominant_code must be one of the selected features.");
    dominant = null;
  }
  const multiple = Object.keys(labels).length > 1;
  const tie = Boolean(body.dominant_tie && multiple);
  if ((tie && dominant) || (!isDraft && multiple && !dominant && !tie)) {
    throw httpError(400, "Choose one dominant feature or indicate a tie.");
  }
  return {
    status,
    dominant_tie: tie,
    stage0_usability: usability,
    stage0_viewpoint: viewpoint,
    labels,
    dominant_code: dominant,
    flagged_uncertain: Boolean(body.flagged_uncertain),
    unmapped_feature: Boolean(body.unmapped_feature),
    historic_or_archival_photo: Boolean(body.historic_or_archival_photo),
    notes: String(body.notes || "").trim().slice(0, 600),
    elapsed_ms: Math.max(0, Math.min(3_600_000, Number(body.elapsed_ms) || 0)),
  };
}
