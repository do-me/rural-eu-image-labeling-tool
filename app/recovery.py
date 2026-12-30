"""Reconcile a recoverable event mirror and track the last durable snapshot."""

from __future__ import annotations

import hashlib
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


def version(conn):
    if conn.execute(
        "SELECT 1 FROM sqlite_master WHERE name='storage_generation'"
    ).fetchone():
        return conn.execute("SELECT version FROM storage_generation").fetchone()[0]
    return -1


def last_version(directory):
    from app.history import snapshots

    paths = snapshots(directory)
    if not paths:
        return -1
    with closing(
        sqlite3.connect(paths[-1].resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as conn:
        return version(conn)


def last_snapshot(directory: Path) -> tuple[int, float, set[str]]:
    from app.history import snapshots

    for path in reversed(snapshots(directory)):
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
    return now_event > last_event and (
        now_event - last_event >= interval or time.time() - last_time >= 3600
    )


def verified_photo(root, row):
    images_dir = (root / row["campaign_id"] / "images").resolve()
    if not images_dir.is_relative_to(root.resolve()):
        raise OSError("Invalid campaign photo directory")
    target = (images_dir / row["stored_relpath"]).resolve()
    if not target.is_relative_to(images_dir):
        raise OSError("Invalid photo path")
    data = target.read_bytes()
    if hashlib.sha256(data).hexdigest() != (row["media_sha256"] or row["sha256"]):
        raise OSError("Photo checksum mismatch")
    return data


def verify_photo_cached(root, row, cache, lock=None):
    """Verify photo integrity using a locked stat-signature cache to avoid re-hashing unchanged files."""
    from app.history import signature

    path = root / row["campaign_id"] / "images" / row["stored_relpath"]
    expected = row["media_sha256"] or row["sha256"]
    sig = signature(path)
    key = (sig, expected)
    if sig:
        if lock is not None:
            with lock:
                if cache.get(path) == key:
                    return
        elif cache.get(path) == key:
            return
    verified_photo(root, row)
    if sig:
        if lock is not None:
            with lock:
                cache[path] = key
        else:
            cache[path] = key


def missing_photos(conn, root, cache, lock=None):
    from app.history import signature

    missing = 0
    for row in conn.execute(
        "SELECT campaign_id,stored_relpath,media_sha256,sha256 FROM campaign_images"
    ):
        try:
            path = root / row["campaign_id"] / "images" / row["stored_relpath"]
            sig = signature(path)
            key = (sig, row["media_sha256"] or row["sha256"])
            hit = False
            if sig:
                if lock is not None:
                    with lock:
                        hit = cache.get(path) == key
                else:
                    hit = cache.get(path) == key
            if not hit:
                verified_photo(root, row)
                if lock is not None:
                    with lock:
                        cache[path] = key
                else:
                    cache[path] = key
        except OSError:
            missing += 1
    return missing


def publish_snapshot(src, directory, limit, target):
    from datetime import UTC, datetime

    from app.history import check_answers, snapshots

    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
    dest = target or directory / f"annotations_{stamp}.sqlite"
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(f".{uuid.uuid4().hex}.tmp")
    try:
        with closing(sqlite3.connect(tmp)) as dst:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode=DELETE")
            dst.row_factory = sqlite3.Row
            check_answers(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise OSError("Snapshot integrity check failed")
        with tmp.open("rb") as file:
            os.fsync(file.fileno())
        os.replace(tmp, dest)
        fsync_dir(dest.parent)
    finally:
        tmp.unlink(missing_ok=True)
    if target is None:
        previous = sorted(
            (p for p in snapshots(directory) if p != dest),
            key=lambda path: path.stat().st_mtime_ns,
            reverse=True,
        )
        for old in previous[limit - 1 :]:
            old.unlink()
    return dest
