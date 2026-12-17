"""Campaign and image queries over SQLite."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from app.db_schema import utc_now_iso

if TYPE_CHECKING:
    from app.db import Database


def create_campaign(
    db: Database,
    campaign_id: str,
    name: str,
    description: str,
    taxonomy: dict[str, Any],
    images: list[dict[str, Any]],
) -> dict[str, Any]:
    now = utc_now_iso()
    with db.write_tx() as conn:
        conn.execute(
            "INSERT INTO campaigns (id, name, description, taxonomy_json, is_active, created_at) "
            "VALUES (?, ?, ?, ?, 1, ?)",
            (
                campaign_id,
                name,
                description,
                json.dumps(taxonomy, ensure_ascii=False),
                now,
            ),
        )
        conn.executemany(
            "INSERT INTO campaign_images (id, campaign_id, seq, blind_id, original_filename, "
            "stored_relpath, batch, requires_double_annotation, sha256, width, height, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    im["id"],
                    campaign_id,
                    int(im["seq"]),
                    im["blind_id"],
                    im["original_filename"],
                    im["stored_relpath"],
                    int(im.get("batch", 1)),
                    1 if im.get("requires_double_annotation") else 0,
                    im["sha256"],
                    int(im.get("width", 0)),
                    int(im.get("height", 0)),
                    now,
                )
                for im in images
            ],
        )
    return {
        "id": campaign_id,
        "name": name,
        "description": description,
        "image_count": len(images),
        "is_active": True,
        "created_at": now,
    }


def count_campaigns(db: Database) -> int:
    with db.read_conn() as conn:
        return int(conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0])


def list_campaigns(db: Database, active_only: bool = True) -> list[dict[str, Any]]:
    where = "WHERE c.is_active = 1" if active_only else ""
    with db.read_conn() as conn:
        rows = conn.execute(
            f"""
            SELECT c.id, c.name, c.description, c.is_active, c.created_at,
                   (SELECT COUNT(*) FROM campaign_images ci WHERE ci.campaign_id = c.id) AS image_count,
                   (SELECT COUNT(*) FROM annotations a WHERE a.campaign_id = c.id) AS label_count,
                   (SELECT COUNT(DISTINCT s.labeler_key) FROM sessions s WHERE s.campaign_id = c.id) AS labeler_count
            FROM campaigns c {where} ORDER BY c.created_at DESC, c.id ASC
            """
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "description": r["description"],
            "is_active": bool(r["is_active"]),
            "created_at": r["created_at"],
            "image_count": int(r["image_count"]),
            "label_count": int(r["label_count"]),
            "labeler_count": int(r["labeler_count"]),
        }
        for r in rows
    ]


def set_campaign_active(db: Database, campaign_id: str, is_active: bool) -> bool:
    with db.write_tx() as conn:
        cur = conn.execute(
            "UPDATE campaigns SET is_active = ? WHERE id = ?",
            (1 if is_active else 0, campaign_id),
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
        "created_at": row["created_at"],
    }


def get_campaign_images(db: Database, campaign_id: str) -> list[dict[str, Any]]:
    with db.read_conn() as conn:
        rows = conn.execute(
            "SELECT id, seq, blind_id, original_filename, stored_relpath, batch, "
            "requires_double_annotation, width, height FROM campaign_images "
            "WHERE campaign_id = ? ORDER BY seq ASC",
            (campaign_id,),
        ).fetchall()
    return [
        {
            "image_id": r["id"],
            "seq": int(r["seq"]),
            "blind_id": r["blind_id"],
            "original_filename": r["original_filename"],
            "stored_relpath": r["stored_relpath"],
            "batch": int(r["batch"]),
            "requires_double_annotation": bool(r["requires_double_annotation"]),
            "width": int(r["width"]),
            "height": int(r["height"]),
        }
        for r in rows
    ]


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
