"""SQLite DDL schema, custom exceptions, and row serialization helpers."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)
LABELER_NAME_RE = re.compile(r"^[\w .\-@'()]{1,64}$", re.UNICODE)


class RequestIdConflictError(ValueError):
    """Raised when a client_request_id is reused for a different session or image."""


class CampaignInactiveError(PermissionError):
    """Raised when attempting to access or mutate an archived campaign."""


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    taxonomy_json TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    default_batch_size INTEGER NOT NULL DEFAULT 50,
    lease_ttl_hours INTEGER NOT NULL DEFAULT 72,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS campaign_images (
    id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL REFERENCES campaigns(id),
    seq INTEGER NOT NULL,
    blind_id TEXT NOT NULL,
    original_filename TEXT NOT NULL,
    stored_relpath TEXT NOT NULL,
    batch INTEGER NOT NULL DEFAULT 1,
    requires_double_annotation INTEGER NOT NULL DEFAULT 0,
    priority REAL NOT NULL DEFAULT 0.0,
    license_info TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL,
    width INTEGER NOT NULL DEFAULT 0,
    height INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    UNIQUE (campaign_id, blind_id)
);
CREATE INDEX IF NOT EXISTS idx_images_campaign_seq ON campaign_images (campaign_id, seq);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL REFERENCES campaigns(id),
    labeler_key TEXT NOT NULL,
    labeler_name TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    started_at TEXT NOT NULL,
    last_activity_at TEXT NOT NULL,
    UNIQUE (campaign_id, labeler_key, attempt_no)
);
CREATE INDEX IF NOT EXISTS idx_sessions_lookup ON sessions (campaign_id, labeler_key, attempt_no DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_campaign_activity ON sessions (campaign_id, last_activity_at);
CREATE TABLE IF NOT EXISTS session_assignments (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    campaign_id TEXT NOT NULL REFERENCES campaigns(id),
    image_id TEXT NOT NULL REFERENCES campaign_images(id),
    slot_order INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'assigned',
    assigned_at TEXT NOT NULL,
    released_at TEXT,
    PRIMARY KEY (session_id, image_id)
);
CREATE INDEX IF NOT EXISTS idx_assign_session_order ON session_assignments (session_id, status, slot_order);
CREATE INDEX IF NOT EXISTS idx_assign_campaign_image ON session_assignments (campaign_id, image_id, status);
CREATE INDEX IF NOT EXISTS idx_assign_campaign_status_img ON session_assignments (campaign_id, status, image_id);
CREATE TABLE IF NOT EXISTS annotations (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    campaign_id TEXT NOT NULL REFERENCES campaigns(id),
    image_id TEXT NOT NULL REFERENCES campaign_images(id),
    blind_id TEXT NOT NULL,
    batch INTEGER NOT NULL,
    labeler_key TEXT NOT NULL,
    labeler_name TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    stage0_usability TEXT NOT NULL DEFAULT '',
    stage0_viewpoint TEXT,
    labels_json TEXT NOT NULL,
    dominant_code TEXT,
    flagged_uncertain INTEGER NOT NULL DEFAULT 0,
    unmapped_feature INTEGER NOT NULL DEFAULT 0,
    historic_or_archival_photo INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'submitted',
    notes TEXT NOT NULL DEFAULT '',
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, image_id)
);
CREATE INDEX IF NOT EXISTS idx_ann_campaign_session ON annotations (campaign_id, session_id);
CREATE INDEX IF NOT EXISTS idx_ann_campaign_image ON annotations (campaign_id, image_id);
CREATE INDEX IF NOT EXISTS idx_ann_campaign_img_labeler ON annotations (campaign_id, image_id, labeler_key);
CREATE TABLE IF NOT EXISTS annotation_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    client_request_id TEXT UNIQUE,
    campaign_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    labeler_key TEXT NOT NULL,
    labeler_name TEXT NOT NULL,
    image_id TEXT NOT NULL,
    blind_id TEXT NOT NULL,
    action TEXT NOT NULL,
    revision INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_campaign_created ON annotation_events (campaign_id, created_at);
"""


def migrate_schema(conn: sqlite3.Connection) -> None:
    """Idempotently add columns and backfill assignment rows for pre-existing databases."""
    cols = {
        row["name"] for row in conn.execute("PRAGMA table_info(campaigns)").fetchall()
    }
    if "default_batch_size" not in cols:
        conn.execute(
            "ALTER TABLE campaigns ADD COLUMN default_batch_size INTEGER NOT NULL DEFAULT 200"
        )
    if "lease_ttl_hours" not in cols:
        conn.execute(
            "ALTER TABLE campaigns ADD COLUMN lease_ttl_hours INTEGER NOT NULL DEFAULT 72"
        )
    ann_cols = {
        row["name"] for row in conn.execute("PRAGMA table_info(annotations)").fetchall()
    }
    if "status" not in ann_cols:
        conn.execute(
            "ALTER TABLE annotations ADD COLUMN status TEXT NOT NULL DEFAULT 'submitted'"
        )
    if "unmapped_feature" not in ann_cols:
        conn.execute(
            "ALTER TABLE annotations ADD COLUMN unmapped_feature INTEGER NOT NULL DEFAULT 0"
        )
    if "historic_or_archival_photo" not in ann_cols:
        conn.execute(
            "ALTER TABLE annotations ADD COLUMN historic_or_archival_photo INTEGER NOT NULL DEFAULT 0"
        )
    img_cols = {
        row["name"]
        for row in conn.execute("PRAGMA table_info(campaign_images)").fetchall()
    }
    if "priority" not in img_cols:
        conn.execute(
            "ALTER TABLE campaign_images ADD COLUMN priority REAL NOT NULL DEFAULT 0.0"
        )
    if "license_info" not in img_cols:
        conn.execute(
            "ALTER TABLE campaign_images ADD COLUMN license_info TEXT NOT NULL DEFAULT ''"
        )
    # Backfill or repair assignment rows for submitted annotations missing completed status
    conn.execute(
        """
        INSERT INTO session_assignments (
            session_id, campaign_id, image_id, slot_order, status, assigned_at, released_at
        )
        SELECT a.session_id, a.campaign_id, a.image_id, ci.seq, 'completed', a.created_at, NULL
        FROM annotations a
        JOIN campaign_images ci ON ci.id = a.image_id
        WHERE a.status = 'submitted'
          AND NOT EXISTS (
            SELECT 1 FROM session_assignments sa
            WHERE sa.session_id = a.session_id
              AND sa.image_id = a.image_id
              AND sa.status = 'completed'
        )
        ON CONFLICT(session_id, image_id) DO UPDATE SET
            status = 'completed',
            released_at = NULL
        WHERE status != 'completed'
        """
    )


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_labeler_name(raw_name: str) -> tuple[str, str]:
    cleaned = " ".join(unicodedata.normalize("NFC", raw_name).strip().split())
    if not cleaned or len(cleaned) > 64 or not LABELER_NAME_RE.match(cleaned):
        raise ValueError(
            "Enter a labeler name between 1 and 64 characters (letters, digits, spaces, ., _, -, @)."
        )
    return cleaned.casefold(), cleaned


def build_event_payload(cleaned: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": cleaned.get("status", "submitted"),
        "stage0_usability": cleaned["stage0_usability"],
        "stage0_viewpoint": cleaned["stage0_viewpoint"],
        "labels": cleaned["labels"],
        "dominant_code": cleaned["dominant_code"],
        "flagged_uncertain": bool(cleaned["flagged_uncertain"]),
        "unmapped_feature": bool(cleaned.get("unmapped_feature", False)),
        "historic_or_archival_photo": bool(
            cleaned.get("historic_or_archival_photo", False)
        ),
        "notes": cleaned["notes"],
        "elapsed_ms": int(cleaned["elapsed_ms"]),
    }


def row_to_annotation(row: sqlite3.Row) -> dict[str, Any]:
    keys = set(row.keys())
    return {
        "session_id": row["session_id"],
        "campaign_id": row["campaign_id"],
        "image_id": row["image_id"],
        "blind_id": row["blind_id"],
        "batch": int(row["batch"]),
        "labeler_name": row["labeler_name"],
        "attempt_no": int(row["attempt_no"]),
        "status": row["status"] if "status" in keys else "submitted",
        "stage0_usability": row["stage0_usability"],
        "stage0_viewpoint": row["stage0_viewpoint"],
        "labels": json.loads(row["labels_json"]),
        "dominant_code": row["dominant_code"],
        "flagged_uncertain": bool(row["flagged_uncertain"]),
        "unmapped_feature": bool(row["unmapped_feature"])
        if "unmapped_feature" in keys
        else False,
        "historic_or_archival_photo": bool(row["historic_or_archival_photo"])
        if "historic_or_archival_photo" in keys
        else False,
        "notes": row["notes"],
        "elapsed_ms": int(row["elapsed_ms"]),
        "revision": int(row["revision"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.write(fd, view[written:])
        if n <= 0:
            raise OSError("Short write returned 0 bytes on journal file.")
        written += n


def fsync_dir(dir_path: Path) -> None:
    """Best-effort directory fsync so newly created or replaced files survive power loss."""
    try:
        dir_fd = os.open(dir_path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dir_fd)
    except OSError as exc:
        logger.debug("Directory fsync unsupported on %s: %s", dir_path, exc)
    finally:
        os.close(dir_fd)


def append_journal_line(journal_path: Path, record: dict[str, Any]) -> None:
    """Append one fsynced NDJSON record; truncates back on short-write / ENOSPC."""
    line = (
        json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
    ).encode("utf-8")
    fd = os.open(journal_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
    start_size = os.fstat(fd).st_size
    try:
        write_all_fd(fd, line)
        os.fsync(fd)
    except OSError:
        try:
            os.ftruncate(fd, start_size)
        except OSError as trunc_exc:
            logger.warning(
                "Failed to rollback partial NDJSON write on %s: %s",
                journal_path,
                trunc_exc,
            )
        raise
    finally:
        os.close(fd)
    if start_size == 0:
        fsync_dir(journal_path.parent)
