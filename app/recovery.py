"""Reconcile a recoverable event mirror and track the last durable snapshot."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
import uuid
from contextlib import closing
from itertools import zip_longest
from pathlib import Path

from app.db_schema import fsync_dir

logger = logging.getLogger(__name__)


def event_record(row: sqlite3.Row) -> dict:
    item = dict(row)
    item["payload"] = json.loads(item.pop("payload_json"))
    return item


def ledger(conn):
    for row in conn.execute("SELECT * FROM annotation_events ORDER BY event_id"):
        yield event_record(row)


def mirror_matches(conn, path: Path) -> bool:
    if not path.exists():
        return not conn.execute("SELECT 1 FROM annotation_events LIMIT 1").fetchone()
    with path.open("rb") as stream:
        try:
            return all(
                line and line.endswith(b"\n") and json.loads(line) == expected
                for line, expected in zip_longest(stream, ledger(conn))
            )
        except (ValueError, UnicodeError):
            return False


def reconcile_mirror(conn: sqlite3.Connection, path: Path) -> None:
    if mirror_matches(conn, path):
        return
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temp.open("xb") as out:
            os.fchmod(out.fileno(), 0o640)
            for record in ledger(conn):
                out.write(
                    (
                        json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                        + "\n"
                    ).encode()
                )
            out.flush()
            os.fsync(out.fileno())
        if path.exists():
            # A restored database may be older than the mirror. Retain the original for review.
            previous = path.with_name(f"{path.name}.{uuid.uuid4().hex}.previous")
            os.link(path, previous)
            logger.warning(
                "Reconciling event journal. Preserved previous copy at %s", previous
            )
        os.replace(temp, path)
        fsync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def event_watermark(conn):
    return int(
        conn.execute(
            "SELECT COALESCE(MAX(event_id),0) FROM annotation_events"
        ).fetchone()[0]
    )


def campaign_ids(conn):
    return {row[0] for row in conn.execute("SELECT id FROM campaigns")}


def last_snapshot(directory: Path) -> tuple[int, float, set[str]]:
    for path in sorted(directory.glob("annotations_*.sqlite"), reverse=True):
        try:
            with closing(
                sqlite3.connect(
                    path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True
                )
            ) as conn:
                return event_watermark(conn), path.stat().st_mtime, campaign_ids(conn)
        except (OSError, sqlite3.Error):
            logger.exception("Could not inspect snapshot %s", path)
    return 0, 0.0, set()


def snapshot_due(last_event, last_time, now_event, interval):
    return now_event - last_event >= interval or time.time() - last_time >= 3600


def missing_photos(conn, root):
    rows = conn.execute("SELECT campaign_id,stored_relpath FROM campaign_images")
    return sum(not (root / cid / "images" / name).is_file() for cid, name in rows)
