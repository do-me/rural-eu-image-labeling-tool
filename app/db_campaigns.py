"""Campaign and image queries over SQLite."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from app.db_coverage import compute_campaigns_coverage_map_in_tx
from app.db_schema import utc_now_iso

if TYPE_CHECKING:
    from app.db import Database


def _normalize_image_flags(im: dict[str, Any]) -> tuple[int, int, int]:
    """Return synchronized (requires_double_annotation, is_anchor, target_raters)."""
    is_anchor = 1 if im.get("is_anchor") else 0
    raw_target = max(1, min(100, int(im.get("target_raters") or 1)))
    if is_anchor:
        return 0, 1, raw_target
    req_dbl = 1 if (im.get("requires_double_annotation") or raw_target >= 2) else 0
    return req_dbl, 0, max(2 if req_dbl else 1, raw_target)


def create_campaign(
    db: Database,
    campaign_id: str,
    name: str,
    description: str,
    taxonomy: dict[str, Any],
    images: list[dict[str, Any]],
    default_batch_size: int = 200,
    lease_ttl_hours: int = 72,
    allow_overlap: bool = False,
) -> dict[str, Any]:
    now = utc_now_iso()
    batch_size = max(1, min(10_000, int(default_batch_size)))
    ttl_hours = max(1, min(720, int(lease_ttl_hours)))
    with db.write_tx() as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, description, taxonomy_json, is_active, "
            "default_batch_size, lease_ttl_hours, created_at, allow_overlap) "
            "VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)",
            (
                campaign_id,
                name,
                description,
                json.dumps(taxonomy, ensure_ascii=False),
                batch_size,
                ttl_hours,
                now,
                allow_overlap,
            ),
        )
        normalized_rows = []
        irr_count = 0
        for im in images:
            req_dbl, is_anchor, target = _normalize_image_flags(im)
            if req_dbl and not is_anchor:
                irr_count += 1
            normalized_rows.append(
                (
                    im["id"],
                    campaign_id,
                    int(im["seq"]),
                    im["blind_id"],
                    im["original_filename"],
                    im["stored_relpath"],
                    int(im.get("batch", 1)),
                    req_dbl,
                    is_anchor,
                    target,
                    float(im.get("priority", 0.0)),
                    str(im.get("license_info") or "")[:240],
                    im["sha256"],
                    int(im.get("width", 0)),
                    int(im.get("height", 0)),
                    now,
                    im.get("media_sha256"),
                )
            )
        conn.executemany(
            "INSERT INTO campaign_images (id, campaign_id, seq, blind_id, original_filename, "
            "stored_relpath, batch, requires_double_annotation, is_anchor, target_raters, "
            "priority, license_info, sha256, width, height, created_at, public_id, media_sha256) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, lower(hex(randomblob(16))), ?)",
            normalized_rows,
        )
    return {
        "id": campaign_id,
        "name": name,
        "description": description,
        "image_count": len(images),
        "irr_image_count": irr_count,
        "anchor_image_count": sum(1 for im in images if im.get("is_anchor")),
        "default_batch_size": batch_size,
        "lease_ttl_hours": ttl_hours,
        "is_active": True,
        "created_at": now,
    }


def count_campaigns(db: Database) -> int:
    with db.read_conn() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0])


def list_campaigns_in_conn(conn: Any, active_only: bool = True) -> list[dict[str, Any]]:
    where = "WHERE c.is_active = 1" if active_only else ""
    rows = conn.execute(
        f"""
        SELECT c.id, c.name, c.description, c.is_active, c.default_batch_size,
               c.lease_ttl_hours, c.created_at,c.allow_overlap,
               (SELECT COUNT(*) FROM session_assignments sa WHERE sa.campaign_id=c.id AND sa.allocation_kind IN ('extra_overlap','shared_in_progress') AND sa.status != 'released') AS extra_assignments,
               (SELECT COUNT(*) FROM campaign_images ci WHERE ci.campaign_id = c.id) AS image_count,
               (SELECT COUNT(*) FROM annotations a WHERE a.campaign_id = c.id AND a.status = 'submitted') AS label_count,
               (SELECT COUNT(DISTINCT s.labeler_key) FROM sessions s
                WHERE s.campaign_id = c.id
                  AND NOT EXISTS (
                      SELECT 1 FROM annotation_events e
                      WHERE e.session_id = s.id AND e.action = 'delete'
                  )
                  AND NOT EXISTS (
                      SELECT 1 FROM session_assignments sa_del
                      WHERE sa_del.session_id = s.id AND sa_del.allocation_kind = 'admin_deleted'
                  )
               ) AS labeler_count
        FROM campaigns c {where} ORDER BY c.created_at DESC, c.id ASC
        """
    ).fetchall()
    cov_map = compute_campaigns_coverage_map_in_tx(conn, [r["id"] for r in rows])
    out = []
    for r in rows:
        cov = cov_map[r["id"]]
        out.append(
            {
                "id": r["id"],
                "name": r["name"],
                "description": r["description"],
                "is_active": bool(r["is_active"]),
                "default_batch_size": int(r["default_batch_size"]),
                "lease_ttl_hours": int(r["lease_ttl_hours"]),
                "created_at": r["created_at"],
                "image_count": int(r["image_count"]),
                "label_count": int(r["label_count"]),
                "allow_overlap": bool(r["allow_overlap"]),
                "extra_assignments": r["extra_assignments"],
                "labeler_count": int(r["labeler_count"]),
                "covered_images": cov["covered_images"],
                "uncovered_images": cov["uncovered_images"],
                "untouched_images": cov["untouched_images"],
                "leased_in_progress": cov["leased_in_progress"],
                "stale_leased_images": cov["stale_leased_images"],
                "reclaimable_stale_leases": cov["reclaimable_stale_leases"],
                "irr_target_images": cov["irr_target_images"],
                "irr_completed_images": cov["irr_completed_images"],
                "anchor_target_images": cov["anchor_target_images"],
                "anchor_ratings_done": cov["anchor_ratings_done"],
                "coverage_pct": cov["coverage_pct"],
            }
        )
    return out


def list_campaigns(db: Database, active_only: bool = True) -> list[dict[str, Any]]:
    with db.read_conn() as conn:
        return list_campaigns_in_conn(conn, active_only=active_only)


def set_campaign_active(db: Database, campaign_id: str, is_active: bool) -> bool:
    return update_campaign_settings(db, campaign_id, is_active=is_active)


def update_campaign_settings(
    db: Database,
    campaign_id: str,
    is_active: bool | None = None,
    lease_ttl_hours: int | None = None,
    default_batch_size: int | None = None,
) -> bool:
    updates: list[str] = []
    params: list[Any] = []
    if is_active is not None:
        updates.append("is_active = ?")
        params.append(1 if is_active else 0)
    if lease_ttl_hours is not None:
        updates.append("lease_ttl_hours = ?")
        params.append(max(1, min(720, int(lease_ttl_hours))))
    if default_batch_size is not None:
        updates.append("default_batch_size = ?")
        params.append(max(1, min(10_000, int(default_batch_size))))
    if not updates:
        return False
    params.append(campaign_id)
    with db.write_tx() as conn:
        cur = conn.execute(
            f"UPDATE campaigns SET {', '.join(updates)} WHERE id = ?",
            tuple(params),
        )
        return cur.rowcount > 0


def get_campaign(db: Database, campaign_id: str) -> dict[str, Any] | None:
    with db.read_conn() as conn:
        row = conn.execute(
            "SELECT * FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
    if row is None:
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "description": row["description"],
        "taxonomy": json.loads(row["taxonomy_json"]),
        "is_active": bool(row["is_active"]),
        "default_batch_size": int(row["default_batch_size"]),
        "lease_ttl_hours": int(row["lease_ttl_hours"]),
        "allow_overlap": bool(row["allow_overlap"]),
        "created_at": row["created_at"],
    }


def get_campaign_images(db: Database, campaign_id: str) -> list[dict[str, Any]]:
    with db.read_conn() as conn:
        rows = conn.execute(
            "SELECT id, public_id, seq, blind_id, original_filename, stored_relpath, batch, "
            "requires_double_annotation, is_anchor, target_raters, priority, license_info, "
            "width, height FROM campaign_images "
            "WHERE campaign_id = ? ORDER BY seq ASC",
            (campaign_id,),
        ).fetchall()
    return [
        {
            "image_id": r["id"],
            "public_id": r["public_id"],
            "seq": int(r["seq"]),
            "blind_id": r["blind_id"],
            "original_filename": r["original_filename"],
            "stored_relpath": r["stored_relpath"],
            "batch": int(r["batch"]),
            "requires_double_annotation": bool(r["requires_double_annotation"]),
            "is_anchor": bool(r["is_anchor"]),
            "target_raters": int(r["target_raters"]),
            "priority": float(r["priority"]),
            "license_info": str(r["license_info"] or ""),
            "width": int(r["width"]),
            "height": int(r["height"]),
        }
        for r in rows
    ]


def update_image_priorities(
    db: Database, campaign_id: str, priorities: dict[str, float]
) -> dict[str, int]:
    """Update hidden scheduling priorities by image_id, blind_id, or original_filename."""
    with db.write_tx() as conn:
        exists = conn.execute(
            "SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)
        ).fetchone()
        if exists is None:
            raise KeyError(f"Unknown campaign: {campaign_id}")
        rows = conn.execute(
            "SELECT id, public_id, blind_id, original_filename FROM campaign_images WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchall()
        lookup: dict[str, str] = {}
        for r in rows:
            iid = str(r["id"])
            lookup[iid] = iid
            if r["public_id"]:
                lookup[str(r["public_id"])] = iid
            lookup[str(r["blind_id"])] = iid
            lookup[str(r["original_filename"])] = iid
        updates: list[tuple[float, str, str]] = []
        matched_ids: set[str] = set()
        unmatched = 0
        for key, raw_val in priorities.items():
            target_id = lookup.get(str(key).strip())
            if target_id is None:
                unmatched += 1
                continue
            val = max(-1_000_000.0, min(1_000_000.0, float(raw_val)))
            updates.append((val, campaign_id, target_id))
            matched_ids.add(target_id)
        if updates:
            conn.executemany(
                "UPDATE campaign_images SET priority = ? WHERE campaign_id = ? AND id = ?",
                updates,
            )
    return {"updated_count": len(matched_ids), "unmatched_count": unmatched}


def update_image_flags(
    db: Database, campaign_id: str, flags: dict[str, dict[str, Any]]
) -> dict[str, int]:
    """Update priority, requires_double_annotation, is_anchor, and target_raters by image key."""
    with db.write_tx() as conn:
        if (
            conn.execute(
                "SELECT 1 FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            is None
        ):
            raise KeyError(f"Unknown campaign: {campaign_id}")
        rows = conn.execute(
            "SELECT id, public_id, blind_id, original_filename, priority, requires_double_annotation, "
            "is_anchor, target_raters FROM campaign_images WHERE campaign_id = ?",
            (campaign_id,),
        ).fetchall()
        lookup: dict[str, Any] = {}
        for r in rows:
            lookup[str(r["id"])] = r
            if r["public_id"]:
                lookup[str(r["public_id"])] = r
            lookup[str(r["blind_id"])] = r
            lookup[str(r["original_filename"])] = r
        updates: list[tuple[float, int, int, int, str, str]] = []
        matched_ids: set[str] = set()
        unmatched = 0
        for key, spec in flags.items():
            row = lookup.get(str(key).strip())
            if row is None:
                unmatched += 1
                continue
            prio = (
                max(-1_000_000.0, min(1_000_000.0, float(spec["priority"])))
                if spec.get("priority") is not None
                else float(row["priority"])
            )
            raw_dbl = spec.get("requires_double_annotation")
            raw_anchor = spec.get("is_anchor")
            anchor = (
                int(row["is_anchor"])
                if raw_anchor is None
                else (1 if raw_anchor else 0)
            )
            raw_target = spec.get("target_raters")
            if raw_target is not None:
                target = max(1, min(100, int(raw_target)))
            elif raw_dbl is False and not anchor:
                target = 1
            else:
                target = max(1, int(row["target_raters"]))
            if anchor:
                req_dbl = 0
            elif raw_dbl is not None:
                req_dbl = 1 if raw_dbl else 0
                if req_dbl and target < 2:
                    target = 2
            elif raw_target is not None:
                req_dbl = 1 if target >= 2 else 0
            else:
                req_dbl = (
                    1 if (int(row["requires_double_annotation"]) or target >= 2) else 0
                )
                if req_dbl and target < 2:
                    target = 2
            updates.append((prio, req_dbl, anchor, target, campaign_id, str(row["id"])))
            matched_ids.add(str(row["id"]))
        if updates:
            conn.executemany(
                "UPDATE campaign_images SET priority = ?, requires_double_annotation = ?, "
                "is_anchor = ?, target_raters = ? WHERE campaign_id = ? AND id = ?",
                updates,
            )
    return {"updated_count": len(matched_ids), "unmatched_count": unmatched}


def get_image_record(
    db: Database, campaign_id: str, image_id: str
) -> dict[str, Any] | None:
    with db.read_conn() as conn:
        r = conn.execute(
            "SELECT ci.id, ci.campaign_id, ci.seq, ci.blind_id, ci.original_filename, "
            "ci.stored_relpath, ci.batch, c.is_active FROM campaign_images ci "
            "JOIN campaigns c ON c.id = ci.campaign_id "
            "WHERE ci.campaign_id = ? AND ci.id = ?",
            (campaign_id, image_id),
        ).fetchone()
    return dict(r) if r is not None else None
