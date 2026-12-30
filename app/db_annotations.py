"""Annotation upsert, event ledger insertion, and idempotency lookup helpers."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app import db_leases
from app.db_schema import RequestIdConflictError, build_event_payload, row_to_annotation


def read_draft(row: sqlite3.Row) -> dict[str, Any]:
    return {
        **json.loads(row["payload_json"]),
        "image_id": row["image_id"],
        "revision": row["revision"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def store_draft(conn, keys, payload, revision, created, now):
    sid, iid = keys
    conn.execute(
        "INSERT INTO annotation_drafts VALUES (?,?,?,?,?,?) "
        "ON CONFLICT(session_id,image_id) DO UPDATE SET payload_json=excluded.payload_json, "
        "revision=excluded.revision,updated_at=excluded.updated_at",
        (sid, iid, json.dumps(payload, ensure_ascii=False), revision, created, now),
    )


def migrate_drafts(conn: sqlite3.Connection) -> None:
    for row in conn.execute(
        "SELECT * FROM annotations WHERE status='draft'"
    ).fetchall():
        sid, iid = row["session_id"], row["image_id"]
        store_draft(
            conn,
            (sid, iid),
            build_event_payload(row_to_annotation(row)),
            row["revision"],
            row["created_at"],
            row["updated_at"],
        )
        previous = conn.execute(
            "SELECT * FROM annotation_events WHERE session_id=? AND image_id=? AND action IN ('create','update') "
            "AND revision<? ORDER BY revision DESC LIMIT 1",
            (sid, iid, row["revision"]),
        ).fetchone()
        conn.execute(
            "DELETE FROM annotations WHERE session_id=? AND image_id=?", (sid, iid)
        )
        if not previous:
            conn.execute(
                "INSERT OR IGNORE INTO session_assignments (session_id,campaign_id,image_id,slot_order,assigned_at) "
                "SELECT ?,campaign_id,id,seq,? FROM campaign_images WHERE id=?",
                (sid, row["updated_at"], iid),
            )
        if previous:
            sess = conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
            img = conn.execute(
                "SELECT * FROM campaign_images WHERE id=?", (iid,)
            ).fetchone()
            payload = json.loads(previous["payload_json"])
            payload["dominant_tie"] = len(payload["labels"]) > 1 and not payload.get(
                "dominant_code"
            )
            _upsert_annotation_row(
                conn,
                sess,
                img,
                payload,
                (previous["revision"], row["created_at"], previous["created_at"]),
            )
            db_leases.mark_assignment_completed_in_tx(
                conn, sid, sess["campaign_id"], iid, previous["created_at"]
            )


def check_write(conn, req_id, sid, iid, cleaned, base_revision):
    keys = (sid, iid)
    current = conn.execute(
        "SELECT * FROM annotations WHERE session_id=? AND image_id=?", keys
    ).fetchone()
    draft = conn.execute(
        "SELECT * FROM annotation_drafts WHERE session_id=? AND image_id=?", keys
    ).fetchone()
    revision = max((row["revision"] for row in (draft, current) if row), default=0)
    latest_ev = conn.execute(
        "SELECT revision, action FROM annotation_events WHERE session_id=? AND image_id=? "
        "ORDER BY revision DESC LIMIT 1",
        keys,
    ).fetchone()
    recorded = int(latest_ev["revision"]) if latest_ev is not None else None
    deleted_latest = latest_ev is not None and latest_ev["action"] == "delete"
    if deleted_latest:
        if draft is not None or current is not None:
            raise RequestIdConflictError(
                "Inconsistent revision history. Contact the administrator."
            )
        raise RequestIdConflictError(
            "This session's labels were cleared by an administrator. Sign in again to start a new session."
        )
    if (recorded is not None and revision != recorded) or (
        draft and current and draft["revision"] <= current["revision"]
    ):
        raise RequestIdConflictError(
            "Inconsistent revision history. Contact the administrator."
        )
    event = conn.execute(
        "SELECT * FROM annotation_events WHERE client_request_id=?", (req_id,)
    ).fetchone()
    if event:
        if (
            (event["session_id"], event["image_id"]) != keys
            or event["revision"] != base_revision + 1
            or json.loads(event["payload_json"]) != build_event_payload(cleaned)
        ):
            raise RequestIdConflictError(
                "This request ID belongs to another operation."
            )
        if revision != event["revision"]:
            raise RequestIdConflictError(
                "This save already succeeded, but a newer revision exists."
            )
        saved = read_draft(draft) if draft else row_to_annotation(current)
        return {
            "saved": saved,
            "event_id": event["event_id"],
            "deduplicated": True,
            "total_saved": count_saved(conn, sid),
        }
    if base_revision != revision:
        raise RequestIdConflictError(
            "A newer revision exists. Review the server version before saving."
        )
    return None


def count_saved(conn, sid):
    return conn.execute(
        "SELECT COUNT(*) FROM annotations WHERE session_id=? AND status='submitted'",
        (sid,),
    ).fetchone()[0]


def _upsert_annotation_row(
    conn: sqlite3.Connection,
    sess: sqlite3.Row,
    img: sqlite3.Row,
    cleaned: dict[str, Any],
    rev_meta: tuple[int, str, str],
) -> None:
    revision, created_at, now = rev_meta
    labels_str = json.dumps(cleaned["labels"], ensure_ascii=False, sort_keys=True)
    conn.execute(
        """
        INSERT INTO annotations (
            session_id, campaign_id, image_id, blind_id, batch, labeler_key, labeler_name,
            attempt_no, stage0_usability, stage0_viewpoint, labels_json, dominant_code, dominant_tie,
            flagged_uncertain, unmapped_feature, historic_or_archival_photo, status, notes,
            elapsed_ms, revision, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id, image_id) DO UPDATE SET
            stage0_usability = excluded.stage0_usability, stage0_viewpoint = excluded.stage0_viewpoint,
            labels_json = excluded.labels_json, dominant_code = excluded.dominant_code, dominant_tie=excluded.dominant_tie,
            flagged_uncertain = excluded.flagged_uncertain, unmapped_feature = excluded.unmapped_feature,
            historic_or_archival_photo = excluded.historic_or_archival_photo,
            status = excluded.status, notes = excluded.notes,
            elapsed_ms = annotations.elapsed_ms, revision = excluded.revision, updated_at = excluded.updated_at
        """,
        (
            sess["id"],
            sess["campaign_id"],
            img["id"],
            img["blind_id"],
            int(img["batch"]),
            sess["labeler_key"],
            sess["labeler_name"],
            int(sess["attempt_no"]),
            cleaned["stage0_usability"],
            cleaned["stage0_viewpoint"],
            labels_str,
            cleaned["dominant_code"],
            int(cleaned.get("dominant_tie", False)),
            1 if cleaned["flagged_uncertain"] else 0,
            1 if cleaned.get("unmapped_feature") else 0,
            1 if cleaned.get("historic_or_archival_photo") else 0,
            str(cleaned.get("status", "submitted")),
            cleaned["notes"],
            int(cleaned["elapsed_ms"]),
            revision,
            created_at,
            now,
        ),
    )


def write_annotation_records(
    conn: sqlite3.Connection,
    sess: sqlite3.Row,
    img: sqlite3.Row,
    cleaned: dict[str, Any],
    req_id: str,
    base_revision: int,
) -> tuple[dict[str, Any], int, int, dict[str, Any]]:
    from app.db_schema import utc_now_iso

    now = utc_now_iso()
    existing = conn.execute(
        "SELECT revision, created_at, status FROM annotations WHERE session_id = ? AND image_id = ?",
        (sess["id"], img["id"]),
    ).fetchone()
    ann_status = str(cleaned.get("status", "submitted"))
    action = (
        "draft"
        if ann_status == "draft"
        else (
            "update"
            if existing is not None and existing["status"] == "submitted"
            else "create"
        )
    )
    recorded_max = int(
        conn.execute(
            "SELECT COALESCE(MAX(revision), 0) FROM annotation_events WHERE session_id=? AND image_id=?",
            (sess["id"], img["id"]),
        ).fetchone()[0]
    )
    revision = max(base_revision, recorded_max) + 1
    created_at = existing["created_at"] if existing is not None else now
    event_payload = build_event_payload(cleaned)

    keys = (sess["id"], img["id"])
    if ann_status == "draft":
        store_draft(conn, keys, event_payload, revision, now, now)
    else:
        _upsert_annotation_row(conn, sess, img, cleaned, (revision, created_at, now))
        conn.execute(
            "DELETE FROM annotation_drafts WHERE session_id=? AND image_id=?", keys
        )
    cur = conn.execute(
        "INSERT INTO annotation_events (client_request_id, campaign_id, session_id, attempt_no, "
        "labeler_key, labeler_name, image_id, blind_id, action, revision, payload_json, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            req_id,
            sess["campaign_id"],
            sess["id"],
            int(sess["attempt_no"]),
            sess["labeler_key"],
            sess["labeler_name"],
            img["id"],
            img["blind_id"],
            action,
            revision,
            json.dumps(event_payload, ensure_ascii=False, sort_keys=True),
            now,
        ),
    )
    event_id = int(cur.lastrowid)
    conn.execute(
        "UPDATE sessions SET last_activity_at = ? WHERE id = ?", (now, sess["id"])
    )
    if ann_status == "submitted":
        db_leases.mark_assignment_completed_in_tx(
            conn, sess["id"], sess["campaign_id"], img["id"], now
        )
        saved = row_to_annotation(
            conn.execute(
                "SELECT * FROM annotations WHERE session_id=? AND image_id=?", keys
            ).fetchone()
        )
    else:
        saved = read_draft(
            conn.execute(
                "SELECT * FROM annotation_drafts WHERE session_id=? AND image_id=?",
                keys,
            ).fetchone()
        )
    total = count_saved(conn, sess["id"])
    journal_rec = {
        "event_id": event_id,
        "client_request_id": req_id,
        "campaign_id": sess["campaign_id"],
        "session_id": sess["id"],
        "attempt_no": int(sess["attempt_no"]),
        "labeler_key": sess["labeler_key"],
        "labeler_name": sess["labeler_name"],
        "image_id": img["id"],
        "blind_id": img["blind_id"],
        "action": action,
        "revision": revision,
        "payload": event_payload,
        "created_at": now,
    }
    return saved, total, event_id, journal_rec
