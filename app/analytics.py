"""Read-only live analytics and export queries over the SQLite WAL database."""

from __future__ import annotations

import json
import statistics
from collections import Counter
from typing import Any

from app.db import Database, row_to_annotation


def fetch_all_annotations(
    db: Database, campaign_id: str | None = None
) -> list[dict[str, Any]]:
    where = "WHERE a.campaign_id = ?" if campaign_id else ""
    params = (campaign_id,) if campaign_id else ()
    with db.read_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT a.*, c.name AS campaign_name, ci.original_filename AS original_filename,
                   ci.seq AS image_seq
            FROM annotations a
            JOIN campaigns c ON c.id = a.campaign_id
            JOIN campaign_images ci ON ci.id = a.image_id
            {where}
            ORDER BY a.campaign_id ASC, a.labeler_key ASC, a.attempt_no ASC, ci.seq ASC
            """,
            params,
        ).fetchall()
    out = []
    for r in rows:
        item = row_to_annotation(r)
        item["campaign_name"] = r["campaign_name"]
        item["original_filename"] = r["original_filename"]
        item["image_seq"] = int(r["image_seq"])
        out.append(item)
    return out


def fetch_all_events(
    db: Database, campaign_id: str | None = None
) -> list[dict[str, Any]]:
    where = "WHERE campaign_id = ?" if campaign_id else ""
    params = (campaign_id,) if campaign_id else ()
    with db.read_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM annotation_events {where} ORDER BY event_id ASC",
            params,
        ).fetchall()
    return [
        {
            "event_id": int(r["event_id"]),
            "client_request_id": r["client_request_id"],
            "campaign_id": r["campaign_id"],
            "session_id": r["session_id"],
            "attempt_no": int(r["attempt_no"]),
            "labeler_key": r["labeler_key"],
            "labeler_name": r["labeler_name"],
            "image_id": r["image_id"],
            "blind_id": r["blind_id"],
            "action": r["action"],
            "revision": int(r["revision"]),
            "payload": json.loads(r["payload_json"]),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def _aggregate_annotations(
    ann_rows: list[Any], total_images: int
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    stage0_counts: Counter[str] = Counter()
    feature_counts: Counter[str] = Counter()
    daily_counts: Counter[str] = Counter()
    image_raters: dict[str, set[str]] = {}
    elapsed_values: list[int] = []
    labeler_agg: dict[str, dict[str, Any]] = {}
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
        for code in json.loads(r["labels_json"]).keys():
            feature_counts[code] += 1

        lk = r["labeler_key"]
        entry = labeler_agg.setdefault(
            lk,
            {
                "labeler_name": r["labeler_name"],
                "labels_saved": 0,
                "unique_images": set(),
                "attempts": set(),
                "elapsed_ms": [],
                "last_saved_at": r["updated_at"],
            },
        )
        entry["labels_saved"] += 1
        entry["unique_images"].add(r["image_id"])
        entry["attempts"].add((r["campaign_id"], int(r["attempt_no"])))
        if 0 < ms <= 600_000:
            entry["elapsed_ms"].append(ms)
        if r["updated_at"] > entry["last_saved_at"]:
            entry["last_saved_at"] = r["updated_at"]

    labelers_summary = []
    for entry in labeler_agg.values():
        uniq = len(entry["unique_images"])
        med_s = (
            round(statistics.median(entry["elapsed_ms"]) / 1000.0, 1)
            if entry["elapsed_ms"]
            else 0.0
        )
        labelers_summary.append(
            {
                "labeler_name": entry["labeler_name"],
                "labels_saved": entry["labels_saved"],
                "unique_images": uniq,
                "completion_pct": min(
                    100.0, round((100.0 * uniq) / max(total_images, 1), 1)
                ),
                "attempts": len(entry["attempts"]),
                "median_sec": med_s,
                "last_saved_at": entry["last_saved_at"],
            }
        )
    labelers_summary.sort(
        key=lambda x: (-x["labels_saved"], x["labeler_name"].casefold())
    )

    return labelers_summary, {
        "stage0_counts": stage0_counts,
        "feature_counts": feature_counts,
        "daily_counts": daily_counts,
        "image_raters": image_raters,
        "elapsed_values": elapsed_values,
        "flagged_count": flagged_count,
    }


def get_admin_stats(db: Database, campaign_id: str | None = None) -> dict[str, Any]:
    campaigns = db.list_campaigns(active_only=False)
    where_a = "WHERE a.campaign_id = ?" if campaign_id else ""
    where_ci = "WHERE campaign_id = ?" if campaign_id else ""
    params = (campaign_id,) if campaign_id else ()

    with db.read_conn() as conn:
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
            """,
            params,
        ).fetchall()

    labelers_summary, meta = _aggregate_annotations(ann_rows, total_images)
    image_raters = meta["image_raters"]
    elapsed = meta["elapsed_values"]
    backups = sorted(db.backups_dir.glob("annotations_*.sqlite"))

    return {
        "campaign_filter": campaign_id,
        "summary": {
            "campaign_count": len(campaigns),
            "total_images": total_images,
            "total_labels": len(ann_rows),
            "total_events": total_events,
            "unique_labeled_images": len(image_raters),
            "double_coded_images": sum(
                1 for raters in image_raters.values() if len(raters) >= 2
            ),
            "unique_labelers": len(labelers_summary),
            "flagged_uncertain": meta["flagged_count"],
            "median_sec_per_image": round(statistics.median(elapsed) / 1000.0, 1)
            if elapsed
            else 0.0,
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
