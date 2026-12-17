"""SQLite WAL storage engine with immutable audit ledger, fsynced NDJSON mirror, and hot backups."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app import db_campaigns, db_leases, db_sessions
from app.db_schema import (
    SCHEMA_SQL,
    CampaignInactiveError,
    RequestIdConflictError,
    append_journal_line,
    build_event_payload,
    fsync_dir,
    migrate_schema,
    row_to_annotation,
    utc_now_iso,
)

logger = logging.getLogger(__name__)

__all__ = [
    "CampaignInactiveError",
    "Database",
    "RequestIdConflictError",
    "row_to_annotation",
    "utc_now_iso",
]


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
    def write_tx(self) -> Iterator[sqlite3.Connection]:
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
                migrate_schema(conn)
            finally:
                conn.close()

    def create_hot_backup(self, target_path: Path | None = None) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        dest = target_path or (self.backups_dir / f"annotations_{stamp}.sqlite")
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".sqlite.tmp")
        with self._write_lock:
            src: sqlite3.Connection | None = None
            dst: sqlite3.Connection | None = None
            try:
                src = self.connect()
                dst = sqlite3.connect(tmp)
                src.backup(dst)
                dst.commit()
                dst.close()
                dst = None
                src.close()
                src = None
                with open(tmp, "rb") as fh:
                    os.fsync(fh.fileno())
                os.replace(tmp, dest)
                fsync_dir(dest.parent)
            except Exception:
                tmp.unlink(missing_ok=True)
                raise
            finally:
                if dst is not None:
                    dst.close()
                if src is not None:
                    src.close()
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
        default_batch_size: int = 200,
        lease_ttl_hours: int = 72,
    ) -> dict[str, Any]:
        return db_campaigns.create_campaign(
            self,
            campaign_id,
            name,
            description,
            taxonomy,
            images,
            default_batch_size=default_batch_size,
            lease_ttl_hours=lease_ttl_hours,
        )

    def count_campaigns(self) -> int:
        return db_campaigns.count_campaigns(self)

    def list_campaigns(self, active_only: bool = True) -> list[dict[str, Any]]:
        return db_campaigns.list_campaigns(self, active_only=active_only)

    def set_campaign_active(self, campaign_id: str, is_active: bool) -> bool:
        return db_campaigns.set_campaign_active(self, campaign_id, is_active)

    def get_campaign(self, campaign_id: str) -> dict[str, Any] | None:
        return db_campaigns.get_campaign(self, campaign_id)

    def get_campaign_images(self, campaign_id: str) -> list[dict[str, Any]]:
        return db_campaigns.get_campaign_images(self, campaign_id)

    def get_image_record(
        self, campaign_id: str, image_id: str
    ) -> dict[str, Any] | None:
        return db_campaigns.get_image_record(self, campaign_id, image_id)

    def lookup_labeler_sessions(
        self, campaign_id: str, raw_name: str
    ) -> dict[str, Any]:
        return db_sessions.lookup_labeler_sessions(self, campaign_id, raw_name)

    def start_or_resume_session(
        self,
        campaign_id: str,
        raw_name: str,
        mode: str,
        session_id: str | None = None,
        requested_count: int | None = None,
        all_remaining: bool = False,
    ) -> dict[str, Any]:
        return db_sessions.start_or_resume_session(
            self,
            campaign_id,
            raw_name,
            mode,
            session_id=session_id,
            requested_count=requested_count,
            all_remaining=all_remaining,
        )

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
        event_payload = build_event_payload(cleaned)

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
        db_leases.mark_assignment_completed_in_tx(
            conn, sess["id"], sess["campaign_id"], img["id"], now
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
            with self.write_tx() as conn:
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
                append_journal_line(self.journal_path, journal_rec)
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
