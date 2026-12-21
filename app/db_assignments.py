"""Atomic dynamic batch allocation, coverage scheduling, and lease reclamation."""

from __future__ import annotations

import secrets
import sqlite3
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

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
        "SELECT id, seq, requires_double_annotation, priority FROM campaign_images "
        "WHERE campaign_id = ? ORDER BY seq ASC",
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

    for im in images:
        iid = im["id"]
        done_n = len(done_raters.get(iid, set()))
        fresh_n = len(fresh_claims.get(iid, set()))
        stale_n = len(stale_claims.get(iid, set()))
        is_irr = bool(im["requires_double_annotation"])

        if is_irr:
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
        "coverage_pct": round((100.0 * covered) / max(total, 1), 1) if total else 0.0,
        "lease_ttl_hours": int(state["campaign"]["lease_ttl_hours"]),
        "default_batch_size": int(state["campaign"]["default_batch_size"]),
    }


def get_campaign_coverage(db: Database, campaign_id: str) -> dict[str, Any]:
    with db.read_conn() as conn:
        return compute_campaign_coverage_in_tx(conn, campaign_id)


def _rank_candidates(
    state: dict[str, Any],
    labeler_key: str,
    excluded_ids: set[str],
) -> tuple[
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
    list[tuple[Any, ...]],
]:
    done_raters = state["done_raters"]
    fresh_claims = state["fresh_claims"]
    stale_claims = state["stale_claims"]

    tier_irr_ready: list[tuple[Any, ...]] = []
    tier_untouched: list[tuple[Any, ...]] = []
    tier_irr_other: list[tuple[Any, ...]] = []
    tier_in_progress: list[tuple[Any, ...]] = []
    tier_extra: list[tuple[Any, ...]] = []

    for im in state["images"]:
        iid = im["id"]
        if iid in excluded_ids:
            continue
        seq = int(im["seq"])
        neg_prio = -float(im["priority"] or 0.0)
        target = 2 if im["requires_double_annotation"] else 1
        raters = done_raters.get(iid, set())
        done_n = len(raters)
        me_prev = 1 if labeler_key in raters else 0
        other_fresh_map = {
            k: v for k, v in fresh_claims.get(iid, {}).items() if k != labeler_key
        }
        fresh_other = len(other_fresh_map)
        stale_other = len(stale_claims.get(iid, set()) - {labeler_key})

        if me_prev == 1:
            # Same labeler cannot increase distinct-rater coverage; sort behind unseen items
            tier_extra.append((me_prev, done_n, fresh_other, neg_prio, seq, iid))
        elif done_n == 0 and fresh_other == 0:
            tier_untouched.append(
                (1 if stale_other > 0 else 0, neg_prio, me_prev, seq, iid)
            )
        elif target >= 2 and done_n == 1 and fresh_other == 0:
            tier_irr_ready.append((1 if stale_other > 0 else 0, neg_prio, seq, iid))
        elif done_n > 0 and (done_n + fresh_other) < target:
            tier_irr_other.append((me_prev, done_n, neg_prio, seq, iid))
        elif done_n < target:
            oldest = min(other_fresh_map.values()) if other_fresh_map else ""
            tier_in_progress.append(
                (me_prev, done_n, fresh_other, neg_prio, oldest, seq, iid)
            )
        else:
            tier_extra.append((me_prev, done_n, fresh_other, neg_prio, seq, iid))

    tier_irr_ready.sort()
    tier_untouched.sort()
    tier_irr_other.sort()
    tier_in_progress.sort()
    tier_extra.sort()
    return (
        tier_irr_ready,
        tier_untouched,
        tier_irr_other,
        tier_in_progress,
        tier_extra,
    )


def _select_prioritized_ids(
    count: int,
    tier_irr_ready: list[tuple[Any, ...]],
    tier_untouched: list[tuple[Any, ...]],
    tier_irr_other: list[tuple[Any, ...]],
    tier_in_progress: list[tuple[Any, ...]],
    tier_extra: list[tuple[Any, ...]],
) -> tuple[list[str], dict[str, str]]:
    chosen: list[str] = []
    kinds: dict[str, str] = {}

    def take(items: list[tuple[Any, ...]], limit: int, bucket: str) -> int:
        taken = 0
        for row in items[: max(0, limit)]:
            chosen.append(str(row[-1]))
            kinds[chosen[-1]] = bucket
            taken += 1
        return taken

    # Interleave up to 20% connected IRR anchor images before filling untouched pool
    irr_first_cap = (
        min(len(tier_irr_ready), max(1, count // 5))
        if (tier_irr_ready and tier_untouched)
        else len(tier_irr_ready)
    )
    irr_used = take(tier_irr_ready, min(count, irr_first_cap), "irr_overlap")
    take(tier_untouched, count - len(chosen), "untouched")
    if len(chosen) < count and irr_used < len(tier_irr_ready):
        take(tier_irr_ready[irr_used:], count - len(chosen), "irr_overlap")
    if len(chosen) < count:
        take(tier_irr_other, count - len(chosen), "irr_overlap")
    if len(chosen) < count:
        take(tier_in_progress, count - len(chosen), "shared_in_progress")
    if len(chosen) < count:
        take(tier_extra, count - len(chosen), "extra_overlap")

    return chosen, kinds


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

    state = _load_campaign_state_in_tx(conn, sess["campaign_id"])
    if not state["campaign"]["is_active"]:
        raise CampaignInactiveError(
            "This campaign is archived and no longer accepts allocations."
        )

    existing_rows = conn.execute(
        "SELECT image_id, status FROM session_assignments WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    excluded = {
        r["image_id"] for r in existing_rows if r["status"] in ("assigned", "completed")
    }
    for r in conn.execute(
        "SELECT image_id FROM annotations WHERE session_id = ? AND status = 'submitted'",
        (session_id,),
    ).fetchall():
        excluded.add(r["image_id"])

    count = max(1, int(requested_count))
    tiers = _rank_candidates(state, sess["labeler_key"], excluded)
    if not state["campaign"]["allow_overlap"]:
        tiers = (*tiers[:3], [], [])
    chosen_ids, kinds = _select_prioritized_ids(count, *tiers)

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
        secrets.SystemRandom().shuffle(chosen_ids)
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
    total_assigned = len(excluded) + len(chosen_ids)
    campaign_total = len(state["images"])
    return {
        "allocated_count": len(chosen_ids),
        "allocated_image_ids": [public_ids[i] for i in chosen_ids],
        "total_assigned": total_assigned,
        "campaign_total": campaign_total,
        "remaining_available": sum(len(t) for t in tiers) - len(chosen_ids),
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
        if state["campaign"]["allow_overlap"]:
            return max(0, len(state["images"]) - len(queue))
        excluded = {
            r[0]
            for r in conn.execute(
                "SELECT image_id FROM session_assignments WHERE session_id=? AND status!='released'",
                (session["id"],),
            )
        }
        tiers = _rank_candidates(state, session["labeler_key"], excluded)
        return sum(len(t) for t in tiers[:3])
