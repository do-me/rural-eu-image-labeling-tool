"""Read-only live analytics and export queries over the SQLite WAL database."""

from __future__ import annotations

import json
import statistics
from collections import Counter
from typing import Any

from app import db_campaigns
from app.db import Database, row_to_annotation
from app.taxonomy import feature_exclusions


def campaign_rules(conn, campaign_id=None):
    rules = {}
    for cid, raw in conn.execute(
        "SELECT id,taxonomy_json FROM campaigns WHERE ? IS NULL OR id=?",
        (campaign_id, campaign_id),
    ):
        taxonomy = json.loads(raw)
        rules[cid] = (str(taxonomy.get("version", "")), feature_exclusions(taxonomy))
    return rules


def fetch_all_annotations(conn, campaign_id=None, include_drafts=False):
    from app.db_annotations import read_draft

    where = "WHERE s.campaign_id=?" if campaign_id else ""
    params = (campaign_id,) if campaign_id else ()
    rules = campaign_rules(conn, campaign_id)
    out = []
    tables = ["annotations", "annotation_drafts"] if include_drafts else ["annotations"]
    for table in tables:
        rows = conn.execute(
            f"""
            SELECT a.*, s.campaign_id,s.labeler_key,s.labeler_name,s.attempt_no,
                c.name AS campaign_name,ci.blind_id,ci.public_id,ci.original_filename,ci.batch,ci.seq AS image_seq,
                ci.is_anchor,ci.license_info,
                sa.allocation_kind,sa.released_at,ci.sha256 AS source_sha256
            FROM {table} a JOIN sessions s ON s.id=a.session_id
            JOIN campaigns c ON c.id=s.campaign_id JOIN campaign_images ci ON ci.id=a.image_id
            LEFT JOIN session_assignments sa ON sa.session_id=a.session_id AND sa.image_id=a.image_id
            {where} ORDER BY s.campaign_id,s.labeler_key,s.attempt_no,ci.seq""",
            params,
        )
        for row in rows:
            item = (
                read_draft(row)
                if table == "annotation_drafts"
                else row_to_annotation(row)
            )
            for key in (
                "allocation_kind",
                "released_at",
                "source_sha256",
                "session_id",
                "campaign_id",
                "labeler_key",
                "labeler_name",
                "attempt_no",
                "campaign_name",
                "blind_id",
                "public_id",
                "original_filename",
                "batch",
                "image_seq",
                "license_info",
            ):
                item[key] = row[key]
            item["is_anchor"] = bool(row["is_anchor"])
            version, excluded = rules[row["campaign_id"]]
            item["taxonomy_version"] = version
            item["layer1_code_count"] = len(set(item["labels"]) - excluded)
            out.append(item)
    return out


def _new_labeler_entry(
    labeler_key: str,
    labeler_name: str,
    last_saved_at: str | None,
    last_activity_at: str | None,
) -> dict[str, Any]:
    return {
        "labeler_key": labeler_key,
        "labeler_name": labeler_name,
        "labels_saved": 0,
        "draft_count": 0,
        "unique_images": set(),
        "attempts": set(),
        "assigned_image_ids": set(),
        "unfinished_image_ids": set(),
        "unfinished_session_ids": set(),
        "elapsed_ms": [],
        "last_saved_at": last_saved_at,
        "last_activity_at": last_activity_at,
    }


def _seed_labelers_from_sessions(
    session_rows: list[Any], assign_rows: list[Any]
) -> dict[str, dict[str, Any]]:
    labeler_agg: dict[str, dict[str, Any]] = {}
    sess_to_lk: dict[str, str] = {}
    for sr in session_rows:
        lk = sr["labeler_key"]
        sess_to_lk[sr["id"]] = lk
        entry = labeler_agg.setdefault(
            lk,
            _new_labeler_entry(lk, sr["labeler_name"], None, sr["last_activity_at"]),
        )
        entry["attempts"].add((sr["campaign_id"], int(sr["attempt_no"])))
        entry["draft_count"] += int(sr["draft_count"])
        if sr["last_activity_at"] > (entry["last_activity_at"] or ""):
            entry["last_activity_at"] = sr["last_activity_at"]
    for ar in assign_rows:
        lk = sess_to_lk.get(ar["session_id"])
        if not lk:
            continue
        entry = labeler_agg[lk]
        entry["assigned_image_ids"].add((ar["session_id"], ar["image_id"]))
        if ar["status"] == "assigned" and not ar["has_annotation"]:
            entry["unfinished_image_ids"].add((ar["session_id"], ar["image_id"]))
            entry["unfinished_session_ids"].add(ar["session_id"])
    return labeler_agg


def _elapsed_stats_sec(elapsed_ms: list[int]) -> tuple[float, float, float]:
    if not elapsed_ms:
        return 0.0, 0.0, 0.0
    ordered = sorted(elapsed_ms)
    med = round(statistics.median(ordered) / 1000.0, 1)
    mean = round(statistics.fmean(ordered) / 1000.0, 1)
    p90_idx = min(len(ordered) - 1, max(0, int(0.9 * (len(ordered) - 1) + 0.5)))
    p90 = round(ordered[p90_idx] / 1000.0, 1)
    return med, mean, p90


def _finalize_labelers_summary(
    labeler_agg: dict[str, dict[str, Any]], total_images: int
) -> list[dict[str, Any]]:
    out = []
    for entry in labeler_agg.values():
        uniq = len(entry["unique_images"])
        med_s, mean_s, p90_s = _elapsed_stats_sec(entry["elapsed_ms"])
        out.append(
            {
                "labeler_key": entry["labeler_key"],
                "labeler_name": entry["labeler_name"],
                "labels_saved": entry["labels_saved"],
                "draft_count": entry["draft_count"],
                "unique_images": uniq,
                "assigned_images": len(entry["assigned_image_ids"]),
                "unfinished_images": len(entry["unfinished_image_ids"]),
                "unfinished_sessions": len(entry["unfinished_session_ids"]),
                "completion_pct": min(
                    100.0,
                    round(
                        100.0
                        * entry["labels_saved"]
                        / max(1, len(entry["assigned_image_ids"])),
                        1,
                    ),
                ),
                "campaign_coverage_pct": min(
                    100.0, round((100.0 * uniq) / max(total_images, 1), 1)
                ),
                "attempts": len(entry["attempts"]),
                "median_sec": med_s,
                "mean_sec": mean_s,
                "p90_sec": p90_s,
                "last_saved_at": entry["last_saved_at"],
                "last_activity_at": entry["last_activity_at"],
            }
        )
    out.sort(
        key=lambda x: (
            -x["labels_saved"],
            -x["assigned_images"],
            x["labeler_name"].casefold(),
        )
    )
    return out


def _aggregate_annotations(
    ann_rows: list[Any],
    session_rows: list[Any],
    assign_rows: list[Any],
    total_images: int,
    rules: dict,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    stage0_counts: Counter[str] = Counter()
    feature_counts: Counter[str] = Counter()
    daily_counts: Counter[str] = Counter()
    image_raters: dict[str, set[str]] = {}
    elapsed_values: list[int] = []
    labeler_agg = _seed_labelers_from_sessions(session_rows, assign_rows)
    flagged_count = 0

    for r in ann_rows:
        stage0_counts[r["stage0_usability"]] += 1
        if r["flagged_uncertain"]:
            flagged_count += 1
        ms = int(r["elapsed_ms"] or 0)
        if 0 < ms <= 600_000:
            elapsed_values.append(ms)
        daily_counts[str(r["updated_at"])[:10]] += 1
        image_raters.setdefault(r["image_id"], set()).add(r["labeler_key"])
        for code in json.loads(r["labels_json"]).keys() - rules[r["campaign_id"]][1]:
            feature_counts[code] += 1

        entry = labeler_agg.setdefault(
            r["labeler_key"],
            _new_labeler_entry(
                r["labeler_key"], r["labeler_name"], r["updated_at"], r["updated_at"]
            ),
        )
        entry["labels_saved"] += 1
        entry["unique_images"].add(r["image_id"])
        entry["attempts"].add((r["campaign_id"], int(r["attempt_no"])))
        if 0 < ms <= 600_000:
            entry["elapsed_ms"].append(ms)
        if not entry["last_saved_at"] or r["updated_at"] > entry["last_saved_at"]:
            entry["last_saved_at"] = r["updated_at"]

    return _finalize_labelers_summary(labeler_agg, total_images), {
        "stage0_counts": stage0_counts,
        "feature_counts": feature_counts,
        "daily_counts": daily_counts,
        "image_raters": image_raters,
        "elapsed_values": elapsed_values,
        "flagged_count": flagged_count,
    }


def get_admin_stats(db: Database, campaign_id: str | None = None) -> dict[str, Any]:
    where_a = "WHERE a.campaign_id = ?" if campaign_id else ""
    where_s = "WHERE s.campaign_id = ?" if campaign_id else ""
    where_sa = "WHERE sa.campaign_id = ?" if campaign_id else ""
    where_ci = "WHERE campaign_id = ?" if campaign_id else ""
    params = (campaign_id,) if campaign_id else ()

    with db.read_conn() as conn:
        conn.execute("BEGIN DEFERRED")
        try:
            rules = campaign_rules(conn, campaign_id)
            campaigns = db_campaigns.list_campaigns_in_conn(conn, active_only=False)
            total_images = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM campaign_images {where_ci}", params
                ).fetchone()[0]
            )
            total_events = int(
                conn.execute(
                    f"SELECT COUNT(*) FROM annotation_events {where_ci}", params
                ).fetchone()[0]
            )
            ann_rows = conn.execute(
                f"""
                SELECT a.campaign_id, a.attempt_no, a.labeler_key, a.labeler_name,
                       a.image_id, a.stage0_usability, a.labels_json,
                       a.flagged_uncertain, a.elapsed_ms, a.updated_at
                FROM annotations a {where_a}
                {"AND" if where_a else "WHERE"} a.status = 'submitted'
                """,
                params,
            ).fetchall()
            session_rows = conn.execute(
                f"""
                SELECT s.id, s.campaign_id, s.attempt_no, s.labeler_key, s.labeler_name,
                       s.last_activity_at,
                       (SELECT COUNT(*) FROM annotation_drafts d WHERE d.session_id = s.id) AS draft_count
                FROM sessions s {where_s}
                {"AND" if where_s else "WHERE"} NOT EXISTS (
                    SELECT 1 FROM annotation_events e
                    WHERE e.session_id = s.id AND e.action = 'delete'
                )
                AND NOT EXISTS (
                    SELECT 1 FROM session_assignments sa_del
                    WHERE sa_del.session_id = s.id AND sa_del.allocation_kind = 'admin_deleted'
                )
                """,
                params,
            ).fetchall()
            assign_rows = conn.execute(
                f"""
                SELECT sa.session_id, sa.image_id, sa.status,
                       CASE WHEN a.image_id IS NOT NULL THEN 1 ELSE 0 END AS has_annotation
                FROM session_assignments sa
                LEFT JOIN annotations a
                  ON a.session_id = sa.session_id AND a.image_id = sa.image_id AND a.status = 'submitted'
                {where_sa}
                  {"AND" if where_sa else "WHERE"} sa.status IN ('assigned', 'completed')
                """,
                params,
            ).fetchall()
        finally:
            if conn.in_transaction:
                conn.execute("ROLLBACK")

    scoped_campaigns = (
        [c for c in campaigns if c["id"] == campaign_id] if campaign_id else campaigns
    )
    labelers_summary, meta = _aggregate_annotations(
        ann_rows, session_rows, assign_rows, total_images, rules
    )
    image_raters = meta["image_raters"]
    elapsed = meta["elapsed_values"]
    backups = sorted(db.backups_dir.glob("annotations_*.sqlite"))

    untouched_total = sum(int(c["untouched_images"]) for c in scoped_campaigns)
    leased_total = sum(int(c["leased_in_progress"]) for c in scoped_campaigns)
    stale_total = sum(int(c["stale_leased_images"]) for c in scoped_campaigns)
    reclaimable_total = sum(
        int(c["reclaimable_stale_leases"]) for c in scoped_campaigns
    )
    irr_target_total = sum(int(c["irr_target_images"]) for c in scoped_campaigns)
    irr_done_total = sum(int(c["irr_completed_images"]) for c in scoped_campaigns)
    anchor_target_total = sum(
        int(c.get("anchor_target_images", 0)) for c in scoped_campaigns
    )
    anchor_done_total = sum(
        int(c.get("anchor_ratings_done", 0)) for c in scoped_campaigns
    )
    med_sec, mean_sec, p90_sec = _elapsed_stats_sec(elapsed)

    return {
        "campaign_filter": campaign_id,
        "summary": {
            "campaign_count": len(campaigns),
            "total_images": total_images,
            "total_labels": len(ann_rows),
            "total_events": total_events,
            "unique_labeled_images": len(image_raters),
            "untouched_images": untouched_total,
            "leased_in_progress": leased_total,
            "stale_leased_images": stale_total,
            "reclaimable_stale_leases": reclaimable_total,
            "double_coded_images": sum(
                1 for raters in image_raters.values() if len(raters) >= 2
            ),
            "irr_target_images": irr_target_total,
            "irr_completed_images": irr_done_total,
            "anchor_target_images": anchor_target_total,
            "anchor_ratings_done": anchor_done_total,
            "coverage_pct": round((100.0 * len(image_raters)) / max(total_images, 1), 1)
            if total_images
            else 0.0,
            "unique_labelers": len(labelers_summary),
            "flagged_uncertain": meta["flagged_count"],
            "median_sec_per_image": med_sec,
            "mean_sec_per_image": mean_sec,
            "p90_sec_per_image": p90_sec,
            "backup_count": len(backups),
            "backup_every_n_saves": db.backup_every_n_saves,
            "latest_backup": backups[-1].name if backups else None,
        },
        "campaigns": campaigns,
        "labelers": labelers_summary,
        "stage0_distribution": [
            {"code": k, "count": v} for k, v in meta["stage0_counts"].most_common()
        ],
        "top_features": [
            {"code": k, "count": v} for k, v in meta["feature_counts"].most_common(15)
        ],
        "daily_activity": [
            {"date": d, "count": meta["daily_counts"][d]}
            for d in sorted(meta["daily_counts"].keys())[-30:]
        ],
    }
