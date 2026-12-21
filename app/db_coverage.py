"""Grouped read-only campaign coverage queries over SQLite."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.db_assignments import stale_cutoff_iso


def _fetch_done_stats(
    conn: sqlite3.Connection, campaign_ids: list[str], placeholders: str
) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    rows = conn.execute(
        f"""
        SELECT sub.campaign_id,
               COUNT(*) AS covered,
               SUM(CASE WHEN sub.rater_cnt >= 2 THEN 1 ELSE 0 END) AS double_coded,
               SUM(CASE WHEN sub.rater_cnt >= 2 AND (ci.requires_double_annotation != 0 OR ci.target_raters >= 2) AND ci.is_anchor = 0 THEN 1 ELSE 0 END) AS irr_completed,
               SUM(CASE WHEN ci.is_anchor != 0 THEN sub.rater_cnt ELSE 0 END) AS anchor_ratings_done
        FROM (
            SELECT campaign_id, image_id, COUNT(DISTINCT labeler_key) AS rater_cnt
            FROM annotations WHERE campaign_id IN ({placeholders}) AND status = 'submitted'
            GROUP BY campaign_id, image_id
        ) sub
        JOIN campaign_images ci ON ci.id = sub.image_id
        GROUP BY sub.campaign_id
        """,
        tuple(campaign_ids),
    ).fetchall()
    for r in rows:
        out[r["campaign_id"]] = {
            "covered": int(r["covered"]),
            "double_coded": int(r["double_coded"] or 0),
            "irr_completed": int(r["irr_completed"] or 0),
            "anchor_ratings_done": int(r["anchor_ratings_done"] or 0),
        }
    return out


def _fetch_active_lease_sets(
    conn: sqlite3.Connection,
    campaign_ids: list[str],
    placeholders: str,
    camps: dict[str, dict[str, Any]],
) -> tuple[dict[str, set[str]], dict[str, set[str]], dict[str, int]]:
    fresh_uncovered: dict[str, set[str]] = {cid: set() for cid in campaign_ids}
    stale_uncovered: dict[str, set[str]] = {cid: set() for cid in campaign_ids}
    reclaimable: dict[str, int] = {cid: 0 for cid in campaign_ids}
    rows = conn.execute(
        f"""
        SELECT sa.campaign_id, sa.image_id, s.last_activity_at,
               CASE WHEN a_sess.image_id IS NOT NULL THEN 1 ELSE 0 END AS sess_done,
               CASE WHEN a_any.image_id IS NOT NULL THEN 1 ELSE 0 END AS img_covered
        FROM session_assignments sa
        JOIN sessions s ON s.id = sa.session_id
        LEFT JOIN annotations a_sess
          ON a_sess.session_id = sa.session_id AND a_sess.image_id = sa.image_id AND a_sess.status = 'submitted'
        LEFT JOIN (
            SELECT DISTINCT campaign_id, image_id FROM annotations WHERE campaign_id IN ({placeholders}) AND status = 'submitted'
        ) a_any ON a_any.campaign_id = sa.campaign_id AND a_any.image_id = sa.image_id
        WHERE sa.campaign_id IN ({placeholders}) AND sa.status = 'assigned'
        """,
        tuple(campaign_ids) + tuple(campaign_ids),
    ).fetchall()
    for r in rows:
        cid = r["campaign_id"]
        is_stale = str(r["last_activity_at"] or "") < camps[cid]["stale_cutoff"]
        if is_stale and not r["sess_done"]:
            reclaimable[cid] += 1
        if not r["img_covered"]:
            target_set = stale_uncovered[cid] if is_stale else fresh_uncovered[cid]
            target_set.add(r["image_id"])
    return fresh_uncovered, stale_uncovered, reclaimable


def compute_campaigns_coverage_map_in_tx(
    conn: sqlite3.Connection, campaign_ids: list[str]
) -> dict[str, dict[str, Any]]:
    """Compute coverage metrics for multiple campaigns in one read transaction via grouped SQL."""
    if not campaign_ids:
        return {}
    placeholders = ",".join("?" for _ in campaign_ids)
    camps = {
        r["id"]: {
            "lease_ttl_hours": int(r["lease_ttl_hours"]),
            "default_batch_size": int(r["default_batch_size"]),
            "stale_cutoff": stale_cutoff_iso(int(r["lease_ttl_hours"])),
        }
        for r in conn.execute(
            f"SELECT id, default_batch_size, lease_ttl_hours FROM campaigns WHERE id IN ({placeholders})",
            tuple(campaign_ids),
        ).fetchall()
    }
    totals = {
        r["campaign_id"]: (
            int(r["total_images"]),
            int(r["irr_target_images"] or 0),
            int(r["anchor_target_images"] or 0),
        )
        for r in conn.execute(
            f"SELECT campaign_id, COUNT(*) AS total_images, "
            f"SUM(CASE WHEN (requires_double_annotation != 0 OR target_raters >= 2) AND is_anchor = 0 THEN 1 ELSE 0 END) AS irr_target_images, "
            f"SUM(CASE WHEN is_anchor != 0 THEN 1 ELSE 0 END) AS anchor_target_images "
            f"FROM campaign_images WHERE campaign_id IN ({placeholders}) GROUP BY campaign_id",
            tuple(campaign_ids),
        ).fetchall()
    }
    done_stats = _fetch_done_stats(conn, campaign_ids, placeholders)
    fresh_uncov, stale_uncov, reclaimable = _fetch_active_lease_sets(
        conn, campaign_ids, placeholders, camps
    )

    out: dict[str, dict[str, Any]] = {}
    for cid in campaign_ids:
        total, irr_target, anchor_target = totals.get(cid, (0, 0, 0))
        ds = done_stats.get(cid, {})
        covered = ds.get("covered", 0)
        leased = len(fresh_uncov[cid])
        untouched = max(0, total - covered - leased)
        out[cid] = {
            "total_images": total,
            "covered_images": covered,
            "uncovered_images": max(0, total - covered),
            "untouched_images": untouched,
            "leased_in_progress": leased,
            "stale_leased_images": len(stale_uncov[cid] - fresh_uncov[cid]),
            "reclaimable_stale_leases": reclaimable[cid],
            "double_coded_images": ds.get("double_coded", 0),
            "irr_target_images": irr_target,
            "irr_completed_images": ds.get("irr_completed", 0),
            "anchor_target_images": anchor_target,
            "anchor_ratings_done": ds.get("anchor_ratings_done", 0),
            "coverage_pct": round((100.0 * covered) / max(total, 1), 1)
            if total
            else 0.0,
            "lease_ttl_hours": camps[cid]["lease_ttl_hours"],
            "default_batch_size": camps[cid]["default_batch_size"],
        }
    return out
