"""SQLite WAL storage engine with immutable audit ledger, fsynced NDJSON mirror, and hot backups."""

from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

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
CREATE TABLE IF NOT EXISTS annotations (
    session_id TEXT NOT NULL REFERENCES sessions(id),
    campaign_id TEXT NOT NULL REFERENCES campaigns(id),
    image_id TEXT NOT NULL REFERENCES campaign_images(id),
    blind_id TEXT NOT NULL,
    batch INTEGER NOT NULL,
    labeler_key TEXT NOT NULL,
    labeler_name TEXT NOT NULL,
    attempt_no INTEGER NOT NULL,
    stage0_usability TEXT NOT NULL,
    stage0_viewpoint TEXT,
    labels_json TEXT NOT NULL,
    dominant_code TEXT,
    flagged_uncertain INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    elapsed_ms INTEGER NOT NULL DEFAULT 0,
    revision INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (session_id, image_id)
);
CREATE INDEX IF NOT EXISTS idx_ann_campaign_session ON annotations (campaign_id, session_id);
CREATE INDEX IF NOT EXISTS idx_ann_campaign_image ON annotations (campaign_id, image_id);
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


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_labeler_name(raw_name: str) -> tuple[str, str]:
    cleaned = " ".join(raw_name.strip().split())
    if not cleaned or len(cleaned) > 64 or not LABELER_NAME_RE.match(cleaned):
        raise ValueError(
            "Enter a labeler name between 1 and 64 characters (letters, digits, spaces, ., _, -, @)."
        )
    return cleaned.casefold(), cleaned


def row_to_annotation(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "session_id": row["session_id"],
        "campaign_id": row["campaign_id"],
        "image_id": row["image_id"],
        "blind_id": row["blind_id"],
        "batch": int(row["batch"]),
        "labeler_name": row["labeler_name"],
        "attempt_no": int(row["attempt_no"]),
        "stage0_usability": row["stage0_usability"],
        "stage0_viewpoint": row["stage0_viewpoint"],
        "labels": json.loads(row["labels_json"]),
        "dominant_code": row["dominant_code"],
        "flagged_uncertain": bool(row["flagged_uncertain"]),
        "notes": row["notes"],
        "elapsed_ms": int(row["elapsed_ms"]),
        "revision": int(row["revision"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _write_all_fd(fd: int, data: bytes) -> None:
    view = memoryview(data)
    written = 0
    while written < len(view):
        n = os.write(fd, view[written:])
        if n <= 0:
            raise OSError("Short write returned 0 bytes on journal file.")
        written += n


class Database:
    """Thread-safe single-file SQLite WAL database with zero-data-loss journaling."""

    def __init__(
        self,
        db_path: Path,
        journal_path: Path,
        backups_dir: Path,
        backup_every_n_saves: int = 25,
        max_backups: int = 20,
    ) -> None:
        self.db_path = db_path
        self.journal_path = journal_path
        self.backups_dir = backups_dir
        self.backup_every_n_saves = max(1, backup_every_n_saves)
        self.max_backups = max(1, max_backups)
        self._write_lock = threading.RLock()
        self._saves_since_backup = 0
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path, timeout=30.0, isolation_level=None, check_same_thread=False
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.execute("PRAGMA synchronous = FULL")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA temp_store = MEMORY")
        return conn

    @contextmanager
    def read_conn(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _write_tx(self) -> Iterator[sqlite3.Connection]:
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                yield conn
                conn.execute("COMMIT")
            except Exception:
                try:
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                finally:
                    conn.close()
                raise
            else:
                conn.close()

    def _init_schema(self) -> None:
        with self._write_lock:
            conn = self.connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(SCHEMA_SQL)
            finally:
                conn.close()

    def _append_journal_line(self, record: dict[str, Any]) -> None:
        line = (
            json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        ).encode("utf-8")
        fd = os.open(self.journal_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640)
        try:
            _write_all_fd(fd, line)
            os.fsync(fd)
        finally:
            os.close(fd)

    def create_hot_backup(self, target_path: Path | None = None) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        dest = target_path or (self.backups_dir / f"annotations_{stamp}.sqlite")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".sqlite.tmp")
        with self._write_lock:
            src = self.connect()
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                dst.commit()
            except Exception:
                dst.close()
                src.close()
                tmp.unlink(missing_ok=True)
                raise
            dst.close()
            src.close()
            with open(tmp, "rb") as fh:
                os.fsync(fh.fileno())
            os.replace(tmp, dest)
            if target_path is None:
                backups = sorted(self.backups_dir.glob("annotations_*.sqlite"))
                for old in backups[: max(0, len(backups) - self.max_backups)]:
                    old.unlink(missing_ok=True)
        return dest

    def count_events(self, campaign_id: str | None = None) -> int:
        where = "WHERE campaign_id = ?" if campaign_id else ""
        params = (campaign_id,) if campaign_id else ()
        with self.read_conn() as conn:
            return int(
                conn.execute(
                    f"SELECT COUNT(*) FROM annotation_events {where}", params
                ).fetchone()[0]
            )

    def create_campaign(
        self,
        campaign_id: str,
        name: str,
        description: str,
        taxonomy: dict[str, Any],
        images: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._write_tx() as conn:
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

    def list_campaigns(self, active_only: bool = True) -> list[dict[str, Any]]:
        where = "WHERE c.is_active = 1" if active_only else ""
        with self.read_conn() as conn:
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

    def set_campaign_active(self, campaign_id: str, is_active: bool) -> bool:
        with self._write_tx() as conn:
            cur = conn.execute(
                "UPDATE campaigns SET is_active = ? WHERE id = ?",
                (1 if is_active else 0, campaign_id),
            )
            return cur.rowcount > 0

    def get_campaign(self, campaign_id: str) -> dict[str, Any] | None:
        with self.read_conn() as conn:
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

    def get_campaign_images(self, campaign_id: str) -> list[dict[str, Any]]:
        with self.read_conn() as conn:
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
        self, campaign_id: str, image_id: str
    ) -> dict[str, Any] | None:
        with self.read_conn() as conn:
            r = conn.execute(
                "SELECT ci.id, ci.campaign_id, ci.seq, ci.blind_id, ci.original_filename, "
                "ci.stored_relpath, ci.batch, c.is_active FROM campaign_images ci "
                "JOIN campaigns c ON c.id = ci.campaign_id "
                "WHERE ci.campaign_id = ? AND ci.id = ?",
                (campaign_id, image_id),
            ).fetchone()
        return dict(r) if r is not None else None

    def lookup_labeler_sessions(
        self, campaign_id: str, raw_name: str
    ) -> dict[str, Any]:
        labeler_key, display_name = normalize_labeler_name(raw_name)
        with self.read_conn() as conn:
            camp = conn.execute(
                "SELECT id, name, is_active FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            if camp is None:
                raise KeyError(f"Unknown campaign: {campaign_id}")
            if not camp["is_active"]:
                raise CampaignInactiveError(
                    "This campaign is archived and not accepting new sessions."
                )
            total_images = int(
                conn.execute(
                    "SELECT COUNT(*) FROM campaign_images WHERE campaign_id = ?",
                    (campaign_id,),
                ).fetchone()[0]
            )
            rows = conn.execute(
                """
                SELECT s.id, s.labeler_name, s.attempt_no, s.started_at, s.last_activity_at,
                       COUNT(a.image_id) AS labeled_count, MAX(a.updated_at) AS last_saved_at
                FROM sessions s LEFT JOIN annotations a ON a.session_id = s.id
                WHERE s.campaign_id = ? AND s.labeler_key = ?
                GROUP BY s.id ORDER BY s.attempt_no DESC
                """,
                (campaign_id, labeler_key),
            ).fetchall()

        sessions = [
            {
                "session_id": r["id"],
                "labeler_name": r["labeler_name"],
                "attempt_no": int(r["attempt_no"]),
                "started_at": r["started_at"],
                "last_activity_at": r["last_activity_at"],
                "labeled_count": int(r["labeled_count"]),
                "last_saved_at": r["last_saved_at"],
            }
            for r in rows
        ]
        resumable = [s for s in sessions if s["labeled_count"] > 0]
        return {
            "campaign_id": campaign_id,
            "campaign_name": camp["name"],
            "total_images": total_images,
            "labeler_key": labeler_key,
            "labeler_name": display_name,
            "has_previous_labels": len(resumable) > 0,
            "latest_session": resumable[0]
            if resumable
            else (sessions[0] if sessions else None),
            "sessions": sessions,
        }

    def start_or_resume_session(
        self, campaign_id: str, raw_name: str, mode: str, session_id: str | None = None
    ) -> dict[str, Any]:
        if mode not in ("continue", "fresh"):
            raise ValueError("Session mode must be 'continue' or 'fresh'.")
        labeler_key, display_name = normalize_labeler_name(raw_name)
        now = utc_now_iso()

        with self._write_tx() as conn:
            camp = conn.execute(
                "SELECT id, is_active FROM campaigns WHERE id = ?", (campaign_id,)
            ).fetchone()
            if camp is None:
                raise KeyError(f"Unknown campaign: {campaign_id}")
            if not camp["is_active"]:
                raise CampaignInactiveError(
                    "This campaign is archived and not accepting new sessions."
                )
            existing = conn.execute(
                """
                SELECT s.id, s.labeler_name, s.attempt_no, s.started_at, s.last_activity_at,
                       COUNT(a.image_id) AS labeled_count
                FROM sessions s LEFT JOIN annotations a ON a.session_id = s.id
                WHERE s.campaign_id = ? AND s.labeler_key = ?
                GROUP BY s.id ORDER BY s.attempt_no DESC
                """,
                (campaign_id, labeler_key),
            ).fetchall()

            if mode == "continue" and existing:
                chosen = next(
                    (r for r in existing if session_id and r["id"] == session_id), None
                )
                if chosen is None:
                    chosen = next(
                        (r for r in existing if int(r["labeled_count"]) > 0),
                        existing[0],
                    )
                conn.execute(
                    "UPDATE sessions SET last_activity_at = ? WHERE id = ?",
                    (now, chosen["id"]),
                )
                return {
                    "session_id": chosen["id"],
                    "campaign_id": campaign_id,
                    "labeler_key": labeler_key,
                    "labeler_name": chosen["labeler_name"],
                    "attempt_no": int(chosen["attempt_no"]),
                    "started_at": chosen["started_at"],
                    "last_activity_at": now,
                    "resumed": True,
                }

            next_attempt = (
                (max(int(r["attempt_no"]) for r in existing) + 1) if existing else 1
            )
            new_id = uuid.uuid4().hex
            conn.execute(
                "INSERT INTO sessions (id, campaign_id, labeler_key, labeler_name, attempt_no, "
                "started_at, last_activity_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    new_id,
                    campaign_id,
                    labeler_key,
                    display_name,
                    next_attempt,
                    now,
                    now,
                ),
            )
            return {
                "session_id": new_id,
                "campaign_id": campaign_id,
                "labeler_key": labeler_key,
                "labeler_name": display_name,
                "attempt_no": next_attempt,
                "started_at": now,
                "last_activity_at": now,
                "resumed": False,
            }

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        with self.read_conn() as conn:
            r = conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return dict(r) if r is not None else None

    def get_session_annotations(self, session_id: str) -> dict[str, dict[str, Any]]:
        with self.read_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM annotations WHERE session_id = ? ORDER BY image_id ASC",
                (session_id,),
            ).fetchall()
        return {r["image_id"]: row_to_annotation(r) for r in rows}

    def _find_idempotent_save(
        self, conn: sqlite3.Connection, req_id: str, session_id: str, image_id: str
    ) -> dict[str, Any] | None:
        dup = conn.execute(
            "SELECT event_id, session_id, image_id FROM annotation_events WHERE client_request_id = ?",
            (req_id,),
        ).fetchone()
        if dup is None:
            return None
        if dup["session_id"] != session_id or dup["image_id"] != image_id:
            raise RequestIdConflictError(
                "client_request_id already used for a different session or image."
            )
        row = conn.execute(
            "SELECT * FROM annotations WHERE session_id = ? AND image_id = ?",
            (session_id, image_id),
        ).fetchone()
        if row is None:
            raise RequestIdConflictError(
                "Idempotent event references missing annotation row."
            )
        total = int(
            conn.execute(
                "SELECT COUNT(*) FROM annotations WHERE session_id = ?", (session_id,)
            ).fetchone()[0]
        )
        return {
            "saved": row_to_annotation(row),
            "total_saved": total,
            "event_id": int(dup["event_id"]),
            "deduplicated": True,
        }

    def _write_annotation_records(
        self,
        conn: sqlite3.Connection,
        sess: sqlite3.Row,
        img: sqlite3.Row,
        cleaned: dict[str, Any],
        req_id: str,
        now: str,
    ) -> tuple[dict[str, Any], int, int, dict[str, Any]]:
        existing = conn.execute(
            "SELECT revision, created_at FROM annotations WHERE session_id = ? AND image_id = ?",
            (sess["id"], img["id"]),
        ).fetchone()
        action = "update" if existing is not None else "create"
        revision = (int(existing["revision"]) + 1) if existing is not None else 1
        created_at = existing["created_at"] if existing is not None else now
        labels_str = json.dumps(cleaned["labels"], ensure_ascii=False, sort_keys=True)

        conn.execute(
            """
            INSERT INTO annotations (
                session_id, campaign_id, image_id, blind_id, batch, labeler_key, labeler_name,
                attempt_no, stage0_usability, stage0_viewpoint, labels_json, dominant_code,
                flagged_uncertain, notes, elapsed_ms, revision, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, image_id) DO UPDATE SET
                stage0_usability = excluded.stage0_usability, stage0_viewpoint = excluded.stage0_viewpoint,
                labels_json = excluded.labels_json, dominant_code = excluded.dominant_code,
                flagged_uncertain = excluded.flagged_uncertain, notes = excluded.notes,
                elapsed_ms = excluded.elapsed_ms, revision = excluded.revision, updated_at = excluded.updated_at
            """,
            (
                sess["id"],
                sess["campaign_id"],
                img["id"],
                img["blind_id"],
                int(img["batch"]),
                sess["labeler_key"],
                sess["labeler_name"],
                int(sess["attempt_no"]),
                cleaned["stage0_usability"],
                cleaned["stage0_viewpoint"],
                labels_str,
                cleaned["dominant_code"],
                1 if cleaned["flagged_uncertain"] else 0,
                cleaned["notes"],
                int(cleaned["elapsed_ms"]),
                revision,
                created_at,
                now,
            ),
        )
        event_payload = {
            "stage0_usability": cleaned["stage0_usability"],
            "stage0_viewpoint": cleaned["stage0_viewpoint"],
            "labels": cleaned["labels"],
            "dominant_code": cleaned["dominant_code"],
            "flagged_uncertain": bool(cleaned["flagged_uncertain"]),
            "notes": cleaned["notes"],
            "elapsed_ms": int(cleaned["elapsed_ms"]),
        }
        cur = conn.execute(
            "INSERT INTO annotation_events (client_request_id, campaign_id, session_id, attempt_no, "
            "labeler_key, labeler_name, image_id, blind_id, action, revision, payload_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                req_id,
                sess["campaign_id"],
                sess["id"],
                int(sess["attempt_no"]),
                sess["labeler_key"],
                sess["labeler_name"],
                img["id"],
                img["blind_id"],
                action,
                revision,
                json.dumps(event_payload, ensure_ascii=False, sort_keys=True),
                now,
            ),
        )
        event_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE sessions SET last_activity_at = ? WHERE id = ?", (now, sess["id"])
        )
        saved_row = conn.execute(
            "SELECT * FROM annotations WHERE session_id = ? AND image_id = ?",
            (sess["id"], img["id"]),
        ).fetchone()
        total = int(
            conn.execute(
                "SELECT COUNT(*) FROM annotations WHERE session_id = ?", (sess["id"],)
            ).fetchone()[0]
        )
        journal_rec = {
            "event_id": event_id,
            "client_request_id": req_id,
            "campaign_id": sess["campaign_id"],
            "session_id": sess["id"],
            "attempt_no": int(sess["attempt_no"]),
            "labeler_key": sess["labeler_key"],
            "labeler_name": sess["labeler_name"],
            "image_id": img["id"],
            "blind_id": img["blind_id"],
            "action": action,
            "revision": revision,
            "payload": event_payload,
            "created_at": now,
        }
        return row_to_annotation(saved_row), total, event_id, journal_rec

    def save_annotation(
        self,
        session_id: str,
        image_id: str,
        cleaned: dict[str, Any],
        client_request_id: str | None = None,
    ) -> dict[str, Any]:
        req_id = (client_request_id or "").strip()[:128] or uuid.uuid4().hex
        now = utc_now_iso()

        with self._write_lock:
            with self._write_tx() as conn:
                dup_result = self._find_idempotent_save(
                    conn, req_id, session_id, image_id
                )
                if dup_result is not None:
                    return dup_result
                sess = conn.execute(
                    "SELECT * FROM sessions WHERE id = ?", (session_id,)
                ).fetchone()
                if sess is None:
                    raise KeyError("Unknown labeling session.")
                camp = conn.execute(
                    "SELECT is_active FROM campaigns WHERE id = ?",
                    (sess["campaign_id"],),
                ).fetchone()
                if camp is None or not camp["is_active"]:
                    raise CampaignInactiveError(
                        "This campaign is archived and no longer accepts labels."
                    )
                img = conn.execute(
                    "SELECT id, blind_id, batch FROM campaign_images WHERE id = ? AND campaign_id = ?",
                    (image_id, sess["campaign_id"]),
                ).fetchone()
                if img is None:
                    raise KeyError("Image does not belong to this session's campaign.")
                saved_dict, total_saved, event_id, journal_rec = (
                    self._write_annotation_records(
                        conn, sess, img, cleaned, req_id, now
                    )
                )

            try:
                self._append_journal_line(journal_rec)
            except OSError:
                logger.exception(
                    "Committed SQLite event %s but NDJSON mirror append failed.",
                    event_id,
                )

            self._saves_since_backup += 1
            if self._saves_since_backup >= self.backup_every_n_saves:
                self._saves_since_backup = 0
                try:
                    self.create_hot_backup()
                except Exception:
                    logger.exception(
                        "Periodic SQLite hot backup failed after event %s.", event_id
                    )

        return {
            "saved": saved_dict,
            "total_saved": total_saved,
            "event_id": event_id,
            "deduplicated": False,
        }
