"""Regression tests for admin labeler deletion and deep technical audit fixes."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.history import HistoryError, check_answers
from app.main import create_app
from app.recovery import mirror_matches
from app.security import MAX_TRACKED_CLIENTS, LoginRateLimiter
from scripts.rotate_backups import rotate
from tests.test_app import TEST_ADMIN_TOKEN, make_jpeg_bytes
from tests.test_integrity import photo, start, workspace

ADMIN_HDR = {"X-Admin-Token": TEST_ADMIN_TOKEN}


def _upload(client: TestClient, *files):
    res = client.post(
        "/api/admin/campaigns",
        headers=ADMIN_HDR,
        data={"name": "Test"},
        files=[("files", (name, data)) for name, data in files],
    )
    assert res.status_code == 201, res.text
    return res


def _make_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **env: str):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", TEST_ADMIN_TOKEN)
    monkeypatch.setenv("LABELER_BACKUP_EVERY_N_SAVES", "2")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    cfg = Settings.from_env(tmp_path / "data")
    return cfg


def test_admin_delete_labeler_labels_end_to_end_and_ledger_integrity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(tmp_path, monkeypatch)
    bundles_dir = tmp_path / "rotated"
    bundles_dir.mkdir()

    with TestClient(create_app(cfg)) as client:
        camp = _upload(
            client,
            ("a.png", photo()),
            ("b.png", photo()),
            ("c.png", photo()),
        ).json()["campaign"]
        cid = camp["id"]

        # Tester labels 1 image, drafts 1 image, leaves 1 unfinished in their own browser client
        tester_login = {
            "campaign_id": cid,
            "labeler_name": "tester",
            "password": "tester-pass",
        }
        with TestClient(client.app) as tester_tab:
            tsid = start(tester_tab, tester_login, count=3)
            t_imgs = [im["image_id"] for im in workspace(tester_tab, tsid)["images"]]
            assert len(t_imgs) == 3

            assert (
                tester_tab.post(
                    "/api/annotations",
                    json={
                        "session_id": tsid,
                        "image_id": t_imgs[0],
                        "stage0_usability": "PG_INDOOR",
                        "elapsed_ms": 1500,
                        "client_request_id": "tester-sub-1",
                    },
                ).status_code
                == 200
            )
            assert (
                tester_tab.post(
                    "/api/annotations",
                    json={
                        "session_id": tsid,
                        "image_id": t_imgs[1],
                        "status": "draft",
                        "stage0_usability": "PG_INDOOR",
                        "elapsed_ms": 500,
                        "client_request_id": "tester-draft-1",
                    },
                ).status_code
                == 200
            )

            # Second campaign also has a label from tester (to test scoped deletion)
            camp2 = _upload(client, ("d.png", photo())).json()["campaign"]
            cid2 = camp2["id"]
            tsid2 = start(client, {**tester_login, "campaign_id": cid2}, count=1)
            t2_img = workspace(client, tsid2)["images"][0]["image_id"]
            assert (
                client.post(
                    "/api/annotations",
                    json={
                        "session_id": tsid2,
                        "image_id": t2_img,
                        "stage0_usability": "PG_INDOOR",
                        "elapsed_ms": 900,
                        "client_request_id": "tester-c2-1",
                    },
                ).status_code
                == 200
            )

            # Rotate a backup BEFORE deletion (must stay monotonic after deletion)
            rotate(cfg, bundles_dir, [cid, cid2], retain=4)

            # Requires admin authentication
            assert (
                client.post(
                    "/api/admin/labelers/delete-labels",
                    json={"labeler_key": "tester", "campaign_id": cid},
                ).status_code
                == 401
            )

            # Scoped deletion removes only camp1 labels/drafts/assignments
            res = client.post(
                "/api/admin/labelers/delete-labels",
                headers=ADMIN_HDR,
                json={"labeler_key": "tester", "campaign_id": cid},
            )
            assert res.status_code == 200, res.text
            body = res.json()
            assert body["ok"] is True
            assert body["deleted_annotations"] == 1
            assert body["deleted_drafts"] == 1
            assert body["released_assignments"] == 3
            assert body["delete_events"] == 2
            assert body["affected_sessions"] == 1

            # Campaign 1 is completely clean and untouched (deleted user hidden from dashboard); Campaign 2 label remains intact
            stats1 = client.get(
                f"/api/admin/stats?campaign_id={cid}", headers=ADMIN_HDR
            ).json()
            assert stats1["summary"]["total_labels"] == 0
            assert stats1["summary"]["untouched_images"] == 3
            assert stats1["summary"]["leased_in_progress"] == 0
            assert stats1["summary"]["unique_labelers"] == 0
            assert stats1["labelers"] == []
            camp_by_id = {c["id"]: c for c in stats1["campaigns"]}
            assert camp_by_id[cid]["labeler_count"] == 0
            assert camp_by_id[cid2]["labeler_count"] == 1

            stats_all = client.get("/api/admin/stats", headers=ADMIN_HDR).json()
            assert stats_all["summary"]["unique_labelers"] == 1
            assert stats_all["labelers"][0]["labeler_key"] == "tester"
            assert stats_all["labelers"][0]["labels_saved"] == 1
            assert stats_all["labelers"][0]["attempts"] == 1

            exp1 = client.get(
                f"/api/admin/export/json?campaign_id={cid}&include_drafts=true",
                headers=ADMIN_HDR,
            ).json()
            assert exp1["annotation_count"] == 0

            exp2 = client.get(
                f"/api/admin/export/json?campaign_id={cid2}", headers=ADMIN_HDR
            ).json()
            assert exp2["annotation_count"] == 1

            # Stale open tab attempting to save rev 1 against tombstoned slot gets 409
            stale_save = tester_tab.post(
                "/api/annotations",
                json={
                    "session_id": tsid,
                    "image_id": t_imgs[0],
                    "stage0_usability": "PG_PORTRAIT_SELFIE",
                    "base_revision": 1,
                    "elapsed_ms": 1000,
                    "client_request_id": "tester-stale-after-delete",
                },
            )
            assert stale_save.status_code == 409

        # Real labeler immediately gets all 3 images from the untouched pool
        real_sid = start(
            client,
            {"campaign_id": cid, "labeler_name": "RealRater", "password": "real-pass"},
            count=3,
        )
        assert len(workspace(client, real_sid)["images"]) == 3

        # Tester signing back in gets a clean fresh attempt (#2), not tombstoned attempt #1
        with TestClient(client.app) as tester_client:
            restarted_sid = start(tester_client, tester_login, count=1)
            assert restarted_sid != tsid

        # NDJSON mirror and post-deletion backup rotation both validate cleanly
        with client.app.state.db.read_conn() as conn:
            assert mirror_matches(conn, cfg.journal_path)
        assert client.get("/api/health").status_code == 200
        rotate(cfg, bundles_dir, [cid, cid2], retain=4)

    # Full app restart preflight + check_answers must pass cleanly
    with TestClient(create_app(cfg)) as restarted:
        assert restarted.get("/api/health").status_code == 200

    # Tampering guard: re-inserting a deleted draft violates check_answers
    with closing(sqlite3.connect(cfg.db_path)) as conn:
        conn.row_factory = sqlite3.Row
        del_row = conn.execute(
            "SELECT session_id, image_id, revision FROM annotation_events WHERE action='delete' LIMIT 1"
        ).fetchone()
        conn.execute(
            "INSERT INTO annotation_drafts VALUES (?,?,?,?,?,?)",
            (
                del_row["session_id"],
                del_row["image_id"],
                "{}",
                del_row["revision"],
                "2026-01-01T00:00:00+00:00",
                "2026-01-01T00:00:00+00:00",
            ),
        )
        with pytest.raises(HistoryError, match="Deleted answer still present"):
            check_answers(conn)


def test_max_batch_allocation_enforced_when_requested_count_omitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(tmp_path, monkeypatch, LABELER_MAX_BATCH_ALLOCATION="2")
    with TestClient(create_app(cfg)) as client:
        camp = client.post(
            "/api/admin/campaigns",
            headers=ADMIN_HDR,
            data={"name": "Batch Cap Test", "batch_size": "5"},
            files=[("files", (f"img{i}.png", photo())) for i in range(5)],
        ).json()["campaign"]
        res = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": camp["id"],
                "labeler_name": "CapTester",
                "password": "secret-password",
            },
        )
        assert res.status_code == 200, res.text
        assert res.json()["session"]["assigned_count"] == 2


def test_publish_snapshot_uses_delete_journal_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(tmp_path, monkeypatch)
    with TestClient(create_app(cfg)) as client:
        _upload(client, ("x.png", photo()))
        snap = client.app.state.db.create_hot_backup()
        with closing(
            sqlite3.connect(snap.resolve().as_uri() + "?mode=ro", uri=True)
        ) as ro:
            mode = ro.execute("PRAGMA journal_mode").fetchone()[0]
            assert mode.lower() == "delete"


def test_exemplar_cache_control_and_closed_registration_lookup_hardening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(
        tmp_path,
        monkeypatch,
        LABELER_ALLOW_SELF_REGISTRATION="0",
    )
    with TestClient(create_app(cfg)) as client:
        camp = _upload(client, ("x.png", photo())).json()["campaign"]
        tut = client.get("/api/tutorial").json()
        ex_file = next(iter(tut["exemplars"]["_stage0"].values()))[0]["filename"]
        ex_resp = client.get(f"/exemplars/{ex_file}")
        assert ex_resp.status_code == 200
        assert ex_resp.headers["cache-control"] == "public, max-age=86400"

        # Unknown user lookup under closed registration returns uniform 401
        lu = client.post(
            "/api/sessions/lookup",
            json={
                "campaign_id": camp["id"],
                "labeler_name": "nonexistent-user",
                "password": "some-password",
            },
        )
        assert lu.status_code == 401

        # Oversized password rejected cleanly with 422
        big_pw = client.post(
            "/api/sessions/lookup",
            json={
                "campaign_id": camp["id"],
                "labeler_name": "alice",
                "password": "x" * 300,
            },
        )
        assert big_pw.status_code == 422


def test_rate_limiter_bounded_and_rightmost_forwarded_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    limiter = LoginRateLimiter(max_attempts=5, window_seconds=300)
    for i in range(MAX_TRACKED_CLIENTS + 250):
        limiter.record_failure(f"client-{i}")
    assert len(limiter._failures) <= MAX_TRACKED_CLIENTS

    cfg = _make_setup(
        tmp_path,
        monkeypatch,
        LABELER_TRUSTED_PROXIES="testclient",
        LABELER_SECURE_COOKIES="1",
    )
    with TestClient(create_app(cfg), base_url="https://testserver") as client:
        spoofed = client.post(
            "/api/admin/login",
            json={"token": TEST_ADMIN_TOKEN},
            headers={
                "Origin": "https://evil.example",
                "X-Forwarded-Host": "evil.example, labels.example.org",
            },
        )
        assert spoofed.status_code == 403

        legit = client.post(
            "/api/admin/login",
            json={"token": TEST_ADMIN_TOKEN},
            headers={
                "Origin": "https://labels.example.org",
                "X-Forwarded-Host": "evil.example, labels.example.org",
            },
        )
        assert legit.status_code == 200


def test_multi_zip_blind_id_collision_and_batch_int32_clamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(tmp_path, monkeypatch)

    def make_zip(fname: str, blind_id: str, batch: int) -> bytes:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr(fname, make_jpeg_bytes((40, 80, 120)))
            zf.writestr(
                "manifest.csv",
                f"filename,blind_id,batch\n{fname},{blind_id},{batch}\n",
            )
        return buf.getvalue()

    with TestClient(create_app(cfg)) as client:
        dup_resp = client.post(
            "/api/admin/campaigns",
            headers=ADMIN_HDR,
            data={"name": "Dup Multi ZIP"},
            files=[
                (
                    "files",
                    ("part1.zip", make_zip("p1.jpg", "SAME_ID", 1), "application/zip"),
                ),
                (
                    "files",
                    ("part2.zip", make_zip("p2.jpg", "SAME_ID", 1), "application/zip"),
                ),
            ],
        )
        assert dup_resp.status_code == 400
        assert "Duplicate blind_id" in dup_resp.text

        # Huge batch clamps cleanly to int32 max so Parquet export never overflows
        big_resp = client.post(
            "/api/admin/campaigns",
            headers=ADMIN_HDR,
            data={"name": "Huge Batch"},
            files=[
                (
                    "files",
                    (
                        "big.zip",
                        make_zip("p1.jpg", "BIG_1", 9_999_999_999),
                        "application/zip",
                    ),
                )
            ],
        )
        assert big_resp.status_code == 201
        cid = big_resp.json()["campaign"]["id"]
        sid = start(
            client,
            {"campaign_id": cid, "labeler_name": "ParquetUser", "password": "pw1234"},
            count=1,
        )
        iid = workspace(client, sid)["images"][0]["image_id"]
        assert (
            client.post(
                "/api/annotations",
                json={
                    "session_id": sid,
                    "image_id": iid,
                    "stage0_usability": "PG_INDOOR",
                    "elapsed_ms": 500,
                },
            ).status_code
            == 200
        )
        pq_resp = client.get(
            f"/api/admin/export/parquet?campaign_id={cid}", headers=ADMIN_HDR
        )
        assert pq_resp.status_code == 200
        rows = pq.read_table(io.BytesIO(pq_resp.content)).to_pylist()
        assert rows[0]["batch"] == 2_147_483_647


def test_supervise_survives_history_error_quarantine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(tmp_path, monkeypatch)
    with TestClient(create_app(cfg)) as client:
        db = client.app.state.db
        monkeypatch.setattr(
            db,
            "maintain",
            lambda force=False: (_ for _ in ()).throw(HistoryError("boom")),
        )
        db.supervise()


def test_admin_delete_submitted_plus_draft_idempotency_and_session_retirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _make_setup(tmp_path, monkeypatch)
    with TestClient(create_app(cfg)) as client:
        camp = _upload(
            client, ("a.png", photo()), ("b.png", photo()), ("c.png", photo())
        ).json()["campaign"]
        cid = camp["id"]
        login = {"campaign_id": cid, "labeler_name": "both_user", "password": "pw1234"}

        with TestClient(client.app) as tab:
            sid = start(tab, login, count=3)
            imgs = [im["image_id"] for im in workspace(tab, sid)["images"]]
            # Image 0 has BOTH a submitted answer (rev 1) AND a newer draft (rev 2); Image 1 is untouched
            assert (
                tab.post(
                    "/api/annotations",
                    json={
                        "session_id": sid,
                        "image_id": imgs[0],
                        "stage0_usability": "PG_INDOOR",
                        "elapsed_ms": 1000,
                        "client_request_id": "both-sub-1",
                    },
                ).status_code
                == 200
            )
            assert (
                tab.post(
                    "/api/annotations",
                    json={
                        "session_id": sid,
                        "image_id": imgs[0],
                        "status": "draft",
                        "base_revision": 1,
                        "stage0_usability": "PG_INDOOR",
                        "notes": "re-edit draft",
                        "elapsed_ms": 500,
                        "client_request_id": "both-draft-2",
                    },
                ).status_code
                == 200
            )

            # Delete labels: 1 submitted + 1 draft on same image -> single delete event at rev 3
            r1 = client.post(
                "/api/admin/labelers/delete-labels",
                headers=ADMIN_HDR,
                json={"labeler_key": "both_user", "campaign_id": cid},
            )
            assert r1.status_code == 200, r1.text
            b1 = r1.json()
            assert b1["deleted_annotations"] == 1
            assert b1["deleted_drafts"] == 1
            assert b1["delete_events"] == 1
            assert b1["released_assignments"] == 3

            # Repeat deletion is idempotent (0 changes)
            r2 = client.post(
                "/api/admin/labelers/delete-labels",
                headers=ADMIN_HDR,
                json={"labeler_key": "both_user", "campaign_id": cid},
            )
            assert r2.status_code == 200
            assert r2.json()["delete_events"] == 0
            assert r2.json()["released_assignments"] == 0

            # Open tab cannot resurrect the retired session via untouched base_revision=0, workspace, allocate, or explicit resume
            assert (
                tab.post(
                    "/api/annotations",
                    json={
                        "session_id": sid,
                        "image_id": imgs[1],
                        "stage0_usability": "PG_INDOOR",
                        "base_revision": 0,
                        "elapsed_ms": 500,
                        "client_request_id": "resurrect-untouched",
                    },
                ).status_code
                == 409
            )
            assert (
                tab.post(
                    "/api/annotations",
                    json={
                        "session_id": sid,
                        "image_id": imgs[0],
                        "stage0_usability": "PG_INDOOR",
                        "base_revision": 0,
                        "elapsed_ms": 500,
                        "client_request_id": "resurrect-deleted",
                    },
                ).status_code
                == 409
            )
            assert tab.get(f"/api/sessions/{sid}/workspace").status_code == 404
            assert (
                tab.post(
                    f"/api/sessions/{sid}/allocate", json={"count": 1}
                ).status_code
                == 404
            )
            assert (
                tab.post(f"/api/sessions/{sid}/release-unfinished").status_code == 404
            )
            assert (
                tab.post(
                    "/api/sessions/start",
                    json={**login, "mode": "continue", "session_id": sid},
                ).status_code
                == 404
            )
            lu = tab.post("/api/sessions/lookup", json=login).json()
            assert lu["sessions"] == []

        # Also test deleting a 0-label user who only holds active assignments
        zero_login = {
            "campaign_id": cid,
            "labeler_name": "zero_label_user",
            "password": "pw1234",
        }
        with TestClient(client.app) as zero_tab:
            zsid = start(zero_tab, zero_login, count=2)
            zimgs = [im["image_id"] for im in workspace(zero_tab, zsid)["images"]]
            rz = client.post(
                "/api/admin/labelers/delete-labels",
                headers=ADMIN_HDR,
                json={"labeler_key": "zero_label_user", "campaign_id": cid},
            )
            assert rz.status_code == 200
            assert rz.json()["released_assignments"] == 2
            assert rz.json()["delete_events"] == 0
            assert (
                zero_tab.post(
                    "/api/annotations",
                    json={
                        "session_id": zsid,
                        "image_id": zimgs[0],
                        "stage0_usability": "PG_INDOOR",
                        "base_revision": 0,
                        "elapsed_ms": 200,
                    },
                ).status_code
                == 409
            )
            assert zero_tab.get(f"/api/sessions/{zsid}/workspace").status_code == 404

    with closing(sqlite3.connect(cfg.db_path)) as conn:
        conn.row_factory = sqlite3.Row
        check_answers(conn)
        ev = conn.execute(
            "SELECT revision, action FROM annotation_events WHERE labeler_key='both_user' ORDER BY revision"
        ).fetchall()
        assert [(r["revision"], r["action"]) for r in ev] == [
            (1, "create"),
            (2, "draft"),
            (3, "delete"),
        ]


def test_rotate_disk_reserve_counts_new_campaign_media_after_previous_backup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import shutil
    from collections import namedtuple

    cfg = _make_setup(tmp_path, monkeypatch)
    bundles = tmp_path / "bundles"
    bundles.mkdir()
    with TestClient(create_app(cfg)) as client:
        c1 = _upload(client, ("one.png", photo())).json()["campaign"]["id"]
        rotate(cfg, bundles, [c1], retain=2)
        c2 = _upload(client, ("two.png", photo()), ("three.png", photo())).json()[
            "campaign"
        ]["id"]
        Usage = namedtuple("Usage", ["total", "used", "free"])
        # Sparse 120 MiB file ensures free=150 MiB passes the 100 MiB floor alone,
        # yet fails when new unlinked media_bytes (120 MiB) + 100 MiB reserve are counted.
        big_file = cfg.campaigns_dir / c2 / "images" / "big_new.png"
        with big_file.open("wb") as fh:
            fh.truncate(120 * 1024**2)
        monkeypatch.setattr(
            shutil,
            "disk_usage",
            lambda _: Usage(10**9, 10**9 - 150 * 1024**2, 150 * 1024**2),
        )
        with pytest.raises(OSError, match="Insufficient backup storage reserve"):
            rotate(cfg, bundles, [c1, c2], retain=2)
        big_file.unlink()
        # Without the extra 120 MiB file, 150 MiB free cleanly satisfies the reserve.
        dest, _ = rotate(cfg, bundles, [c1, c2], retain=2)
        assert dest.is_dir()
