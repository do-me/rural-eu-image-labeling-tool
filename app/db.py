"""SQLite WAL storage engine with immutable audit ledger, fsynced NDJSON mirror, and hot backups."""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app import db_annotations, db_campaigns, db_sessions, recovery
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
    """Thread-safe single-file SQLite WAL database with a recoverable event mirror."""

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
        self.mirror_pending = True
        self.backup_pending = False
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        self._snapshot_event, self._snapshot_time, self._snapshot_campaigns = (
            recovery.last_snapshot(self.backups_dir)
        )
        self.maintain()

    def maintain(self, force=False):
        with self._write_lock:
            try:
                self._maintain_locked(force)
            except (OSError, sqlite3.Error):
                self.backup_pending = True
                logger.exception("Could not check the ledger, will retry")

    def _maintain_locked(self, force):
        with self.read_conn() as conn:
            event = recovery.event_watermark(conn)
            if self.mirror_pending:
                try:
                    recovery.reconcile_mirror(conn, self.journal_path)
                    self.mirror_pending = False
                except OSError:
                    logger.exception("Journal repair deferred")
            campaigns = recovery.campaign_ids(conn)
            if not campaigns:
                return
        if (
            force
            or self.backup_pending
            or campaigns != self._snapshot_campaigns
            or recovery.snapshot_due(
                self._snapshot_event,
                self._snapshot_time,
                event,
                self.backup_every_n_saves,
            )
        ):
            try:
                self.create_hot_backup()
            except Exception:
                self.backup_pending = True
                logger.exception("SQLite snapshot deferred")
            else:
                self._snapshot_event, self._snapshot_time = event, time.time()
                self._snapshot_campaigns = campaigns
                self.backup_pending = False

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
                conn.execute("BEGIN IMMEDIATE")
                migrate_schema(conn)
                db_annotations.migrate_drafts(conn)
                conn.commit()
            finally:
                conn.close()

    def create_hot_backup(self, target_path: Path | None = None) -> Path:
        stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S_%f")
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
        allow_overlap: bool = False,
    ) -> dict[str, Any]:
        created = db_campaigns.create_campaign(
            self,
            campaign_id,
            name,
            description,
            taxonomy,
            images,
            default_batch_size=default_batch_size,
            lease_ttl_hours=lease_ttl_hours,
            allow_overlap=allow_overlap,
        )
        self.maintain(force=True)
        return created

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

    def session_answers(self, session_id: str) -> tuple[dict, dict]:
        with self.read_conn() as conn:
            conn.execute("BEGIN")

            def rows(table):
                return conn.execute(
                    f"SELECT a.*,ci.public_id,e.client_request_id FROM {table} a JOIN campaign_images ci ON ci.id=a.image_id LEFT JOIN annotation_events e ON e.session_id=a.session_id AND e.image_id=a.image_id AND e.revision=a.revision WHERE a.session_id=?",
                    (session_id,),
                )

            answers = {
                r["public_id"]: public_answer(
                    row_to_annotation(r), r["public_id"], r["client_request_id"]
                )
                for r in rows("annotations")
            }
            drafts = {
                r["public_id"]: public_answer(
                    db_annotations.read_draft(r), r["public_id"], r["client_request_id"]
                )
                for r in rows("annotation_drafts")
            }
            return answers, drafts

    def save_annotation(
        self,
        session_id: str,
        image_id: str,
        cleaned: dict[str, Any],
        client_request_id: str | None = None,
        base_revision: int = 0,
    ) -> dict[str, Any]:
        req_id = (client_request_id or "").strip()[:128] or uuid.uuid4().hex

        with self._write_lock:
            if self.mirror_pending or self.backup_pending:
                self.maintain()
            with self.write_tx() as conn:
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
                    "SELECT ci.id, ci.blind_id, ci.batch FROM campaign_images ci JOIN session_assignments sa "
                    "ON sa.image_id=ci.id WHERE ci.public_id=? AND ci.campaign_id=? AND sa.session_id=?",
                    (image_id, sess["campaign_id"], session_id),
                ).fetchone()
                if img is None:
                    raise KeyError("Image does not belong to this session's campaign.")
                duplicate = db_annotations.check_write(
                    conn, req_id, session_id, img["id"], cleaned, base_revision
                )
                if duplicate:
                    return duplicate
                saved_dict, total_saved, event_id, journal_rec = (
                    db_annotations.write_annotation_records(
                        conn, sess, img, cleaned, req_id, base_revision
                    )
                )

            try:
                if not self.mirror_pending:
                    append_journal_line(self.journal_path, journal_rec)
            except OSError:
                self.mirror_pending = True
                logger.exception(
                    "Committed SQLite event %s but NDJSON mirror append failed.",
                    event_id,
                )

            if recovery.snapshot_due(
                self._snapshot_event,
                self._snapshot_time,
                event_id,
                self.backup_every_n_saves,
            ):
                self.maintain()

        return {
            "saved": saved_dict,
            "total_saved": total_saved,
            "event_id": event_id,
            "deduplicated": False,
        }


def public_answer(record: dict, public_id: str, request_id=None) -> dict:
    return {
        **build_event_payload(record),
        "client_request_id": request_id,
        "image_id": public_id,
        "blind_id": public_id[:12],
        "revision": record["revision"],
        "updated_at": record["updated_at"],
    }
