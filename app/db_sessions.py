"""Labeler session lookup and immutable attempt creation over SQLite."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from app.db_assignments import (
    allocate_images_for_session_in_tx,
    compute_campaign_coverage_in_tx,
)
from app.db_leases import (
    release_labeler_unfinished_in_tx,
    trim_session_unfinished_in_tx,
)
from app.db_schema import CampaignInactiveError, normalize_labeler_name, utc_now_iso

if TYPE_CHECKING:
    from app.db import Database


def lookup_labeler_sessions(
    db: Database, campaign_id: str, raw_name: str
) -> dict[str, Any]:
    labeler_key, display_name = normalize_labeler_name(raw_name)
    with db.read_conn() as conn:
        camp = conn.execute(
            "SELECT id, name, is_active, default_batch_size, lease_ttl_hours FROM campaigns WHERE id = ?",
            (campaign_id,),
        ).fetchone()
        if camp is None:
            raise KeyError(f"Unknown campaign: {campaign_id}")
        if not camp["is_active"]:
            raise CampaignInactiveError(
                "This campaign is archived and not accepting new sessions."
            )
        coverage = compute_campaign_coverage_in_tx(conn, campaign_id)
        rows = conn.execute(
            """
            SELECT s.id, s.labeler_name, s.attempt_no, s.started_at, s.last_activity_at,
                   (SELECT COUNT(*) FROM annotation_drafts d WHERE d.session_id=s.id) AS draft_count,
                   (SELECT COUNT(*) FROM annotations a WHERE a.session_id = s.id AND a.status = 'submitted') AS labeled_count,
                   (SELECT MAX(a.updated_at) FROM annotations a WHERE a.session_id = s.id AND a.status = 'submitted') AS last_saved_at,
                   (SELECT COUNT(*) FROM session_assignments sa
                    WHERE sa.session_id = s.id AND sa.status IN ('assigned', 'completed')) AS assigned_count,
                   (SELECT COUNT(*) FROM session_assignments sa
                    WHERE sa.session_id = s.id AND sa.status = 'assigned'
                      AND sa.image_id NOT IN (SELECT a2.image_id FROM annotations a2 WHERE a2.session_id = s.id AND a2.status = 'submitted')
                   ) AS unfinished_count
            FROM sessions s
            WHERE s.campaign_id = ? AND s.labeler_key = ?
              AND NOT EXISTS (
                  SELECT 1 FROM annotation_events e WHERE e.session_id = s.id AND e.action = 'delete'
              )
              AND NOT EXISTS (
                  SELECT 1 FROM session_assignments sa_del
                  WHERE sa_del.session_id = s.id AND sa_del.allocation_kind = 'admin_deleted'
              )
            ORDER BY s.attempt_no DESC
            """,
            (campaign_id, labeler_key),
        ).fetchall()

    sessions = [
        {
            "session_id": r["id"],
            "labeler_name": r["labeler_name"],
            "attempt_no": int(r["attempt_no"]),
            "started_at": r["started_at"],
            "last_activity_at": r["last_activity_at"],
            "labeled_count": int(r["labeled_count"]),
            "draft_count": int(r["draft_count"]),
            "assigned_count": int(r["assigned_count"]),
            "unfinished_count": int(r["unfinished_count"]),
            "last_saved_at": r["last_saved_at"],
        }
        for r in rows
    ]
    resumable = [s for s in sessions if s["labeled_count"] > 0 or s["draft_count"] > 0]
    return {
        "campaign_id": campaign_id,
        "campaign_name": camp["name"],
        "total_images": coverage["total_images"],
        "default_batch_size": int(camp["default_batch_size"]),
        "coverage": coverage,
        "labeler_key": labeler_key,
        "labeler_name": display_name,
        "has_previous_labels": len(resumable) > 0,
        "latest_session": sessions[0] if sessions else None,
        "sessions": sessions,
    }


@dataclass(frozen=True)
class ResumeRequest:
    campaign_id: str
    labeler_key: str
    session_id: str | None
    adjust_quota: bool
    target_count: int
    now: str


def _resume_existing_session(
    conn: Any, req: ResumeRequest, existing: list[Any]
) -> dict[str, Any]:
    chosen = next(
        (r for r in existing if req.session_id and r["id"] == req.session_id), None
    )
    if chosen is None:
        if req.session_id:
            raise KeyError("Unknown attempt for this participant.")
        chosen = existing[0]
    assigned_count = int(chosen["assigned_count"])
    if chosen["draft_count"]:
        resumed = conn.execute(
            "UPDATE session_assignments SET status='assigned',assigned_at=?,released_at=NULL,allocation_kind='resumed_draft' "
            "WHERE session_id=? AND status='released' AND image_id IN "
            "(SELECT image_id FROM annotation_drafts WHERE session_id=?)",
            (req.now, chosen["id"], chosen["id"]),
        )
        assigned_count += resumed.rowcount
    labeled_count = int(chosen["labeled_count"])
    allocation = None
    if assigned_count == 0:
        allocation = allocate_images_for_session_in_tx(
            conn, chosen["id"], req.target_count
        )
        assigned_count = int(allocation["total_assigned"])
    elif labeled_count == 0 and not chosen["draft_count"] and req.adjust_quota:
        if req.target_count < assigned_count:
            trimmed = trim_session_unfinished_in_tx(
                conn, chosen["id"], req.target_count, req.now
            )
            assigned_count -= trimmed
            conn.execute(
                "UPDATE sessions SET last_activity_at = ? WHERE id = ?",
                (req.now, chosen["id"]),
            )
        elif req.target_count > assigned_count:
            allocation = allocate_images_for_session_in_tx(
                conn, chosen["id"], req.target_count - assigned_count
            )
            assigned_count = int(allocation["total_assigned"])
        else:
            conn.execute(
                "UPDATE sessions SET last_activity_at = ? WHERE id = ?",
                (req.now, chosen["id"]),
            )
    else:
        conn.execute(
            "UPDATE sessions SET last_activity_at = ? WHERE id = ?",
            (req.now, chosen["id"]),
        )
    return {
        "session_id": chosen["id"],
        "campaign_id": req.campaign_id,
        "labeler_key": req.labeler_key,
        "labeler_name": chosen["labeler_name"],
        "attempt_no": int(chosen["attempt_no"]),
        "started_at": chosen["started_at"],
        "last_activity_at": req.now,
        "resumed": True,
        "assigned_count": assigned_count,
        "allocation": allocation,
    }


def start_or_resume_session(
    db: Database,
    campaign_id: str,
    raw_name: str,
    mode: str,
    session_id: str | None = None,
    requested_count: int | None = None,
    all_remaining: bool = False,
    max_batch_allocation: int = 0,
) -> dict[str, Any]:
    if mode not in ("continue", "fresh"):
        raise ValueError("Session mode must be 'continue' or 'fresh'.")
    if requested_count is not None and requested_count < 1:
        raise ValueError("requested_count must be at least 1.")
    labeler_key, display_name = normalize_labeler_name(raw_name)
    now = utc_now_iso()

    with db.write_tx() as conn:
        camp = conn.execute(
            "SELECT id, is_active, default_batch_size FROM campaigns WHERE id = ?",
            (campaign_id,),
        ).fetchone()
        if camp is None:
            raise KeyError(f"Unknown campaign: {campaign_id}")
        if not camp["is_active"]:
            raise CampaignInactiveError(
                "This campaign is archived and not accepting new sessions."
            )
        total_images = int(
            conn.execute(
                "SELECT COUNT(*) FROM campaign_images WHERE campaign_id = ?",
                (campaign_id,),
            ).fetchone()[0]
        )
        if all_remaining:
            target_count = max(1, total_images)
        elif requested_count is not None:
            target_count = min(int(requested_count), max(1, total_images))
        else:
            target_count = int(camp["default_batch_size"])
        if max_batch_allocation > 0:
            target_count = min(target_count, int(max_batch_allocation))

        existing = conn.execute(
            """
            SELECT s.id, s.labeler_name, s.attempt_no, s.started_at, s.last_activity_at,
                   (SELECT COUNT(*) FROM annotation_drafts d WHERE d.session_id=s.id) AS draft_count,
                   (SELECT COUNT(*) FROM annotations a WHERE a.session_id = s.id AND a.status = 'submitted') AS labeled_count,
                   (SELECT COUNT(*) FROM session_assignments sa
                    WHERE sa.session_id = s.id AND sa.status IN ('assigned', 'completed')) AS assigned_count,
                   (SELECT COUNT(*) FROM annotation_events e WHERE e.session_id = s.id AND e.action = 'delete') AS delete_count,
                   (SELECT COUNT(*) FROM session_assignments sa_del WHERE sa_del.session_id = s.id AND sa_del.allocation_kind = 'admin_deleted') AS admin_deleted_count
            FROM sessions s
            WHERE s.campaign_id = ? AND s.labeler_key = ?
            ORDER BY s.attempt_no DESC
            """,
            (campaign_id, labeler_key),
        ).fetchall()

        active_existing = [
            r
            for r in existing
            if int(r["delete_count"]) == 0 and int(r["admin_deleted_count"]) == 0
        ]

        if mode == "continue" and active_existing:
            return _resume_existing_session(
                conn,
                ResumeRequest(
                    campaign_id=campaign_id,
                    labeler_key=labeler_key,
                    session_id=session_id,
                    adjust_quota=(requested_count is not None or all_remaining),
                    target_count=target_count,
                    now=now,
                ),
                active_existing,
            )
        if mode == "continue" and session_id is not None:
            raise KeyError("Unknown attempt for this participant.")

        if existing:
            release_labeler_unfinished_in_tx(
                conn, labeler_key, now, campaign_id=campaign_id
            )
        next_attempt = (
            (max(int(r["attempt_no"]) for r in existing) + 1) if existing else 1
        )
        new_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO sessions (id, campaign_id, labeler_key, labeler_name, attempt_no, "
            "started_at, last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (new_id, campaign_id, labeler_key, display_name, next_attempt, now, now),
        )
        allocation = allocate_images_for_session_in_tx(conn, new_id, target_count)
        return {
            "session_id": new_id,
            "campaign_id": campaign_id,
            "labeler_key": labeler_key,
            "labeler_name": display_name,
            "attempt_no": next_attempt,
            "started_at": now,
            "last_activity_at": now,
            "resumed": False,
            "assigned_count": int(allocation["total_assigned"]),
            "allocation": allocation,
        }
