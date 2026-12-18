"""Session queue retrieval, completion tracking, and unfinished lease reclamation."""

from __future__ import annotations

import sqlite3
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
    existing = conn.execute(
        "SELECT 1 FROM session_assignments WHERE session_id = ? AND image_id = ?",
        (session_id, image_id),
    ).fetchone()
    if existing is not None:
        conn.execute(
            "UPDATE session_assignments SET status = 'completed', released_at = NULL "
            "WHERE session_id = ? AND image_id = ?",
            (session_id, image_id),
        )
        return
    next_slot = (
        int(
            conn.execute(
                "SELECT COALESCE(MAX(slot_order), 0) FROM session_assignments WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
        )
        + 1
    )
    conn.execute(
        "INSERT INTO session_assignments "
        "(session_id, campaign_id, image_id, slot_order, status, assigned_at, released_at) "
        "VALUES (?, ?, ?, ?, 'completed', ?, NULL)",
        (session_id, campaign_id, image_id, next_slot, now),
    )


def get_session_queue_images(db: Database, session_id: str) -> list[dict[str, Any]]:
    with db.read_conn() as conn:
        rows = conn.execute(
            """
            SELECT ci.id, ci.seq, ci.blind_id, ci.original_filename, ci.stored_relpath,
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
            "image_id": r["id"],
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
