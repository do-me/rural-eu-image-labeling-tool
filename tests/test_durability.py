"""Inject failures at local, remote and acknowledgement boundaries."""

import base64
import json
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from dataclasses import replace

import pytest
import test_integrity
from test_integrity import label, start, workspace

from app.github_sync import GithubSync, blob_id
from app.history import HistoryError, snapshots
from app.main import create_app
from app.recovery import mirror_matches
from scripts.initialize_storage import initialize
from scripts.rotate_backups import rotate

study = test_integrity.setup


class Repository:
    def __init__(self):
        self.files = {}
        self.public = False
        self.fail = None

    def request(self, path, body=None):
        if self.fail == "offline":
            raise TimeoutError
        if not path:
            return dict(id=45, private=not self.public, visibility="private")
        if body:
            name = path.removeprefix("/contents/")
            assert name not in self.files
            self.files[name] = base64.b64decode(body["content"])
            if self.fail == "lost":
                raise TimeoutError
            return {}
        assert path == "/git/trees/main?recursive=1"
        return dict(
            truncated=False,
            tree=[
                dict(path=k, mode="100644", sha=blob_id(data))
                for k, data in self.files.items()
            ],
        )


@pytest.fixture
def remote(study, monkeypatch):
    client, cfg, login = study
    repo = Repository()
    monkeypatch.setenv("LABELER_GITHUB_REPO", "test/private")
    monkeypatch.setenv("LABELER_GITHUB_REPO_ID", "45")
    monkeypatch.setenv("LABELER_GITHUB_TOKEN", "test")
    monkeypatch.setattr(GithubSync, "request", lambda self, *args: repo.request(*args))
    client.app.state.db.github = GithubSync()
    return repo


def operation(study):
    client, _, login = study
    return {
        **label(client, start(client, login)),
        "client_request_id": "exact-operation",
        "notes": "a precious answer",
    }


@pytest.mark.parametrize("failure", ["lost", "offline"])
def test_strict_retry(study, remote, failure):
    client, cfg, _ = study
    payload = operation(study)
    remote.fail = failure
    assert client.post("/api/annotations", json=payload).status_code == 503
    assert client.get("/api/health").status_code == 503
    cfg.journal_path.unlink()
    client.app.state.db.supervise()
    assert cfg.journal_path.exists()
    remote.fail = None
    receipt = client.post("/api/annotations", json=payload).json()
    assert receipt["deduplicated"] and receipt["event_id"] == 1
    assert client.get("/api/health").status_code == 200
    cfg.data_dir.rename(cfg.data_dir.with_name("lost-primary"))
    event = json.loads(next(iter(remote.files.values())))
    assert len(remote.files) == 1
    assert event["session_id"] == receipt["session_id"]
    assert event["public_id"] == receipt["saved"]["image_id"]
    assert (
        event["client_request_id"]
        == receipt["saved"]["client_request_id"]
        == "exact-operation"
    )
    assert event["payload"]["notes"] == payload["notes"]
    assert event["payload"]["status"] == "submitted"
    assert not {"credential", "password", "token"} & event.keys()


def test_refuse_public_or_divergent_repository(study, remote):
    client, cfg, _ = study
    remote.public = True
    with pytest.raises(HistoryError):
        create_app(cfg)
    assert not remote.files
    remote.public = False
    assert client.post("/api/annotations", json=operation(study)).status_code == 200
    remote.files[next(iter(remote.files))] = b"other history"
    with pytest.raises(HistoryError):
        create_app(cfg)


def test_background_retries_after_restart(study, remote, monkeypatch):
    client, cfg, _ = study
    monkeypatch.setenv("LABELER_GITHUB_MODE", "background")
    db = client.app.state.db
    db.github = GithubSync()
    remote.fail = "offline"
    assert client.post("/api/annotations", json=operation(study)).status_code == 200
    db.supervise()
    assert client.get("/api/health").json()["github_pending_events"] == 1
    restarted = create_app(cfg).state.db
    assert restarted.github.failed
    remote.fail = None
    restarted.supervise()
    assert restarted.github.verified == 1


@pytest.mark.parametrize(
    "damage", ["missing", "short", "divergent", "projection", "duplicate"]
)
def test_block_inconsistent_restore(study, damage):
    client, cfg, _ = study
    payload = operation(study)
    db = client.app.state.db
    earlier = db.create_hot_backup()
    assert client.post("/api/annotations", json=payload).status_code == 200
    assert (
        client.post(
            "/api/annotations",
            json={
                **payload,
                "client_request_id": "two",
                "base_revision": 1,
                "status": "draft",
            },
        ).status_code
        == 200
    )
    original = cfg.journal_path.read_bytes()
    before = snapshots(cfg.backups_dir)
    if damage == "missing":
        cfg.db_path.unlink()
        with pytest.raises(RuntimeError):
            initialize(cfg)
    elif damage == "short":
        shutil.copyfile(earlier, cfg.db_path)
    else:
        with closing(sqlite3.connect(cfg.db_path)) as conn:
            if damage == "projection":
                conn.execute("DELETE FROM annotations")
            elif damage == "duplicate":
                conn.executescript(
                    "DROP INDEX unique_event_revision; UPDATE annotation_events SET revision=1"
                )
            else:
                conn.execute(
                    "UPDATE annotation_events SET client_request_id='other' WHERE event_id=1"
                )
            conn.commit()
    with pytest.raises(HistoryError):
        create_app(cfg)
    assert (
        cfg.journal_path.read_bytes() == original
        and snapshots(cfg.backups_dir) == before
    )


def test_mixed_writer_journal_and_retention(study):
    client, cfg, _ = study
    payload = operation(study)
    assert client.post("/api/annotations", json=payload).status_code == 200
    with (
        closing(sqlite3.connect(cfg.db_path)) as old,
        pytest.raises(sqlite3.OperationalError, match="labeler_writer_v2"),
    ):
        old.execute("INSERT INTO annotation_events DEFAULT VALUES")
    db = client.app.state.db
    cfg.journal_path.rename(cfg.data_dir / "moved")
    assert client.get("/api/health").status_code == 503
    db.maintain()
    with db.read_conn() as conn:
        assert mirror_matches(conn, cfg.journal_path)
    sentinel = cfg.backups_dir / "annotations_keep.sqlite"
    sentinel.touch()
    db.max_backups = 1
    db.maintain(force=True)
    before = snapshots(cfg.backups_dir)
    db._snapshot_time = 0
    db.maintain()
    assert snapshots(cfg.backups_dir) == before and sentinel.exists()
    with db.write_tx() as conn:
        conn.execute("UPDATE sessions SET last_activity_at='2026-01-01'")
    db.maintain()
    assert snapshots(cfg.backups_dir) != before


def test_mismatched_valid_photo_and_scratch_alias(study):
    client, cfg, _ = study
    payload = operation(study)
    for root in (
        cfg.data_dir,
        cfg.campaigns_dir,
        cfg.backups_dir,
        cfg.journal_path.parent,
    ):
        sentinel = root / "do-not-delete"
        sentinel.touch()
        alias = cfg.data_dir / ("alias-" + root.name)
        alias.symlink_to(root)
        with pytest.raises(RuntimeError):
            create_app(replace(cfg, tmp_dir=alias))
        assert sentinel.exists()
    image = workspace(client, payload["session_id"])["images"][0]
    files = list(cfg.campaigns_dir.rglob("*.png"))
    for source, target in zip(files, files[1:] + files[:1]):
        target.write_bytes(source.read_bytes() + b"changed")
    assert client.get(image["url"]).status_code == 503
    assert client.post("/api/annotations", json=payload).status_code == 503
    assert client.get("/api/health").status_code == 503


def test_crash_after_sql_commit(study):
    client, cfg, _ = study
    payload = operation(study)
    program = """
import sys,json,os
from pathlib import Path
from app import db
from app.config import Settings
from app.main import create_app
from app.taxonomy import validate_annotation_payload
data=json.loads(sys.argv[2])
database=create_app(Settings.from_env(Path(sys.argv[1]))).state.db
camp=database.get_campaign(database.get_session(data["session_id"])["campaign_id"])
cleaned,err=validate_annotation_payload(data,camp["taxonomy"])
assert not err,err
db.append_journal_line=lambda *args:os._exit(27)
database.save_annotation(data["session_id"],data["image_id"],cleaned,data["client_request_id"])
"""
    result = subprocess.run(
        [sys.executable, "-c", program, str(cfg.data_dir), json.dumps(payload)],
        timeout=20,
    )
    assert result.returncode == 27
    db = create_app(cfg).state.db
    with db.read_conn() as conn:
        assert mirror_matches(conn, cfg.journal_path)
    assert client.post("/api/annotations", json=payload).json()["deduplicated"]


def test_rotation(study, tmp_path):
    client, cfg, login = study
    root = tmp_path / "bundles"
    root.mkdir()
    expected = [login["campaign_id"]]
    first, _ = rotate(cfg, root, expected, 2)
    assert client.post("/api/annotations", json=operation(study)).status_code == 200
    second, watermark = rotate(cfg, root, expected, 2)
    assert watermark == 1
    media = next(first.rglob("campaigns/*/images/*.png"))
    assert media.samefile(second / media.relative_to(first))
    with pytest.raises(ValueError):
        rotate(cfg, root, ["wrong"], 2)
    assert len(list(root.iterdir())) == 2
    rotate(cfg, root, expected, 2)
    assert not first.exists() and second.exists()


@pytest.mark.parametrize("table", ["sessions", "annotations", "campaign_images"])
def test_missing_projection_never_replaces_recovery_copies(study, tmp_path, table):
    client, cfg, login = study
    assert client.post("/api/annotations", json=operation(study)).status_code == 200
    db = client.app.state.db
    db.max_backups = 1
    snapshot = db.create_hot_backup()
    root = tmp_path / "bundles"
    root.mkdir()
    bundle, _ = rotate(cfg, root, [login["campaign_id"]])
    with closing(sqlite3.connect(cfg.db_path)) as conn:
        conn.execute(f"DELETE FROM {table}")
        conn.commit()
    with pytest.raises(HistoryError):
        create_app(cfg)
    with pytest.raises(HistoryError):
        db.create_hot_backup()
    with pytest.raises(HistoryError):
        rotate(cfg, root, [login["campaign_id"]])
    assert snapshots(cfg.backups_dir) == [snapshot]
    assert list(root.iterdir()) == [bundle]


def test_changed_campaign_identity(study, tmp_path):
    client, cfg, login = study
    root = tmp_path / "bundles"
    root.mkdir()
    bundle, _ = rotate(cfg, root, [login["campaign_id"]])
    with client.app.state.db.write_tx() as conn:
        conn.execute("UPDATE campaign_images SET sha256='different'")
    with pytest.raises(HistoryError, match="Campaign identity"):
        create_app(cfg)
    with pytest.raises(HistoryError, match="Campaign identity"):
        rotate(cfg, root, [login["campaign_id"]])
    assert list(root.iterdir()) == [bundle]
