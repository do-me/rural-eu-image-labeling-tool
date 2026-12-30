"""SQLite WAL storage engine with immutable audit ledger, fsynced NDJSON mirror, and hot backups."""

from __future__ import annotations

import logging
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from app import (
    db_annotations,
    db_campaigns,
    db_leases,
    db_maintenance,
    db_sessions,
    history,
    recovery,
)
from app.db_schema import (
    SCHEMA_SQL,
    CampaignInactiveError,
    RequestIdConflictError,
    append_journal_line,
    append_journal_lines,
    build_event_payload,
    fsync_dir,
    migrate_schema,
    row_to_annotation,
    utc_now_iso,
)
from app.github_sync import GithubSync
from app.storage_lock import CrossProcessRLock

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
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        self._write_lock = CrossProcessRLock(self.db_path.parent / ".writer.lock")
        self._github_lock = CrossProcessRLock(self.db_path.parent / ".github.lock")
        self._state_lock = threading.Lock()
        self.mirror_pending = True
        self.backup_pending = False
        if (
            self.db_path.is_symlink()
            or not self.db_path.is_file()
            or self.db_path.stat().st_size == 0
        ):
            raise history.HistoryError(
                "Missing database. Restore storage or run scripts.initialize_storage for a new installation."
            )
        self.checked = {}
        self.photos = {}
        self._mirror_verified: tuple[Any, int] | None = None
        with self._write_lock, self.read_conn() as conn:
            history.preflight(conn, self.journal_path, self.backups_dir, self.checked)
        self.quarantined = False
        self.github = GithubSync()
        self._init_schema()
        try:
            self.github.sync(self)
        except OSError as exc:
            self.github.failed = True
            logger.warning(
                "Initial GitHub sync deferred (%s mode): %s", self.github.mode, exc
            )
        self._snapshot_event, self._snapshot_time, self._snapshot_campaigns = (
            recovery.last_snapshot(self.backups_dir)
        )
        self._snapshot_version = recovery.last_version(self.backups_dir)
        with self.read_conn() as conn:
            recovery.missing_photos(
                conn, self.db_path.parent / "campaigns", self.photos, self._state_lock
            )
        self.maintain()

    def supervise(self):
        if self.quarantined:
            return
        try:
            self.github.sync(self)
        except (history.HistoryError, OSError, sqlite3.Error):
            logger.exception("Could not verify GitHub history")
        try:
            self.maintain()
        except history.HistoryError:
            logger.error(
                "Database quarantined due to conflicting history during supervision"
            )

    def maintain(self, force=False):
        if self.quarantined:
            return
        with self._write_lock:
            try:
                db_maintenance.maintain_database_locked(self, force)
            except history.HistoryError:
                self.quarantined = True
                raise
            except (OSError, sqlite3.Error):
                self.backup_pending = True
                logger.exception("Could not check the ledger, will retry")

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path.resolve().as_uri() + "?mode=rw",
            uri=True,
            timeout=30.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.create_function("labeler_writer_v2", 0, lambda: 1)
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
                if self.quarantined:
                    raise history.HistoryError("Resolve conflicting history offline")
                yield conn
                if conn.total_changes:
                    conn.execute("UPDATE storage_generation SET version=version+1")
                conn.execute("COMMIT")
            except BaseException:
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
                history.check_answers(conn)
                conn.commit()
            finally:
                conn.close()

    def check_mirror_cached(self, conn: sqlite3.Connection, watermark: int) -> bool:
        """Fast stat-keyed mirror verification that re-scans immediately on any journal change."""
        sig = history.signature(self.journal_path)
        key = (sig, watermark)
        with self._state_lock:
            if self._mirror_verified == key:
                return True
        ok = recovery.mirror_matches(conn, self.journal_path)
        with self._state_lock:
            self._mirror_verified = key if ok else None
        return ok

    def create_hot_backup(self, target_path: Path | None = None) -> Path:
        with self._write_lock, self.read_conn() as conn:
            history.preflight(conn, self.journal_path, self.backups_dir, self.checked)
            dest = recovery.publish_snapshot(
                conn, self.backups_dir, self.max_backups, target_path
            )
            if target_path is None:
                stamp = history.signature(dest)
                if stamp is not None:
                    self.checked[dest] = stamp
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
        images_dir = self.db_path.parent / "campaigns" / campaign_id / "images"
        if images_dir.is_dir():
            for directory in (images_dir, images_dir.parent, images_dir.parent.parent):
                fsync_dir(directory)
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
        max_batch_allocation: int = 0,
    ) -> dict[str, Any]:
        return db_sessions.start_or_resume_session(
            self,
            campaign_id,
            raw_name,
            mode,
            session_id=session_id,
            requested_count=requested_count,
            all_remaining=all_remaining,
            max_batch_allocation=max_batch_allocation,
        )

    def delete_labeler_labels(
        self, labeler_key: str, campaign_id: str | None = None
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._write_lock:
            if self.mirror_pending or self.backup_pending:
                self.maintain()
            with self.write_tx() as conn:
                summary, journal_recs = db_leases.delete_labeler_labels_in_tx(
                    conn, labeler_key, now, campaign_id=campaign_id
                )
            if journal_recs:
                try:
                    if not self.mirror_pending:
                        append_journal_lines(self.journal_path, journal_recs)
                        with self._state_lock:
                            self._mirror_verified = (
                                history.signature(self.journal_path),
                                journal_recs[-1]["event_id"],
                            )
                except OSError:
                    self.mirror_pending = True
                    with self._state_lock:
                        self._mirror_verified = None
                    logger.exception(
                        "Committed admin label deletion but NDJSON mirror append failed."
                    )
            if journal_recs or summary["released_assignments"] > 0:
                self.maintain(force=True)
        if journal_recs and self.github.mode == "strict":
            self.github.sync(self)
        return summary

    def is_session_deleted(self, session_id: str) -> bool:
        with self.read_conn() as conn:
            return db_leases.session_is_admin_deleted_in_tx(conn, session_id)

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

    def save_annotation(self, *args, **kwargs):
        result = self._commit_annotation(*args, **kwargs)
        if self.github.mode == "strict":
            self.github.sync(self)
        return result

    def _commit_annotation(
        self,
        session_id: str,
        image_id: str,
        cleaned: dict[str, Any],
        client_request_id: str | None = None,
        base_revision: int = 0,
    ) -> dict[str, Any]:
        req_id = (client_request_id or "").strip()[:128] or uuid.uuid4().hex

        with self.read_conn() as rconn:
            probe_img = rconn.execute(
                "SELECT ci.campaign_id, ci.stored_relpath, ci.media_sha256, ci.sha256 "
                "FROM sessions s JOIN campaign_images ci ON ci.campaign_id = s.campaign_id "
                "JOIN session_assignments sa ON sa.image_id = ci.id AND sa.session_id = s.id "
                "WHERE s.id = ? AND ci.public_id = ?",
                (session_id, image_id),
            ).fetchone()
        if probe_img is not None:
            recovery.verify_photo_cached(
                self.db_path.parent / "campaigns",
                probe_img,
                self.photos,
                self._state_lock,
            )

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
                if db_leases.session_is_admin_deleted_in_tx(conn, session_id):
                    raise RequestIdConflictError(
                        "This session was cleared by an administrator. Sign in again to start a new session."
                    )
                img = conn.execute(
                    "SELECT ci.*, sa.allocation_kind AS sa_allocation_kind FROM campaign_images ci "
                    "JOIN session_assignments sa ON sa.image_id=ci.id "
                    "WHERE ci.public_id=? AND ci.campaign_id=? AND sa.session_id=?",
                    (image_id, sess["campaign_id"], session_id),
                ).fetchone()
                if img is None:
                    raise KeyError("Image does not belong to this session's campaign.")
                if img["sa_allocation_kind"] == "admin_deleted":
                    raise RequestIdConflictError(
                        "This session was cleared by an administrator. Sign in again to start a new session."
                    )
                recovery.verify_photo_cached(
                    self.db_path.parent / "campaigns",
                    img,
                    self.photos,
                    self._state_lock,
                )
                duplicate = db_annotations.check_write(
                    conn, req_id, session_id, img["id"], cleaned, base_revision
                )
                if duplicate:
                    return {**duplicate, "request_id": req_id}
                saved_dict, total_saved, event_id, journal_rec = (
                    db_annotations.write_annotation_records(
                        conn, sess, img, cleaned, req_id, base_revision
                    )
                )

            try:
                if not self.mirror_pending:
                    append_journal_line(self.journal_path, journal_rec)
                    with self._state_lock:
                        self._mirror_verified = (
                            history.signature(self.journal_path),
                            event_id,
                        )
            except OSError:
                self.mirror_pending = True
                with self._state_lock:
                    self._mirror_verified = None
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
            "request_id": req_id,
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
