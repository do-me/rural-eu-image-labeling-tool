"""Regression tests covering all Track B P0 and P1 audit fixes."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient

from app.config import PACKAGE_DIR, Settings
from app.github_sync import GithubSync, blob_id, verify_prefix
from app.history import HistoryError, check_journal
from app.main import create_app
from app.routes_labeler import BLINDED_LICENSE_NOTICE
from app.storage_lock import CrossProcessRLock
from app.taxonomy import load_default_taxonomy, validate_annotation_payload
from tests.test_app import (
    SAME_ORIGIN,
    TEST_ADMIN_TOKEN,
    make_jpeg_bytes,
    upload_sample_campaign,
)

DEFAULTS_DIR = PACKAGE_DIR / "defaults"


def _make_app_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **env: str):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", TEST_ADMIN_TOKEN)
    for key, val in env.items():
        monkeypatch.setenv(key, val)
    settings = Settings.from_env(data_dir_override=tmp_path / "data")
    app = create_app(settings)
    return app, settings


def _make_zip_with_manifest(n_images: int = 30) -> bytes:
    buf = io.BytesIO()
    rows = ["filename,priority,is_anchor,target_raters,license_info"]
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(1, n_images + 1):
            fname = f"sample_{i:03d}.jpg"
            zf.writestr(fname, make_jpeg_bytes((10 + i * 5, 110, 70)))
            is_anchor = 1 if i <= 3 else 0
            target = 4 if is_anchor else (2 if i <= 11 else 1)
            prio = 100 - i
            rows.append(
                f"{fname},{prio},{is_anchor},{target},CC BY 4.0 | Photographer {i} | Wikimedia"
            )
        zf.writestr("manifest.csv", "\n".join(rows))
    return buf.getvalue()


def _start_session(
    client: TestClient,
    campaign_id: str,
    labeler_name: str,
    requested_count: int = 10,
    mode: str = "continue",
    password: str = "secret123",
    invite_code: str = "",
):
    payload = {
        "campaign_id": campaign_id,
        "labeler_name": labeler_name,
        "password": password,
        "mode": mode,
        "requested_count": requested_count,
        "invite_code": invite_code,
    }
    return client.post("/api/sessions/start", json=payload)


def test_p0_1_strict_validation_rejects_corrupt_payloads() -> None:
    tax = load_default_taxonomy()
    base = {
        "status": "submitted",
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {"LC01": {"certainty": "clear", "subtypes": ["broadleaf"]}},
        "dominant_code": "LC01",
    }

    bad_subtype = {
        **base,
        "labels": {"LC01": {"certainty": "clear", "subtypes": ["invented_slug"]}},
    }
    _, err = validate_annotation_payload(bad_subtype, tax)
    assert err and "Unknown subtype" in err

    bad_cert = {
        **base,
        "labels": {"LC01": {"certainty": "maybe", "subtypes": ["broadleaf"]}},
    }
    _, err = validate_annotation_payload(bad_cert, tax)
    assert err and "certainty" in err.lower()

    bad_entry = {**base, "labels": {"LC01": "not-a-dict"}}
    _, err = validate_annotation_payload(bad_entry, tax)
    assert err and "Invalid label entry" in err

    bad_flag = {**base, "flagged_uncertain": "yes"}
    _, err = validate_annotation_payload(bad_flag, tax)
    assert err and "boolean" in err.lower()

    bad_unclear = {
        **base,
        "labels": {
            "OR03b": {
                "certainty": "clear",
                "subtypes": ["role_unclear", "companion_or_riding_cued"],
            }
        },
        "dominant_code": "OR03b",
    }
    _, err = validate_annotation_payload(bad_unclear, tax)
    assert err and "select the unclear subtype alone" in err

    non_outdoor_with_labels = {
        "status": "submitted",
        "stage0_usability": "PG_INDOOR",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {"LC01": {"certainty": "clear", "subtypes": ["broadleaf"]}},
        "dominant_code": "LC01",
    }
    _, err = validate_annotation_payload(non_outdoor_with_labels, tax)
    assert err and "non-outdoor" in err.lower()


def test_p0_2_structural_taxonomy_identity_preflight(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, settings = _make_app_client(tmp_path, monkeypatch)
    with TestClient(app) as client:
        upload_sample_campaign(client, n_images=2)

    backup_copy = settings.backups_dir / "annotations_20261218_000000_000001.sqlite"
    backup_copy.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings.db_path)) as src:
        with closing(sqlite3.connect(backup_copy)) as dst:
            src.backup(dst)

    # Prose/UI tightening on backup must pass structural identity check
    with closing(sqlite3.connect(backup_copy)) as conn:
        raw_tax = json.loads(
            conn.execute("SELECT taxonomy_json FROM campaigns LIMIT 1").fetchone()[0]
        )
        raw_tax["axes"][0]["labels"][0]["summary"] = "Earlier wording before UI polish"
        raw_tax["axes"][0]["labels"][0]["exclusive_subtypes"] = False
        conn.execute("UPDATE campaigns SET taxonomy_json = ?", (json.dumps(raw_tax),))
        conn.commit()

    with TestClient(create_app(settings)) as client2:
        assert client2.get("/api/health").status_code == 200

    # Structural version/code mutation on backup must still hard-fail preflight
    with closing(sqlite3.connect(backup_copy)) as conn:
        raw_tax["version"] = "9.9.9-broken"
        conn.execute("UPDATE campaigns SET taxonomy_json = ?", (json.dumps(raw_tax),))
        conn.commit()

    with pytest.raises(HistoryError, match="Campaign identity differs"):
        create_app(settings)


def test_p0_3_cross_process_rlock_and_batched_journal(tmp_path: Path) -> None:
    lock = CrossProcessRLock(tmp_path / ".storage.lock")
    order: list[str] = []

    def worker() -> None:
        with lock:
            order.append("worker")

    with lock:
        with lock:
            t = threading.Thread(target=worker)
            t.start()
            time.sleep(0.05)
            assert order == []
    t.join(timeout=2.0)
    assert order == ["worker"]

    db_path = tmp_path / "batch.sqlite"
    journal_path = tmp_path / "journal.ndjson"
    with closing(sqlite3.connect(db_path)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """CREATE TABLE annotation_events (
                event_id INTEGER PRIMARY KEY, campaign_id TEXT, session_id TEXT,
                image_id TEXT, blind_id TEXT, labeler_key TEXT, attempt_no INTEGER,
                revision INTEGER, action TEXT, payload_json TEXT,
                client_request_id TEXT, created_at TEXT
            )"""
        )
        lines: list[str] = []
        rows = []
        for i in range(1, 601):
            payload = {"status": "submitted", "idx": i}
            p_raw = json.dumps(payload, sort_keys=True, separators=(",", ":"))
            rows.append(
                (
                    i,
                    "c1",
                    "s1",
                    f"img_{i:04d}",
                    f"BL_{i:04d}",
                    "alice",
                    1,
                    1,
                    "create",
                    p_raw,
                    f"req_{i}",
                    "2026-12-21T00:00:00Z",
                )
            )
            entry = {
                "event_id": i,
                "campaign_id": "c1",
                "session_id": "s1",
                "image_id": f"img_{i:04d}",
                "blind_id": f"BL_{i:04d}",
                "labeler_key": "alice",
                "attempt_no": 1,
                "revision": 1,
                "action": "create",
                "payload": payload,
                "client_request_id": f"req_{i}",
                "created_at": "2026-12-21T00:00:00Z",
            }
            lines.append(json.dumps(entry, sort_keys=True))
        conn.executemany(
            "INSERT INTO annotation_events VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        conn.commit()
        journal_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        check_journal(conn, journal_path)


def test_p0_4_github_sync_delta_cache_and_nonfatal_boot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        GithubSync,
        "request",
        lambda self, path, body=None: (_ for _ in ()).throw(OSError("offline")),
    )
    app, _ = _make_app_client(
        tmp_path,
        monkeypatch,
        LABELER_GITHUB_REPO="do-me/nonexistent-repo-for-boot-test",
        LABELER_GITHUB_REPO_ID="123456789",
        LABELER_GITHUB_TOKEN="ghp_fake_token_value",
        LABELER_GITHUB_MODE="background",
    )

    # Server must boot cleanly even when GitHub is offline, surfacing degraded on /api/health
    with TestClient(app) as client:
        resp = client.get("/api/health")
        assert resp.status_code == 503
        health = resp.json()
        assert health["status"] == "degraded"
        assert health["github_mode"] == "background"

    # Delta cache must skip re-reading previously verified batches and catch missing batches
    with closing(sqlite3.connect(":memory:")) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute(
            """CREATE TABLE campaign_images (
                id TEXT PRIMARY KEY, public_id TEXT, sha256 TEXT, media_sha256 TEXT
            )"""
        )
        conn.execute(
            """CREATE TABLE annotation_events (
                event_id INTEGER PRIMARY KEY, campaign_id TEXT, session_id TEXT,
                image_id TEXT, blind_id TEXT, labeler_key TEXT, attempt_no INTEGER,
                revision INTEGER, action TEXT, payload_json TEXT,
                client_request_id TEXT, created_at TEXT
            )"""
        )
        conn.execute("INSERT INTO campaign_images VALUES ('img1', 'pub1', 'h1', 'm1')")
        conn.execute(
            """INSERT INTO annotation_events VALUES
            (1, 'c1', 's1', 'img1', 'BL_1', 'alice', 1, 1, 'create', '{}', 'req1', '2026-12-21T00:00:00Z')"""
        )
        line = (
            json.dumps(
                {
                    "action": "create",
                    "attempt_no": 1,
                    "blind_id": "BL_1",
                    "campaign_id": "c1",
                    "client_request_id": "req1",
                    "created_at": "2026-12-21T00:00:00Z",
                    "event_id": 1,
                    "image_id": "img1",
                    "labeler_key": "alice",
                    "media_sha256": "m1",
                    "original_sha256": "h1",
                    "payload": {},
                    "public_id": "pub1",
                    "revision": 1,
                    "session_id": "s1",
                },
                sort_keys=True,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            + "\n"
        ).encode()
        sha = blob_id(line)
        tree = {
            "truncated": False,
            "tree": [
                {
                    "path": "results/000000000001-000000000001.jsonl",
                    "mode": "100644",
                    "sha": sha,
                }
            ],
        }
        cache: dict[str, tuple[int, int, str]] = {}
        assert verify_prefix(tree, conn, cache) == 1
        assert "results/000000000001-000000000001.jsonl" in cache
        assert verify_prefix(tree, conn, cache) == 1
        with pytest.raises(HistoryError, match="Previously verified"):
            verify_prefix({"truncated": False, "tree": []}, conn, cache)


def test_p0_5_license_blinding_and_export_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _make_app_client(tmp_path, monkeypatch)
    with TestClient(app) as client:
        zip_bytes = _make_zip_with_manifest(n_images=6)
        resp = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
            data={"name": "Blinded EU", "allow_overlap": "true", "batch_size": "6"},
            files=[("files", ("bundle.zip", zip_bytes, "application/zip"))],
        )
        assert resp.status_code == 201, resp.text
        camp_id = resp.json()["campaign"]["id"]

        sess = _start_session(client, camp_id, "Alice", requested_count=6).json()[
            "session"
        ]
        ws = client.get(f"/api/sessions/{sess['session_id']}/workspace").json()
        for item in ws["images"]:
            assert item["license_info"] == BLINDED_LICENSE_NOTICE
            assert "Photographer" not in item["license_info"]
            assert "Wikimedia" not in item["license_info"]

        img0 = ws["images"][0]
        save = client.post(
            "/api/annotations",
            headers=SAME_ORIGIN,
            json={
                "session_id": sess["session_id"],
                "image_id": img0["image_id"],
                "status": "submitted",
                "base_revision": 0,
                "client_request_id": "req-blind-1",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"LC02": {"certainty": "clear", "subtypes": []}},
                "dominant_code": "LC02",
            },
        )
        assert save.status_code == 200, save.text

        js = client.get(
            "/api/admin/export/json", headers={"X-Admin-Token": TEST_ADMIN_TOKEN}
        ).json()
        rec = js["annotations"][0]
        assert "Photographer" in rec["license_info"]
        assert isinstance(rec["is_anchor"], bool)

        pq_resp = client.get(
            "/api/admin/export/parquet", headers={"X-Admin-Token": TEST_ADMIN_TOKEN}
        )
        assert pq_resp.status_code == 200
        tbl = pq.read_table(io.BytesIO(pq_resp.content))
        assert "license_info" in tbl.column_names
        assert "is_anchor" in tbl.column_names
        assert "Photographer" in tbl.column("license_info")[0].as_py()


def test_p0_6_registration_gates_batch_cap_csrf_and_ip_rate_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _make_app_client(
        tmp_path,
        monkeypatch,
        LABELER_INVITE_CODE="RURAL-2026",
        LABELER_MAX_BATCH_ALLOCATION="4",
    )
    with TestClient(app) as client:
        camp = upload_sample_campaign(client, n_images=10)

        bad = _start_session(
            client, camp["id"], "Bob", requested_count=3, invite_code="WRONG"
        )
        assert bad.status_code == 403

        # Requested count above max_batch_allocation is clamped to 4
        capped = _start_session(
            client, camp["id"], "Bob", requested_count=10, invite_code="RURAL-2026"
        )
        assert capped.status_code == 200
        sess = capped.json()["session"]
        ws = client.get(f"/api/sessions/{sess['session_id']}/workspace").json()
        assert len(ws["images"]) == 4

        # Cross-origin cookie mutation blocked (403)
        evil = client.post(
            "/api/annotations",
            headers={"Origin": "https://evil.example"},
            json={
                "session_id": sess["session_id"],
                "image_id": ws["images"][0]["image_id"],
                "status": "draft",
                "base_revision": 0,
                "client_request_id": "req-evil-1",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {},
            },
        )
        assert evil.status_code == 403

        good = client.post(
            "/api/annotations",
            headers=SAME_ORIGIN,
            json={
                "session_id": sess["session_id"],
                "image_id": ws["images"][0]["image_id"],
                "status": "draft",
                "base_revision": 0,
                "client_request_id": "req-good-1",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {},
            },
        )
        assert good.status_code == 200

    app_closed, _ = _make_app_client(
        tmp_path,
        monkeypatch,
        LABELER_ALLOW_SELF_REGISTRATION="false",
        LABELER_INVITE_CODE="",
    )
    with TestClient(app_closed) as client2:
        new_user = _start_session(client2, camp["id"], "Stranger", requested_count=2)
        assert new_user.status_code == 403

        # Per-IP rate limit triggers 429 across rotating usernames
        statuses = [
            _start_session(
                client2, camp["id"], f"Spam_{i}", requested_count=2
            ).status_code
            for i in range(35)
        ]
        assert 429 in statuses


def test_p0_7_and_p1_allocator_irr_anchors_flags_and_resurrection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _make_app_client(tmp_path, monkeypatch)
    with TestClient(app) as client:
        resp = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
            data={
                "name": "IRR Anchor Study",
                "allow_overlap": "false",
                "batch_size": "15",
            },
            files=[
                (
                    "files",
                    (
                        "irr.zip",
                        _make_zip_with_manifest(n_images=30),
                        "application/zip",
                    ),
                )
            ],
        )
        assert resp.status_code == 201, resp.text
        camp_id = resp.json()["campaign"]["id"]

        ws_admin = client.get(
            f"/api/admin/stats?campaign_id={camp_id}",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
        ).json()
        assert ws_admin["campaigns"][0]["anchor_target_images"] == 3

        assigned_by_rater: dict[str, list[str]] = {}
        sessions: dict[str, dict] = {}
        for rater in ("Rater_B", "Rater_C", "Rater_A"):
            s = _start_session(client, camp_id, rater, requested_count=15).json()[
                "session"
            ]
            sessions[rater] = s
            ws = client.get(f"/api/sessions/{s['session_id']}/workspace").json()
            ids = [im["image_id"] for im in ws["images"]]
            assigned_by_rater[rater] = ids
            assert len(ids) == len(set(ids))

        # Concurrent 2nd-pass IRR + anchors create cross-rater overlap even while leases are open
        overlap_ab = set(assigned_by_rater["Rater_A"]) & set(
            assigned_by_rater["Rater_B"]
        )
        assert len(overlap_ab) >= 2

        # Submit one image & save draft on second image for Rater_A
        sid_a = sessions["Rater_A"]["session_id"]
        first_img = assigned_by_rater["Rater_A"][0]
        save = client.post(
            "/api/annotations",
            headers=SAME_ORIGIN,
            json={
                "session_id": sid_a,
                "image_id": first_img,
                "status": "submitted",
                "base_revision": 0,
                "client_request_id": "req-rater-a-1",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"LC02": {"certainty": "clear", "subtypes": []}},
                "dominant_code": "LC02",
                "elapsed_ms": 14500,
            },
        )
        assert save.status_code == 200

        second_img = assigned_by_rater["Rater_A"][1]
        draft_save = client.post(
            "/api/annotations",
            headers=SAME_ORIGIN,
            json={
                "session_id": sid_a,
                "image_id": second_img,
                "status": "draft",
                "base_revision": 0,
                "client_request_id": "req-rater-a-draft",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"LC03": {"certainty": "clear", "subtypes": []}},
            },
        )
        assert draft_save.status_code == 200

        # Starting a brand-new session for Rater_A with allow_overlap=false must NOT reassign first_img
        s_new = _start_session(
            client, camp_id, "Rater_A", requested_count=5, mode="fresh"
        ).json()["session"]
        ws_new = client.get(f"/api/sessions/{s_new['session_id']}/workspace").json()
        assert first_img not in {im["image_id"] for im in ws_new["images"]}

        # Test admin flags update endpoint
        flag_resp = client.post(
            f"/api/admin/campaigns/{camp_id}/flags",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
            json={"flags": {first_img: {"is_anchor": True, "target_raters": 5}}},
        )
        assert flag_resp.status_code == 200
        assert flag_resp.json()["updated_count"] == 1

        # Verify mean_sec and p90_sec pacing metrics on stats
        stats = client.get(
            "/api/admin/stats", headers={"X-Admin-Token": TEST_ADMIN_TOKEN}
        ).json()
        r_a = next(r for r in stats["labelers"] if r["labeler_name"] == "Rater_A")
        assert r_a["mean_sec"] is not None and r_a["p90_sec"] is not None


def test_p1_8_and_p1_9_raw_tutorial_and_exemplar_manifest_integrity() -> None:
    tax = load_default_taxonomy()
    raw_tut_path = DEFAULTS_DIR / "tutorial" / "tutorial_20.json"
    raw_tut = json.loads(raw_tut_path.read_text(encoding="utf-8"))
    assert len(raw_tut["items"]) == 20

    tut_17 = None
    for item in raw_tut["items"]:
        img_path = DEFAULTS_DIR / "tutorial" / "images" / item["filename"]
        assert img_path.is_file(), f"Missing tutorial image {img_path}"
        cleaned, err = validate_annotation_payload(item["annotation"], tax)
        assert err is None and cleaned is not None, (
            f"{item['blind_id']} failed raw validation: {err}"
        )
        if item["blind_id"] == "TUT_17":
            tut_17 = item

    assert tut_17 is not None
    assert tut_17["annotation"].get("dominant_tie") is True

    ex_dir = DEFAULTS_DIR / "exemplars"
    manifest = json.loads((ex_dir / "manifest.json").read_text(encoding="utf-8"))
    for parent, promoted_fn in [
        ("CM05", "CM05_field_hedge_or_bocage.jpg"),
        ("BF09", "BF09_bus_or_tram_stop.jpg"),
        ("BF15", "BF15_signage_or_waymark.jpg"),
        ("BF07", "BF07_paved_road.jpg"),
    ]:
        fns = [entry["filename"] for entry in manifest[parent]]
        assert promoted_fn in fns, f"{promoted_fn} missing from {parent} parent tiles"

    assert manifest["LC13"][0]["artist"] == "Wolfgang Moroder"
    assert manifest["LC14"][1]["artist"] == "Bar Harel"
    for key, val in manifest.items():
        if isinstance(val, list):
            for entry in val:
                assert (ex_dir / entry["filename"]).is_file()
        elif key == "_subtypes":
            for entry in val.values():
                assert (ex_dir / entry["filename"]).is_file()
        elif key == "_stage0":
            for entries in val.values():
                for entry in entries:
                    assert (ex_dir / entry["filename"]).is_file()
