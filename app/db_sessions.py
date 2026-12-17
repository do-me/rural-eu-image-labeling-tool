"""Labeler session lookup and immutable attempt creation over SQLite."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from app.db_schema import CampaignInactiveError, normalize_labeler_name, utc_now_iso

if TYPE_CHECKING:
    from app.db import Database


def lookup_labeler_sessions(
    db: Database, campaign_id: str, raw_name: str
) -> dict[str, Any]:
    labeler_key, display_name = normalize_labeler_name(raw_name)
    with db.read_conn() as conn:
        camp = conn.execute(
            "SELECT id, name, is_active FROM campaigns WHERE id = ?", (campaign_id,)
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
        rows = conn.execute(
            """
            SELECT s.id, s.labeler_name, s.attempt_no, s.started_at, s.last_activity_at,
                   COUNT(a.image_id) AS labeled_count, MAX(a.updated_at) AS last_saved_at
            FROM sessions s LEFT JOIN annotations a ON a.session_id = s.id
            WHERE s.campaign_id = ? AND s.labeler_key = ?
            GROUP BY s.id ORDER BY s.attempt_no DESC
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
            "last_saved_at": r["last_saved_at"],
        }
        for r in rows
    ]
    resumable = [s for s in sessions if s["labeled_count"] > 0]
    return {
        "campaign_id": campaign_id,
        "campaign_name": camp["name"],
        "total_images": total_images,
        "labeler_key": labeler_key,
        "labeler_name": display_name,
        "has_previous_labels": len(resumable) > 0,
        "latest_session": resumable[0]
        if resumable
        else (sessions[0] if sessions else None),
        "sessions": sessions,
    }


def start_or_resume_session(
    db: Database,
    campaign_id: str,
    raw_name: str,
    mode: str,
    session_id: str | None = None,
) -> dict[str, Any]:
    if mode not in ("continue", "fresh"):
        raise ValueError("Session mode must be 'continue' or 'fresh'.")
    labeler_key, display_name = normalize_labeler_name(raw_name)
    now = utc_now_iso()

    with db.write_tx() as conn:
        camp = conn.execute(
            "SELECT id, is_active FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        if camp is None:
            raise KeyError(f"Unknown campaign: {campaign_id}")
        if not camp["is_active"]:
            raise CampaignInactiveError(
                "This campaign is archived and not accepting new sessions."
            )
        existing = conn.execute(
            """
            SELECT s.id, s.labeler_name, s.attempt_no, s.started_at, s.last_activity_at,
                   COUNT(a.image_id) AS labeled_count
            FROM sessions s LEFT JOIN annotations a ON a.session_id = s.id
            WHERE s.campaign_id = ? AND s.labeler_key = ?
            GROUP BY s.id ORDER BY s.attempt_no DESC
            """,
            (campaign_id, labeler_key),
        ).fetchall()

        if mode == "continue" and existing:
            chosen = next(
                (r for r in existing if session_id and r["id"] == session_id), None
            )
            if chosen is None:
                chosen = next(
                    (r for r in existing if int(r["labeled_count"]) > 0), existing[0]
                )
            conn.execute(
                "UPDATE sessions SET last_activity_at = ? WHERE id = ?",
                (now, chosen["id"]),
            )
            return {
                "session_id": chosen["id"],
                "campaign_id": campaign_id,
                "labeler_key": labeler_key,
                "labeler_name": chosen["labeler_name"],
                "attempt_no": int(chosen["attempt_no"]),
                "started_at": chosen["started_at"],
                "last_activity_at": now,
                "resumed": True,
            }

        next_attempt = (
            (max(int(r["attempt_no"]) for r in existing) + 1) if existing else 1
        )
        new_id = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO sessions (id, campaign_id, labeler_key, labeler_name, attempt_no, "
            "started_at, last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (new_id, campaign_id, labeler_key, display_name, next_attempt, now, now),
        )
        return {
            "session_id": new_id,
            "campaign_id": campaign_id,
            "labeler_key": labeler_key,
            "labeler_name": display_name,
            "attempt_no": next_attempt,
            "started_at": now,
            "last_activity_at": now,
            "resumed": False,
        }
