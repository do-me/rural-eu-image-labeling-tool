"""Refuse automatic repair when surviving evidence contradicts the primary."""

import json
import re
import sqlite3
from contextlib import closing
from itertools import zip_longest

from app.recovery import event_record, ledger
from app.taxonomy import extract_taxonomy_rules


def _taxonomy_identity(raw_json: str) -> dict:
    """Compare structural taxonomy identity (version, gates, viewpoints, codes, subtypes)."""
    taxonomy = json.loads(raw_json)
    rules = extract_taxonomy_rules(taxonomy)
    return {
        "version": str(taxonomy.get("version") or ""),
        "valid_gates": sorted(rules["valid_gates"]),
        "valid_vps": sorted(rules["valid_vps"]),
        "valid_codes": {k: sorted(v) for k, v in sorted(rules["valid_codes"].items())},
    }


class HistoryError(RuntimeError):
    """Stop the writer and reconcile the original copies offline."""


def snapshots(directory):
    return sorted(
        p
        for p in directory.iterdir()
        if re.fullmatch(r"annotations_\d{8}_\d{6}_\d{6}\.sqlite", p.name)
        and not p.is_symlink()
    )


def check_campaigns(conn, old, path):
    columns = ["id", "blind_id", "seq", "sha256", "stored_relpath"]
    for column in ("media_sha256", "public_id"):
        if all(
            column in {r[1] for r in db.execute("PRAGMA table_info(campaign_images)")}
            for db in (conn, old)
        ):
            columns.append(column)

    def manifest(db, cid):
        return [
            tuple(row)
            for row in db.execute(
                f"SELECT {','.join(columns)} FROM campaign_images WHERE campaign_id=? ORDER BY id",
                (cid,),
            )
        ]

    for cid, created, taxonomy in old.execute(
        "SELECT id,created_at,taxonomy_json FROM campaigns"
    ):
        current = conn.execute(
            "SELECT created_at,taxonomy_json FROM campaigns WHERE id=?", (cid,)
        ).fetchone()
        if (
            not current
            or current[0] != created
            or _taxonomy_identity(current[1]) != _taxonomy_identity(taxonomy)
            or manifest(old, cid) != manifest(conn, cid)
        ):
            raise HistoryError(f"Campaign identity differs from {path}")


def check_snapshot(conn, path):
    with closing(
        sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as old:
        old.row_factory = sqlite3.Row
        check_campaigns(conn, old, path)
        for prior, current in zip_longest(ledger(old), ledger(conn)):
            if prior is None:
                break
            if prior != current:
                raise HistoryError(f"History differs from {path}")


def _verify_journal_batch(conn, batch: list[dict], path) -> None:
    if not batch:
        return
    ids = [entry["event_id"] for entry in batch]
    placeholders = ",".join("?" for _ in ids)
    rows = {
        row["event_id"]: event_record(row)
        for row in conn.execute(
            f"SELECT * FROM annotation_events WHERE event_id IN ({placeholders})",
            tuple(ids),
        )
    }
    for entry in batch:
        if rows.get(entry["event_id"]) != entry:
            raise HistoryError(f"Conflicting journal {path}")


def check_journal(conn, path):
    if not path.exists():
        return
    batch: list[dict] = []
    with path.open("rb") as stream:
        for line in stream:
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if not isinstance(entry, dict) or "event_id" not in entry:
                continue
            batch.append(entry)
            if len(batch) >= 500:
                _verify_journal_batch(conn, batch, path)
                batch.clear()
    _verify_journal_batch(conn, batch, path)


def signature(path):
    try:
        info = path.stat()
        return (
            info.st_dev,
            info.st_ino,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )
    except FileNotFoundError:
        return None


def preflight(conn, journal, directory, checked=None):
    tables = {
        row[0]
        for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    if not {"campaigns", "campaign_images", "sessions", "annotations"} <= tables:
        raise HistoryError("Missing or incomplete labeler database")
    copies = snapshots(directory)
    journals = [journal, *journal.parent.glob(journal.name + ".*.previous")]
    if "annotation_events" not in tables:
        if copies or any(p.exists() for p in journals):
            raise HistoryError("Missing ledger alongside recovery files")
        return
    if conn.execute(
        "SELECT 1 FROM annotation_events GROUP BY session_id,image_id,revision HAVING count(*)>1 LIMIT 1"
    ).fetchone():
        raise HistoryError("Duplicate revisions in annotation history")
    for path in journals + copies:
        stamp = signature(path)
        if checked is not None and stamp and checked.get(path) == stamp:
            continue
        if path in journals:
            check_journal(conn, path)
        else:
            check_snapshot(conn, path)
        if checked is not None:
            checked[path] = stamp


def check_answers(conn):
    from app.db_schema import build_event_payload, row_to_annotation

    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise HistoryError("Missing foreign key in label data")
    for table in ("annotations", "annotation_events", "annotation_drafts"):
        scope = "s.campaign_id!=i.campaign_id"
        if table != "annotation_drafts":
            scope += " OR a.campaign_id!=s.campaign_id OR a.blind_id!=i.blind_id OR a.attempt_no!=s.attempt_no OR a.labeler_key!=s.labeler_key"
        mismatch = conn.execute(f"""SELECT 1 FROM {table} a
            LEFT JOIN sessions s ON a.session_id=s.id
            LEFT JOIN campaign_images i ON a.image_id=i.id
            LEFT JOIN campaigns c ON c.id=s.campaign_id
            WHERE s.id IS NULL OR i.id IS NULL OR c.id IS NULL OR {scope} LIMIT 1""").fetchone()
        if mismatch:
            raise HistoryError("Missing or inconsistent campaign, session or image")
    rows = conn.execute("""WITH bounds AS (
      SELECT session_id, image_id,
             max(revision) AS revision,
             coalesce(max(CASE WHEN action = 'delete' THEN revision END), 0) AS deleted_rev
      FROM annotation_events GROUP BY session_id, image_id),
      latest AS (
      SELECT b.session_id, b.image_id, b.revision, b.deleted_rev,
             max(CASE WHEN e.action IN ('create','update') AND e.revision > b.deleted_rev THEN e.revision END) AS submitted
      FROM bounds b JOIN annotation_events e USING(session_id, image_id)
      GROUP BY b.session_id, b.image_id)
      SELECT e.*, l.deleted_rev, l.submitted AS submitted_rev FROM latest l
      JOIN annotation_events e USING(session_id, image_id)
      WHERE e.revision = l.submitted OR e.revision = l.revision""")
    for event in rows:
        action = event["action"]
        if action == "delete":
            for tbl in ("annotations", "annotation_drafts"):
                if conn.execute(
                    f"SELECT 1 FROM {tbl} WHERE session_id=? AND image_id=?",
                    (event["session_id"], event["image_id"]),
                ).fetchone():
                    raise HistoryError("Deleted answer still present in projection")
            continue
        draft = action == "draft"
        if (
            draft
            and event["deleted_rev"] > 0
            and event["submitted_rev"] is None
            and conn.execute(
                "SELECT 1 FROM annotations WHERE session_id=? AND image_id=?",
                (event["session_id"], event["image_id"]),
            ).fetchone()
        ):
            raise HistoryError("Deleted answer still present in projection")
        table = "annotation_drafts" if draft else "annotations"
        row = conn.execute(
            f"SELECT * FROM {table} WHERE session_id=? AND image_id=?",
            (event["session_id"], event["image_id"]),
        ).fetchone()
        if not row or event["revision"] != row["revision"]:
            raise HistoryError("Missing or stale current answer")
        actual = (
            json.loads(row["payload_json"])
            if draft
            else build_event_payload(row_to_annotation(row))
        )
        expected = json.loads(event["payload_json"])
        # Confirmed elapsed time tracks the first submission, not each later edit.
        if any(
            actual.get(k) != v
            for k, v in expected.items()
            if k != "elapsed_ms" or draft
        ):
            raise HistoryError("Answer differs from the event ledger")
