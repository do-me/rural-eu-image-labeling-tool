"""Annotation upsert, event ledger insertion, and idempotency lookup helpers."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app import db_leases
from app.db_schema import RequestIdConflictError, build_event_payload, row_to_annotation


def find_idempotent_save(
    conn: sqlite3.Connection, req_id: str, session_id: str, image_id: str
) -> dict[str, Any] | None:
    dup = conn.execute(
        "SELECT event_id, session_id, image_id FROM annotation_events WHERE client_request_id = ?",
        (req_id,),
    ).fetchone()
    if dup is None:
        return None
    if dup["session_id"] != session_id or dup["image_id"] != image_id:
        raise RequestIdConflictError(
            "client_request_id already used for a different session or image."
        )
    row = conn.execute(
        "SELECT * FROM annotations WHERE session_id = ? AND image_id = ?",
        (session_id, image_id),
    ).fetchone()
    if row is None:
        raise RequestIdConflictError(
            "Idempotent event references missing annotation row."
        )
    total = int(
        conn.execute(
            "SELECT COUNT(*) FROM annotations WHERE session_id = ? AND status = 'submitted'",
            (session_id,),
        ).fetchone()[0]
    )
    return {
        "saved": row_to_annotation(row),
        "total_saved": total,
        "event_id": int(dup["event_id"]),
        "deduplicated": True,
    }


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
            attempt_no, stage0_usability, stage0_viewpoint, labels_json, dominant_code,
            flagged_uncertain, unmapped_feature, historic_or_archival_photo, status, notes,
            elapsed_ms, revision, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(session_id, image_id) DO UPDATE SET
            stage0_usability = excluded.stage0_usability, stage0_viewpoint = excluded.stage0_viewpoint,
            labels_json = excluded.labels_json, dominant_code = excluded.dominant_code,
            flagged_uncertain = excluded.flagged_uncertain, unmapped_feature = excluded.unmapped_feature,
            historic_or_archival_photo = excluded.historic_or_archival_photo,
            status = excluded.status, notes = excluded.notes,
            elapsed_ms = excluded.elapsed_ms, revision = excluded.revision, updated_at = excluded.updated_at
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
    now: str,
) -> tuple[dict[str, Any], int, int, dict[str, Any]]:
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
    revision = (int(existing["revision"]) + 1) if existing is not None else 1
    created_at = existing["created_at"] if existing is not None else now
    event_payload = build_event_payload(cleaned)

    _upsert_annotation_row(conn, sess, img, cleaned, (revision, created_at, now))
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
    saved_row = conn.execute(
        "SELECT * FROM annotations WHERE session_id = ? AND image_id = ?",
        (sess["id"], img["id"]),
    ).fetchone()
    total = int(
        conn.execute(
            "SELECT COUNT(*) FROM annotations WHERE session_id = ? AND status = 'submitted'",
            (sess["id"],),
        ).fetchone()[0]
    )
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
    return row_to_annotation(saved_row), total, event_id, journal_rec
