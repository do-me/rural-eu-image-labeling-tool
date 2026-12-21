"""Ledger mirror reconciliation and hot SQLite snapshot maintenance."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from app import history, recovery

if TYPE_CHECKING:
    from app.db import Database

logger = logging.getLogger(__name__)


def maintain_database_locked(db: Database, force: bool = False) -> None:
    with db.read_conn() as conn:
        event = recovery.event_watermark(conn)
        version = recovery.version(conn)
        if db.mirror_pending or not db.check_mirror_cached(conn, event):
            db.mirror_pending = True
            history.check_journal(conn, db.journal_path)
            try:
                recovery.reconcile_mirror(conn, db.journal_path)
                db.mirror_pending = False
                with db._state_lock:
                    db._mirror_verified = (history.signature(db.journal_path), event)
            except OSError:
                with db._state_lock:
                    db._mirror_verified = None
                logger.exception("Journal repair deferred")
        campaigns = recovery.campaign_ids(conn)
        if not campaigns:
            return
    if (
        force
        or db.backup_pending
        or campaigns != db._snapshot_campaigns
        or (version != db._snapshot_version and time.time() - db._snapshot_time >= 3600)
        or recovery.snapshot_due(
            db._snapshot_event,
            db._snapshot_time,
            event,
            db.backup_every_n_saves,
        )
    ):
        try:
            db.create_hot_backup()
        except history.HistoryError:
            raise
        except Exception:
            db.backup_pending = True
            logger.exception("SQLite snapshot deferred")
        else:
            db._snapshot_event, db._snapshot_time = event, time.time()
            db._snapshot_version = version
            db._snapshot_campaigns = campaigns
            db.backup_pending = False
