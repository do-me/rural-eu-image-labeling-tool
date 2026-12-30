"""Session queue retrieval, completion tracking, and unfinished lease reclamation."""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import TYPE_CHECKING, Any

from app.db_assignments import compute_campaign_coverage_in_tx, stale_cutoff_iso
from app.db_schema import CampaignInactiveError, utc_now_iso

if TYPE_CHECKING:
    from app.db import Database


def mark_assignment_completed_in_tx(
    conn: sqlite3.Connection,
    session_id: str,
    campaign_id: str,
    image_id: str,
    now: str,
) -> None:
    changed = conn.execute(
        "UPDATE session_assignments SET status='completed' WHERE session_id=? AND campaign_id=? AND image_id=?",
        (session_id, campaign_id, image_id),
    )
    if not changed.rowcount:
        raise KeyError("Image was never assigned to this session.")


def get_session_queue_images(db: Database, session_id: str) -> list[dict[str, Any]]:
    with db.read_conn() as conn:
        rows = conn.execute(
            """
            SELECT ci.id, ci.public_id, ci.seq, ci.blind_id, ci.original_filename, ci.stored_relpath,
                   ci.batch, ci.requires_double_annotation, ci.license_info, ci.width, ci.height,
                   sa.slot_order, sa.status AS assignment_status
            FROM session_assignments sa
            JOIN campaign_images ci ON ci.id = sa.image_id
            WHERE sa.session_id = ? AND sa.status IN ('assigned', 'completed')
            ORDER BY sa.slot_order ASC, ci.seq ASC
            """,
            (session_id,),
        ).fetchall()
    return [
        {
            "image_id": r["public_id"],
            "seq": int(r["seq"]),
            "slot_order": int(r["slot_order"]),
            "blind_id": r["blind_id"],
            "original_filename": r["original_filename"],
            "stored_relpath": r["stored_relpath"],
            "batch": int(r["batch"]),
            "requires_double_annotation": bool(r["requires_double_annotation"]),
            "license_info": str(r["license_info"] or ""),
            "assignment_status": r["assignment_status"],
            "width": int(r["width"]),
            "height": int(r["height"]),
        }
        for r in rows
    ]


def release_session_unfinished(
    db: Database, session_id: str, require_active: bool = True
) -> dict[str, Any]:
    now = utc_now_iso()
    with db.write_tx() as conn:
        sess = conn.execute(
            "SELECT id, campaign_id FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if sess is None:
            raise KeyError("Unknown labeling session.")
        if require_active and session_is_admin_deleted_in_tx(conn, session_id):
            raise KeyError(
                "This session was cleared by an administrator. Sign in again to start a new session."
            )
        if require_active:
            camp = conn.execute(
                "SELECT is_active FROM campaigns WHERE id = ?", (sess["campaign_id"],)
            ).fetchone()
            if camp is None or not camp["is_active"]:
                raise CampaignInactiveError("This campaign is archived.")
        cur = conn.execute(
            """
            UPDATE session_assignments
            SET status = 'released', released_at = ?
            WHERE session_id = ?
              AND status = 'assigned'
              AND image_id NOT IN (
                  SELECT image_id FROM annotations WHERE session_id = ? AND status = 'submitted'
              )
            """,
            (now, session_id, session_id),
        )
        released = int(cur.rowcount)
        completed = int(
            conn.execute(
                "SELECT COUNT(*) FROM annotations WHERE session_id = ? AND status = 'submitted'",
                (session_id,),
            ).fetchone()[0]
        )
        remaining_assigned = int(
            conn.execute(
                "SELECT COUNT(*) FROM session_assignments "
                "WHERE session_id = ? AND status IN ('assigned', 'completed')",
                (session_id,),
            ).fetchone()[0]
        )
        coverage = compute_campaign_coverage_in_tx(conn, sess["campaign_id"])
    return {
        "session_id": session_id,
        "campaign_id": sess["campaign_id"],
        "released_count": released,
        "completed_count": completed,
        "remaining_assigned": remaining_assigned,
        "coverage": coverage,
    }


def release_labeler_unfinished_in_tx(
    conn: sqlite3.Connection,
    labeler_key: str,
    now: str,
    campaign_id: str | None = None,
    exclude_session_id: str | None = None,
) -> tuple[int, int]:
    clauses = ["s.labeler_key = ?"]
    params: list[Any] = [labeler_key]
    if campaign_id:
        clauses.append("s.campaign_id = ?")
        params.append(campaign_id)
    if exclude_session_id:
        clauses.append("s.id != ?")
        params.append(exclude_session_id)
    session_ids = [
        r["id"]
        for r in conn.execute(
            f"SELECT s.id FROM sessions s WHERE {' AND '.join(clauses)}",
            tuple(params),
        ).fetchall()
    ]
    released = 0
    affected_sessions = 0
    for sid in session_ids:
        cur = conn.execute(
            """
            UPDATE session_assignments
            SET status = 'released', released_at = ?
            WHERE session_id = ?
              AND status = 'assigned'
              AND image_id NOT IN (
                  SELECT image_id FROM annotations WHERE session_id = ? AND status = 'submitted'
              )
            """,
            (now, sid, sid),
        )
        if cur.rowcount > 0:
            released += int(cur.rowcount)
            affected_sessions += 1
    return released, affected_sessions


def release_labeler_unfinished(
    db: Database, labeler_key: str, campaign_id: str | None = None
) -> dict[str, Any]:
    now = utc_now_iso()
    with db.write_tx() as conn:
        released, affected_sessions = release_labeler_unfinished_in_tx(
            conn, labeler_key.strip().casefold(), now, campaign_id=campaign_id
        )
        where = "WHERE labeler_key = ?" + (
            " AND campaign_id = ?" if campaign_id else ""
        )
        params = (
            (labeler_key.strip().casefold(), campaign_id)
            if campaign_id
            else (labeler_key.strip().casefold(),)
        )
        completed = int(
            conn.execute(
                f"SELECT COUNT(*) FROM annotations {where} AND status = 'submitted'",
                params,
            ).fetchone()[0]
        )
    return {
        "labeler_key": labeler_key.strip().casefold(),
        "campaign_id": campaign_id,
        "released_count": released,
        "affected_sessions": affected_sessions,
        "completed_count": completed,
    }


def trim_session_unfinished_in_tx(
    conn: sqlite3.Connection, session_id: str, keep_count: int, now: str
) -> int:
    """Release excess tail unfinished assignments when a 0-label session requests a smaller batch."""
    rows = conn.execute(
        """
        SELECT image_id FROM session_assignments
        WHERE session_id = ? AND status = 'assigned'
          AND image_id NOT IN (SELECT image_id FROM annotations WHERE session_id = ? AND status = 'submitted')
        ORDER BY slot_order DESC
        """,
        (session_id, session_id),
    ).fetchall()
    excess = len(rows) - max(0, keep_count)
    if excess <= 0:
        return 0
    to_release = [r["image_id"] for r in rows[:excess]]
    conn.executemany(
        "UPDATE session_assignments SET status = 'released', released_at = ? "
        "WHERE session_id = ? AND image_id = ?",
        [(now, session_id, iid) for iid in to_release],
    )
    return len(to_release)


def release_stale_campaign_leases(db: Database, campaign_id: str) -> dict[str, Any]:
    now = utc_now_iso()
    with db.write_tx() as conn:
        camp = conn.execute(
            "SELECT id, lease_ttl_hours FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        if camp is None:
            raise KeyError(f"Unknown campaign: {campaign_id}")
        ttl = int(camp["lease_ttl_hours"])
        stale_cutoff = stale_cutoff_iso(ttl)
        stale_sessions = [
            r["id"]
            for r in conn.execute(
                "SELECT id FROM sessions WHERE campaign_id = ? AND last_activity_at < ?",
                (campaign_id, stale_cutoff),
            ).fetchall()
        ]
        released = 0
        affected_sessions = 0
        for sid in stale_sessions:
            cur = conn.execute(
                """
                UPDATE session_assignments
                SET status = 'released', released_at = ?
                WHERE session_id = ?
                  AND status = 'assigned'
                  AND image_id NOT IN (
                      SELECT image_id FROM annotations WHERE session_id = ? AND status = 'submitted'
                  )
                """,
                (now, sid, sid),
            )
            if cur.rowcount > 0:
                released += int(cur.rowcount)
                affected_sessions += 1
        coverage = compute_campaign_coverage_in_tx(conn, campaign_id)
    return {
        "campaign_id": campaign_id,
        "lease_ttl_hours": ttl,
        "released_count": released,
        "affected_sessions": affected_sessions,
        "coverage": coverage,
    }


def session_is_admin_deleted_in_tx(conn: sqlite3.Connection, session_id: str) -> bool:
    """Return True if an administrator cleared this session's labels or assignments."""
    if conn.execute(
        "SELECT 1 FROM annotation_events WHERE session_id = ? AND action = 'delete' LIMIT 1",
        (session_id,),
    ).fetchone():
        return True
    return bool(
        conn.execute(
            "SELECT 1 FROM session_assignments WHERE session_id = ? AND allocation_kind = 'admin_deleted' LIMIT 1",
            (session_id,),
        ).fetchone()
    )


def delete_labeler_labels_in_tx(
    conn: sqlite3.Connection,
    labeler_key: str,
    now: str,
    campaign_id: str | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Tombstone and remove all annotations/drafts and release all assignments for a labeler."""
    lk = labeler_key.strip().casefold()
    clauses = ["labeler_key = ?"]
    params: list[Any] = [lk]
    if campaign_id:
        clauses.append("campaign_id = ?")
        params.append(campaign_id)
    sessions = conn.execute(
        f"SELECT id, campaign_id, labeler_key, labeler_name, attempt_no "
        f"FROM sessions WHERE {' AND '.join(clauses)} ORDER BY attempt_no ASC, id ASC",
        tuple(params),
    ).fetchall()
    if not sessions:
        return (
            {
                "labeler_key": lk,
                "campaign_id": campaign_id,
                "deleted_annotations": 0,
                "deleted_drafts": 0,
                "released_assignments": 0,
                "affected_sessions": 0,
                "delete_events": 0,
            },
            [],
        )

    sess_by_id = {r["id"]: r for r in sessions}
    sess_ids = list(sess_by_id.keys())
    ph = ",".join("?" for _ in sess_ids)

    blind_by_img: dict[str, str] = {}
    ann_pairs: set[tuple[str, str]] = set()
    for r in conn.execute(
        f"SELECT a.session_id, a.image_id, ci.blind_id FROM annotations a "
        f"JOIN campaign_images ci ON ci.id = a.image_id WHERE a.session_id IN ({ph})",
        tuple(sess_ids),
    ).fetchall():
        ann_pairs.add((r["session_id"], r["image_id"]))
        blind_by_img[r["image_id"]] = r["blind_id"]

    draft_pairs: set[tuple[str, str]] = set()
    for r in conn.execute(
        f"SELECT d.session_id, d.image_id, ci.blind_id FROM annotation_drafts d "
        f"JOIN campaign_images ci ON ci.id = d.image_id WHERE d.session_id IN ({ph})",
        tuple(sess_ids),
    ).fetchall():
        draft_pairs.add((r["session_id"], r["image_id"]))
        blind_by_img[r["image_id"]] = r["blind_id"]

    all_pairs = sorted(ann_pairs | draft_pairs)

    journal_recs: list[dict[str, Any]] = []
    affected_sessions: set[str] = set()
    for sid, iid in all_pairs:
        sess = sess_by_id[sid]
        had_ann = (sid, iid) in ann_pairs
        had_draft = (sid, iid) in draft_pairs
        max_rev = int(
            conn.execute(
                "SELECT COALESCE(MAX(revision), 0) FROM annotation_events "
                "WHERE session_id = ? AND image_id = ?",
                (sid, iid),
            ).fetchone()[0]
        )
        revision = max_rev + 1
        req_id = f"admin-delete-{uuid.uuid4().hex}"
        payload = {
            "deleted_by": "admin",
            "deleted_draft": had_draft,
            "deleted_submitted": had_ann,
        }
        cur = conn.execute(
            "INSERT INTO annotation_events (client_request_id, campaign_id, session_id, attempt_no, "
            "labeler_key, labeler_name, image_id, blind_id, action, revision, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'delete', ?, ?, ?)",
            (
                req_id,
                sess["campaign_id"],
                sid,
                int(sess["attempt_no"]),
                sess["labeler_key"],
                sess["labeler_name"],
                iid,
                blind_by_img[iid],
                revision,
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                now,
            ),
        )
        event_id = int(cur.lastrowid)
        journal_recs.append(
            {
                "event_id": event_id,
                "client_request_id": req_id,
                "campaign_id": sess["campaign_id"],
                "session_id": sid,
                "attempt_no": int(sess["attempt_no"]),
                "labeler_key": sess["labeler_key"],
                "labeler_name": sess["labeler_name"],
                "image_id": iid,
                "blind_id": blind_by_img[iid],
                "action": "delete",
                "revision": revision,
                "payload": payload,
                "created_at": now,
            }
        )
        affected_sessions.add(sid)

    if ann_pairs:
        conn.execute(
            f"DELETE FROM annotations WHERE session_id IN ({ph})", tuple(sess_ids)
        )
    if draft_pairs:
        conn.execute(
            f"DELETE FROM annotation_drafts WHERE session_id IN ({ph})", tuple(sess_ids)
        )

    released_assignments = 0
    for sid in sess_ids:
        cur = conn.execute(
            "UPDATE session_assignments SET status = 'released', released_at = ?, allocation_kind = 'admin_deleted' "
            "WHERE session_id = ? AND status IN ('assigned', 'completed')",
            (now, sid),
        )
        if cur.rowcount > 0:
            released_assignments += int(cur.rowcount)
            affected_sessions.add(sid)

    return (
        {
            "labeler_key": lk,
            "campaign_id": campaign_id,
            "deleted_annotations": len(ann_pairs),
            "deleted_drafts": len(draft_pairs),
            "released_assignments": released_assignments,
            "affected_sessions": len(affected_sessions),
            "delete_events": len(journal_recs),
        },
        journal_recs,
    )
