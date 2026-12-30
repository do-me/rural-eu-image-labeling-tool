"""Atomic dynamic batch allocation, coverage scheduling, and lease reclamation."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from app.assignment_ranker import rank_candidates, select_prioritized_ids, slot_digest
from app.db_schema import CampaignInactiveError, utc_now_iso

if TYPE_CHECKING:
    from app.db import Database


def stale_cutoff_iso(lease_ttl_hours: int) -> str:
    cutoff = datetime.now(UTC) - timedelta(hours=max(1, int(lease_ttl_hours)))
    return cutoff.isoformat(timespec="seconds")


def _load_campaign_state_in_tx(
    conn: sqlite3.Connection, campaign_id: str
) -> dict[str, Any]:
    camp = conn.execute(
        "SELECT id, is_active, allow_overlap, default_batch_size, lease_ttl_hours FROM campaigns WHERE id = ?",
        (campaign_id,),
    ).fetchone()
    if camp is None:
        raise KeyError(f"Unknown campaign: {campaign_id}")

    images = conn.execute(
        "SELECT id, seq, requires_double_annotation, is_anchor, target_raters, priority "
        "FROM campaign_images WHERE campaign_id = ? ORDER BY seq ASC",
        (campaign_id,),
    ).fetchall()

    done_raters: dict[str, set[str]] = {}
    for r in conn.execute(
        "SELECT DISTINCT image_id, labeler_key FROM annotations WHERE campaign_id = ? AND status = 'submitted'",
        (campaign_id,),
    ).fetchall():
        done_raters.setdefault(r["image_id"], set()).add(r["labeler_key"])

    stale_cutoff = stale_cutoff_iso(int(camp["lease_ttl_hours"]))
    fresh_claims: dict[str, dict[str, str]] = {}
    stale_claims: dict[str, set[str]] = {}
    reclaimable_stale_rows = 0

    claim_rows = conn.execute(
        """
        SELECT sa.image_id, sa.session_id, s.labeler_key, s.last_activity_at,
               CASE WHEN a.image_id IS NOT NULL THEN 1 ELSE 0 END AS session_annotated
        FROM session_assignments sa
        JOIN sessions s ON s.id = sa.session_id
        LEFT JOIN annotations a
          ON a.session_id = sa.session_id AND a.image_id = sa.image_id AND a.status = 'submitted'
        WHERE sa.campaign_id = ? AND sa.status = 'assigned'
        """,
        (campaign_id,),
    ).fetchall()
    for r in claim_rows:
        iid = r["image_id"]
        lk = r["labeler_key"]
        ts = str(r["last_activity_at"] or "")
        is_stale = ts < stale_cutoff
        if is_stale and not r["session_annotated"]:
            reclaimable_stale_rows += 1
        if lk in done_raters.get(iid, set()):
            continue
        if not is_stale:
            per_img = fresh_claims.setdefault(iid, {})
            prev_ts = per_img.get(lk)
            if prev_ts is None or ts < prev_ts:
                per_img[lk] = ts
        else:
            stale_claims.setdefault(iid, set()).add(lk)

    return {
        "campaign": camp,
        "images": images,
        "done_raters": done_raters,
        "fresh_claims": fresh_claims,
        "stale_claims": stale_claims,
        "reclaimable_stale_leases": reclaimable_stale_rows,
        "stale_cutoff": stale_cutoff,
    }


def compute_campaign_coverage_in_tx(
    conn: sqlite3.Connection, campaign_id: str
) -> dict[str, Any]:
    state = _load_campaign_state_in_tx(conn, campaign_id)
    images = state["images"]
    done_raters = state["done_raters"]
    fresh_claims = state["fresh_claims"]
    stale_claims = state["stale_claims"]

    covered = 0
    untouched = 0
    leased_in_progress = 0
    stale_leased = 0
    double_coded = 0
    irr_target = 0
    irr_completed = 0
    anchor_target = 0
    anchor_ratings_done = 0

    for im in images:
        iid = im["id"]
        done_n = len(done_raters.get(iid, set()))
        fresh_n = len(fresh_claims.get(iid, set()))
        stale_n = len(stale_claims.get(iid, set()))
        is_anchor = bool(im["is_anchor"])
        is_irr = (
            bool(im["requires_double_annotation"]) or int(im["target_raters"] or 1) >= 2
        ) and not is_anchor

        if is_anchor:
            anchor_target += 1
            anchor_ratings_done += done_n
        elif is_irr:
            irr_target += 1
            if done_n >= 2:
                irr_completed += 1
        if done_n >= 2:
            double_coded += 1
        if done_n >= 1:
            covered += 1
        elif fresh_n > 0:
            leased_in_progress += 1
        else:
            untouched += 1
            if stale_n > 0:
                stale_leased += 1

    total = len(images)
    return {
        "total_images": total,
        "covered_images": covered,
        "uncovered_images": max(0, total - covered),
        "untouched_images": untouched,
        "leased_in_progress": leased_in_progress,
        "stale_leased_images": stale_leased,
        "reclaimable_stale_leases": int(state["reclaimable_stale_leases"]),
        "double_coded_images": double_coded,
        "irr_target_images": irr_target,
        "irr_completed_images": irr_completed,
        "anchor_target_images": anchor_target,
        "anchor_ratings_done": anchor_ratings_done,
        "coverage_pct": round((100.0 * covered) / max(total, 1), 1) if total else 0.0,
        "lease_ttl_hours": int(state["campaign"]["lease_ttl_hours"]),
        "default_batch_size": int(state["campaign"]["default_batch_size"]),
    }


def get_campaign_coverage(db: Database, campaign_id: str) -> dict[str, Any]:
    with db.read_conn() as conn:
        return compute_campaign_coverage_in_tx(conn, campaign_id)


def _excluded_ids_for_session(
    conn: sqlite3.Connection,
    session_id: str,
    campaign_id: str,
    labeler_key: str,
    allow_overlap: bool,
) -> set[str]:
    excluded = {
        r["image_id"]
        for r in conn.execute(
            "SELECT image_id FROM session_assignments "
            "WHERE session_id = ? AND status IN ('assigned', 'completed')",
            (session_id,),
        ).fetchall()
    }
    for r in conn.execute(
        "SELECT image_id FROM annotations WHERE session_id = ? AND status = 'submitted'",
        (session_id,),
    ).fetchall():
        excluded.add(r["image_id"])
    # Always exclude active leases held by this same labeler in other sessions of the campaign
    for r in conn.execute(
        "SELECT sa.image_id FROM session_assignments sa "
        "JOIN sessions s ON s.id = sa.session_id "
        "WHERE sa.campaign_id = ? AND s.labeler_key = ? AND sa.status = 'assigned'",
        (campaign_id, labeler_key),
    ).fetchall():
        excluded.add(r["image_id"])
    if not allow_overlap:
        for r in conn.execute(
            "SELECT image_id FROM annotations "
            "WHERE campaign_id = ? AND labeler_key = ? AND status = 'submitted'",
            (campaign_id, labeler_key),
        ).fetchall():
            excluded.add(r["image_id"])
        for r in conn.execute(
            "SELECT sa.image_id FROM session_assignments sa "
            "JOIN sessions s ON s.id = sa.session_id "
            "WHERE sa.campaign_id = ? AND s.labeler_key = ? AND sa.status = 'completed'",
            (campaign_id, labeler_key),
        ).fetchall():
            excluded.add(r["image_id"])
    return excluded


def allocate_images_for_session_in_tx(
    conn: sqlite3.Connection,
    session_id: str,
    requested_count: int,
) -> dict[str, Any]:
    sess = conn.execute(
        "SELECT id, campaign_id, labeler_key FROM sessions WHERE id = ?",
        (session_id,),
    ).fetchone()
    if sess is None:
        raise KeyError("Unknown labeling session.")
    if conn.execute(
        "SELECT 1 FROM annotation_events WHERE session_id = ? AND action = 'delete' LIMIT 1",
        (session_id,),
    ).fetchone() or conn.execute(
        "SELECT 1 FROM session_assignments WHERE session_id = ? AND allocation_kind = 'admin_deleted' LIMIT 1",
        (session_id,),
    ).fetchone():
        raise KeyError(
            "This session was cleared by an administrator. Sign in again to start a new session."
        )

    state = _load_campaign_state_in_tx(conn, sess["campaign_id"])
    if not state["campaign"]["is_active"]:
        raise CampaignInactiveError(
            "This campaign is archived and no longer accepts allocations."
        )

    allow_overlap = bool(state["campaign"]["allow_overlap"])
    excluded = _excluded_ids_for_session(
        conn, session_id, sess["campaign_id"], sess["labeler_key"], allow_overlap
    )
    session_assigned_before = int(
        conn.execute(
            "SELECT COUNT(*) FROM session_assignments "
            "WHERE session_id = ? AND status IN ('assigned', 'completed')",
            (session_id,),
        ).fetchone()[0]
    )

    count = max(1, int(requested_count))
    buckets = rank_candidates(state, sess["labeler_key"], excluded)
    if not allow_overlap:
        buckets["in_progress"] = []
        buckets["extra"] = []
    chosen_ids, kinds = select_prioritized_ids(count, buckets)

    now = utc_now_iso()
    if chosen_ids:
        # Reassignment ends the displaced lease even if its owner later resumes the session.
        conn.executemany(
            "UPDATE session_assignments SET status='released',released_at=? "
            "WHERE campaign_id=? AND image_id=? AND status='assigned' AND session_id IN "
            "(SELECT id FROM sessions WHERE last_activity_at < ?)",
            [
                (now, sess["campaign_id"], iid, state["stale_cutoff"])
                for iid in chosen_ids
                if iid in state["stale_claims"]
            ],
        )
        # Deterministically interleave anchors and benchmark images across slot_order.
        chosen_ids.sort(key=lambda iid: slot_digest(sess["labeler_key"], iid))
        next_slot = (
            int(
                conn.execute(
                    "SELECT COALESCE(MAX(slot_order), 0) FROM session_assignments WHERE session_id = ?",
                    (session_id,),
                ).fetchone()[0]
            )
            + 1
        )
        conn.executemany(
            """
            INSERT INTO session_assignments (
                session_id, campaign_id, image_id, slot_order, status, assigned_at, released_at, allocation_kind
            ) VALUES (?, ?, ?, ?, 'assigned', ?, NULL, ?)
            ON CONFLICT(session_id, image_id) DO UPDATE SET
                slot_order = excluded.slot_order,
                status = 'assigned',
                assigned_at = excluded.assigned_at,
                allocation_kind = excluded.allocation_kind,
                released_at = NULL
            """,
            [
                (session_id, sess["campaign_id"], iid, next_slot + idx, now, kinds[iid])
                for idx, iid in enumerate(chosen_ids)
            ],
        )
    conn.execute(
        "UPDATE sessions SET last_activity_at = ? WHERE id = ?", (now, session_id)
    )

    public_ids = {
        row["id"]: row["public_id"]
        for row in conn.execute(
            "SELECT id,public_id FROM campaign_images WHERE campaign_id=?",
            (sess["campaign_id"],),
        )
    }
    total_assigned = session_assigned_before + len(chosen_ids)
    campaign_total = len(state["images"])
    total_eligible = sum(len(v) for v in buckets.values())
    return {
        "allocated_count": len(chosen_ids),
        "allocated_image_ids": [public_ids[i] for i in chosen_ids],
        "total_assigned": total_assigned,
        "campaign_total": campaign_total,
        "remaining_available": max(0, total_eligible - len(chosen_ids)),
    }


def allocate_session_images(
    db: Database,
    session_id: str,
    requested_count: int | None = None,
    all_remaining: bool = False,
) -> dict[str, Any]:
    with db.write_tx() as conn:
        sess = conn.execute(
            "SELECT campaign_id FROM sessions WHERE id = ?", (session_id,)
        ).fetchone()
        if sess is None:
            raise KeyError("Unknown labeling session.")
        if all_remaining:
            total = int(
                conn.execute(
                    "SELECT COUNT(*) FROM campaign_images WHERE campaign_id = ?",
                    (sess["campaign_id"],),
                ).fetchone()[0]
            )
            count = max(1, total)
        else:
            if requested_count is None or requested_count < 1:
                raise ValueError("requested_count must be at least 1.")
            count = int(requested_count)
        allocation = allocate_images_for_session_in_tx(conn, session_id, count)
        coverage = compute_campaign_coverage_in_tx(conn, sess["campaign_id"])
    return {"allocation": allocation, "coverage": coverage}


def available_count(db: Database, session: dict, queue: list[dict]) -> int:
    with db.read_conn() as conn:
        state = _load_campaign_state_in_tx(conn, session["campaign_id"])
        allow_overlap = bool(state["campaign"]["allow_overlap"])
        excluded = _excluded_ids_for_session(
            conn,
            session["id"],
            session["campaign_id"],
            session["labeler_key"],
            allow_overlap=allow_overlap,
        )
        if allow_overlap:
            return max(0, len(state["images"]) - len(excluded))
        buckets = rank_candidates(state, session["labeler_key"], excluded)
        return sum(
            len(buckets[k])
            for k in (
                "anchors",
                "irr_ready",
                "untouched_single",
                "untouched_irr",
                "irr_other",
            )
        )
