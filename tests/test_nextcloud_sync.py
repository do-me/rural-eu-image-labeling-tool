"""Unit tests for off-hot-path verified Nextcloud backup sync."""

from __future__ import annotations

import fcntl
import hashlib
import io
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.db import Database
from app.main import create_app
from app.taxonomy import load_default_taxonomy
from app.uploads import normalize_photo
from scripts.sync_nextcloud_backups import (
    sync_to_nextcloud,
    validate_bwlimit,
    validate_remote,
)


def _seed_tiny_db(tmp_path: Path) -> tuple[Settings, Database, str]:
    data_dir = tmp_path / "data"
    cfg = Settings.from_env(data_dir)
    db = Database(
        db_path=cfg.db_path,
        journal_path=cfg.journal_path,
        backups_dir=cfg.backups_dir,
        backup_every_n_saves=cfg.backup_every_n_saves,
        max_backups=cfg.max_backups,
    )
    cid = "camp-sync"
    img_dir = cfg.campaigns_dir / cid / "images"
    img_dir.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (40, 120, 60)).save(buf, format="JPEG")
    raw = buf.getvalue()
    png_bytes, w, h = normalize_photo(raw)
    (img_dir / "000001.png").write_bytes(png_bytes)

    db.create_campaign(
        campaign_id=cid,
        name="Sync Test",
        description="Test",
        taxonomy=load_default_taxonomy(),
        images=[
            {
                "id": f"{cid}__IMG_001",
                "seq": 1,
                "blind_id": "IMG_001",
                "original_filename": "img1.jpg",
                "stored_relpath": "000001.png",
                "batch": 1,
                "requires_double_annotation": False,
                "is_anchor": False,
                "target_raters": 1,
                "priority": 100.0,
                "license_info": "CC-BY-4.0",
                "sha256": hashlib.sha256(raw).hexdigest(),
                "media_sha256": hashlib.sha256(png_bytes).hexdigest(),
                "width": w,
                "height": h,
            }
        ],
    )
    return cfg, db, cid


def test_validate_remote_and_bwlimit() -> None:
    assert (
        validate_remote("nextcloud:WORK/rural-labeler/")
        == "nextcloud:WORK/rural-labeler"
    )
    assert validate_bwlimit("10M") == "10M"
    for bad in (
        "",
        "-flag:path",
        "nextcloud:WORK/../secret",
        "no_colon",
        "nc:bad path",
    ):
        with pytest.raises(ValueError):
            validate_remote(bad)
    for bad_bw in ("", "-5M", "10M;rm", "fast"):
        with pytest.raises(ValueError):
            validate_bwlimit(bad_bw)


def test_read_only_settings_never_mutates_data_dir(tmp_path: Path) -> None:
    data_dir = tmp_path / "ro_data"
    data_dir.mkdir()
    cfg = Settings.from_env(data_dir, read_only=True)
    assert not (data_dir / ".admin_token").exists()
    assert not (data_dir / "journal").exists()
    assert cfg.admin_token == ""


def test_sync_incremental_storage_version_media_check_and_timestamp_prune(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, _, cid = _seed_tiny_db(tmp_path)
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    calls: list[list[str]] = []

    def fake_run(cmd, check=True, capture_output=True, text=True, timeout=None):
        calls.append(cmd)
        if "lsf" in cmd:
            # Mix old pre-crash numeric snapshots with newer timestamped snapshot
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "labeler-000000000150/\n"
                    "labeler-000000000149/\n"
                    "labeler-20261223T010000Z-wm000000000000/\n"
                ),
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_run)

    # 1. Initial sync uploads media (NO --ignore-existing!) + checks media + uploads timestamped snapshot
    r1 = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        remote_retain=2,
        rclone_bin="/usr/bin/rclone",
    )
    assert r1["synced"] is True
    assert r1["media_uploaded"] is True
    assert r1["remote_snapshot"].startswith("labeler-")
    assert "-wm000000000000" in r1["remote_snapshot"]
    assert not any("--ignore-existing" in c for c in calls)
    assert not any("--include" in c for c in calls)
    assert any("check" in c and "media/campaigns" in c[-1] for c in calls)
    assert any("check" in c and "media/exemplars" in c[-1] for c in calls)
    assert any("check" in c and "--filter" in c and "/_staging-" in c[-1] for c in calls)
    assert any(
        "moveto" in c
        and "/_staging-" in c[-2]
        and c[-1].endswith(f"/snapshots/{r1['remote_snapshot']}")
        for c in calls
    )
    # Timestamped snapshot must outrank pre-crash numeric labeler-000000000149!
    assert r1["pruned_remote"] == ["labeler-000000000149"]

    # 2. Second run with unchanged watermark & storage_version skips completely
    calls.clear()
    r2 = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        rclone_bin="/usr/bin/rclone",
    )
    assert r2["synced"] is False
    assert r2["reason"] == "unchanged"
    assert calls == []

    # 3. Non-annotation DB mutation (participant account + session) bumps storage_version -> triggers sync!
    with TestClient(create_app(cfg)) as client:
        start_res = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "labeler_name": "Alice",
                "password": "test-pass-1234",
                "requested_count": 1,
            },
        )
        assert start_res.status_code == 200, start_res.text
        sid = start_res.json()["session"]["session_id"]
        ws = client.get(f"/api/sessions/{sid}/workspace").json()
        iid = ws["images"][0]["image_id"]

        calls.clear()
        r3 = sync_to_nextcloud(
            cfg,
            backup_root,
            "nextcloud:WORK/rural-labeler",
            expected_campaigns=[cid],
            remote_retain=0,
            rclone_bin="/usr/bin/rclone",
        )
        assert r3["synced"] is True
        assert r3["event_watermark"] == 0
        assert r3["media_uploaded"] is False
        assert not any("media/" in c[-1] for c in calls)

        # 4. Record annotation event -> uploads snapshot #3 without re-uploading media; exemplars are hardlinked!
        save_res = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": iid,
                "stage0_usability": "PG_INDOOR",
                "elapsed_ms": 1200,
                "client_request_id": "req-sync-1",
            },
        )
        assert save_res.status_code == 200, save_res.text

    calls.clear()
    r4 = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        remote_retain=0,
        rclone_bin="/usr/bin/rclone",
    )
    assert r4["synced"] is True
    assert r4["event_watermark"] == 1
    assert r4["media_uploaded"] is False
    b1_ex = backup_root / "labeler-000000000001/exemplars/manifest.json"
    b3_ex = backup_root / "labeler-000000000003/exemplars/manifest.json"
    assert b1_ex.stat().st_ino == b3_ex.stat().st_ino


def test_sync_lock_contention_returns_locked(tmp_path: Path) -> None:
    cfg, _, cid = _seed_tiny_db(tmp_path)
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    lock_file = backup_root / ".nextcloud_sync.lock"
    with lock_file.open("a+", encoding="utf-8") as fh:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        res = sync_to_nextcloud(
            cfg,
            backup_root,
            "nextcloud:WORK/rural-labeler",
            expected_campaigns=[cid],
            rclone_bin="/usr/bin/rclone",
        )
        assert res == {"synced": False, "reason": "locked"}
    assert not (backup_root / ".nextcloud_sync_state.json").exists()


def test_outage_reuses_local_bundle_without_rotating_and_logs_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    cfg, _, cid = _seed_tiny_db(tmp_path)
    backup_root = tmp_path / "backups"
    backup_root.mkdir()

    def failing_run(cmd, check=True, capture_output=True, text=True, timeout=None):
        raise subprocess.CalledProcessError(1, cmd, stderr="401 Unauthorized webdav")

    monkeypatch.setattr(subprocess, "run", failing_run)
    with pytest.raises(subprocess.CalledProcessError):
        sync_to_nextcloud(
            cfg,
            backup_root,
            "nextcloud:WORK/rural-labeler",
            expected_campaigns=[cid],
            rclone_bin="/usr/bin/rclone",
        )
    assert "401 Unauthorized webdav" in caplog.text
    assert not (backup_root / ".nextcloud_sync_state.json").exists()

    # Second retry during same outage MUST reuse labeler-000000000001 (NOT create labeler-000000000002!)
    with pytest.raises(subprocess.CalledProcessError):
        sync_to_nextcloud(
            cfg,
            backup_root,
            "nextcloud:WORK/rural-labeler",
            expected_campaigns=[cid],
            rclone_bin="/usr/bin/rclone",
        )
    bundles = sorted(p.name for p in backup_root.glob("labeler-*"))
    assert bundles == ["labeler-000000000001"]

    # Once Nextcloud recovers, sync reuses existing local bundle cleanly!
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
    )
    ok = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        remote_retain=0,
        rclone_bin="/usr/bin/rclone",
    )
    assert ok["synced"] is True
    assert ok["reused_local_bundle"] is True
    assert ok["bundle"] == "labeler-000000000001"


def test_prune_failure_preserves_state_and_sweeps_orphaned_partials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, _, cid = _seed_tiny_db(tmp_path)
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    orphan = backup_root / ".partial-oom-leftover"
    orphan.mkdir()
    (orphan / "junk").write_text("x", encoding="utf-8")

    purged: list[str] = []

    def flaky_prune_run(cmd, check=True, capture_output=True, text=True, timeout=None):
        if "lsf" in cmd:
            raise subprocess.CalledProcessError(1, cmd, stderr="503 maintenance")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", flaky_prune_run)
    r1 = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        remote_retain=2,
        rclone_bin="/usr/bin/rclone",
    )
    assert not orphan.exists()
    assert r1["synced"] is True
    assert r1["pruned_remote"] == []
    assert (backup_root / ".nextcloud_sync_state.json").is_file()

    # Next run must NOT re-upload duplicate snapshot just because prune failed!
    calls: list[list[str]] = []
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **kw: (
            calls.append(cmd),
            subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
        )[1],
    )
    r2 = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        remote_retain=2,
        rclone_bin="/usr/bin/rclone",
    )
    assert r2["synced"] is False
    assert r2["reason"] == "unchanged"
    assert calls == []

    # Forced run cleans up stale remote .staging-* dirs alongside old snapshots
    def cleanup_run(cmd, check=True, capture_output=True, text=True, timeout=None):
        if "lsf" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout=(
                    "_staging-labeler-20261201T000000Z-wm000000000000/\n"
                    "labeler-20261223T010000Z-wm000000000000/\n"
                    "labeler-20261222T010000Z-wm000000000000/\n"
                    "labeler-20261221T010000Z-wm000000000000/\n"
                ),
                stderr="",
            )
        if "purge" in cmd:
            purged.append(cmd[-1])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", cleanup_run)
    r3 = sync_to_nextcloud(
        cfg,
        backup_root,
        "nextcloud:WORK/rural-labeler",
        expected_campaigns=[cid],
        remote_retain=2,
        force=True,
        rclone_bin="/usr/bin/rclone",
    )
    assert r3["synced"] is True
    assert any(
        p.endswith("/_staging-labeler-20261201T000000Z-wm000000000000") for p in purged
    )
    assert r3["pruned_remote"] == ["labeler-20261221T010000Z-wm000000000000"]
