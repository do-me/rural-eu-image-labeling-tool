"""Automated durability, concurrency, security, upload, custom-taxonomy, and export tests."""

from __future__ import annotations

import io
import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app

TEST_ADMIN_TOKEN = "test-admin-secret-token-987654321"
SAME_ORIGIN = {"Origin": "http://testserver"}


def make_jpeg_bytes(
    color: tuple[int, int, int] = (40, 120, 60), size: tuple[int, int] = (128, 96)
) -> bytes:
    im = Image.new("RGB", size, color)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


@pytest.fixture()
def client_and_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", TEST_ADMIN_TOKEN)
    monkeypatch.setenv("LABELER_BACKUP_EVERY_N_SAVES", "5")
    settings = Settings.from_env(data_dir_override=tmp_path / "data")
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, settings


def upload_sample_campaign(
    client: TestClient, name: str = "Pilot EU", n_images: int = 5
) -> dict:
    files = [
        (
            "files",
            (f"rural_{i:02d}.jpg", make_jpeg_bytes((20 * i, 100, 50)), "image/jpeg"),
        )
        for i in range(1, n_images + 1)
    ]
    resp = client.post(
        "/api/admin/campaigns",
        headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
        data={
            "name": name,
            "allow_overlap": "true",
            "description": "Test campaign",
            "batch_size": "50",
        },
        files=files,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["campaign"]


def test_admin_auth_csrf_csp_and_rate_limiting(client_and_settings):
    client, _ = client_and_settings
    health = client.get("/api/health")
    assert health.status_code == 200
    assert "'unsafe-inline'" not in health.headers["content-security-policy"]
    assert health.headers["cache-control"] == "no-store"

    assert client.get("/api/admin/stats").status_code == 401
    assert client.get("/api/admin/export/json").status_code == 401
    assert client.get("/api/admin/export/parquet").status_code == 401

    assert (
        client.post(
            "/api/admin/login", json={"token": "wrong-token"}, headers=SAME_ORIGIN
        ).status_code
        == 401
    )

    ok = client.post(
        "/api/admin/login", json={"token": TEST_ADMIN_TOKEN}, headers=SAME_ORIGIN
    )
    assert ok.status_code == 200
    assert client.get("/api/admin/me").json()["authenticated"] is True
    assert client.get("/api/admin/stats").status_code == 200

    # Fail-closed CSRF checks on cookie-authenticated mutations
    assert client.post("/api/admin/logout").status_code == 403
    assert (
        client.post("/api/admin/logout", headers={"Origin": "null"}).status_code == 403
    )
    assert (
        client.post(
            "/api/admin/logout", headers={"Origin": "https://evil.example"}
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/admin/logout", headers={**SAME_ORIGIN, "Sec-Fetch-Site": "cross-site"}
        ).status_code
        == 403
    )

    # Content-Disposition header injection rejection
    assert client.get('/api/admin/export/json?campaign_id=bad"name').status_code == 400
    assert client.get("/api/admin/export/parquet?campaign_id=../etc").status_code == 400

    assert client.post("/api/admin/logout", headers=SAME_ORIGIN).status_code == 200
    assert client.get("/api/admin/stats").status_code == 401

    # X-Admin-Token brute-force rate limit triggers 429
    for _ in range(10):
        r = client.get("/api/admin/stats", headers={"X-Admin-Token": "bad-guess"})
        assert r.status_code == 401
    blocked = client.get("/api/admin/stats", headers={"X-Admin-Token": "bad-guess"})
    assert blocked.status_code == 429


def test_campaign_upload_zip_custom_taxonomy_and_rejections(client_and_settings):
    client, _ = client_and_settings
    headers = {"X-Admin-Token": TEST_ADMIN_TOKEN}

    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        zf.writestr("folder/farm_01.jpg", make_jpeg_bytes((10, 80, 30)))
        zf.writestr("folder/meadow_02.jpg", make_jpeg_bytes((40, 140, 60)))
        zf.writestr("__MACOSX/._farm_01.jpg", b"junk")
    resp = client.post(
        "/api/admin/campaigns",
        headers=headers,
        data={"name": "Zip Campaign"},
        files=[("files", ("batch.zip", zbuf.getvalue(), "application/zip"))],
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["campaign"]["image_count"] == 2

    # Custom taxonomy with non-GRANULAR Stage-0 codes works end-to-end
    custom_tax = {
        "stage_0_photo_gate": {
            "scene_usability": {
                "options": [
                    {
                        "code": "VALID_SCENE",
                        "label": "Valid",
                        "proceed_to_layer_1": True,
                    },
                    {"code": "REJECT", "label": "Reject", "proceed_to_layer_1": False},
                ]
            },
            "viewpoint": {"options": [{"code": "EYE", "label": "Eye level"}]},
        },
        "axes": [
            {
                "id": "custom_ax",
                "label": "Custom Axis",
                "labels": [
                    {
                        "code": "C1",
                        "label": "Hedgerow",
                        "definition": "Visible hedgerow",
                    }
                ],
            }
        ],
    }
    r_cust = client.post(
        "/api/admin/campaigns",
        headers=headers,
        data={"name": "Custom Tax Campaign"},
        files=[
            ("files", ("hedge.jpg", make_jpeg_bytes((20, 140, 20)), "image/jpeg")),
            (
                "taxonomy_file",
                (
                    "tax.json",
                    json.dumps(custom_tax).encode("utf-8"),
                    "application/json",
                ),
            ),
        ],
    )
    assert r_cust.status_code == 201, r_cust.text
    cust_cid = r_cust.json()["campaign"]["id"]
    sess = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cust_cid,
            "password": "test",
            "labeler_name": "Tester",
            "mode": "continue",
        },
    ).json()["session"]
    ws = client.get(f"/api/sessions/{sess['session_id']}/workspace").json()
    save_ok = client.post(
        "/api/annotations",
        json={
            "session_id": sess["session_id"],
            "image_id": ws["images"][0]["image_id"],
            "stage0_usability": "VALID_SCENE",
            "stage0_viewpoint": "EYE",
            "labels": {"C1": {"certainty": "clear", "subtypes": []}},
        },
    )
    assert save_ok.status_code == 200

    # Path traversal inside ZIP must fail cleanly
    bad_zip = io.BytesIO()
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.jpg", make_jpeg_bytes())
    assert (
        client.post(
            "/api/admin/campaigns",
            headers=headers,
            data={"name": "Bad Zip"},
            files=[("files", ("bad.zip", bad_zip.getvalue(), "application/zip"))],
        ).status_code
        == 400
    )

    # Corrupt non-image disguised as .jpg must be rejected
    assert (
        client.post(
            "/api/admin/campaigns",
            headers=headers,
            data={"name": "Fake Image"},
            files=[("files", ("evil.jpg", b"not actually a jpeg", "image/jpeg"))],
        ).status_code
        == 400
    )


def test_return_user_zero_overwrite_conflict_and_archive_enforcement(
    client_and_settings,
):
    client, settings = client_and_settings
    camp = upload_sample_campaign(client, name="Zero Overwrite Test", n_images=4)
    cid = camp["id"]
    headers = {"X-Admin-Token": TEST_ADMIN_TOKEN}

    lu1 = client.post(
        "/api/sessions/lookup",
        json={"campaign_id": cid, "password": "test", "labeler_name": "Anna"},
    ).json()
    assert lu1["has_previous_labels"] is False

    s1 = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Anna",
            "mode": "continue",
        },
    ).json()["session"]
    assert s1["attempt_no"] == 1

    ws1 = client.get(f"/api/sessions/{s1['session_id']}/workspace").json()
    img1 = ws1["images"][0]["image_id"]
    img2 = ws1["images"][1]["image_id"]

    # Campaign media should not persist in a shared browser cache.
    img_resp = client.get(f"/api/campaigns/{cid}/images/{img2}")
    assert img_resp.status_code == 200
    assert "no-store" in img_resp.headers["cache-control"]

    save1 = client.post(
        "/api/annotations",
        json={
            "session_id": s1["session_id"],
            "image_id": img1,
            "client_request_id": "req-anna-1",
            "stage0_usability": "PG_OUTDOOR_SCENE",
            "stage0_viewpoint": "VP_GROUND",
            "labels": {"LC01": {"certainty": "clear", "subtypes": []}},
            "dominant_code": "LC01",
            "elapsed_ms": 4200,
        },
    )
    assert save1.status_code == 200
    assert save1.json()["saved"]["revision"] == 1

    # Identical retry deduplicates cleanly
    dup = client.post(
        "/api/annotations",
        json={
            "session_id": s1["session_id"],
            "image_id": img1,
            "client_request_id": "req-anna-1",
            "stage0_usability": "PG_OUTDOOR_SCENE",
            "stage0_viewpoint": "VP_GROUND",
            "labels": {"LC01": {"certainty": "clear", "subtypes": []}},
            "dominant_code": "LC01",
            "elapsed_ms": 4200,
        },
    )
    assert dup.status_code == 200
    assert dup.json()["deduplicated"] is True

    # Reusing client_request_id for a different image returns 409 Conflict
    conflict = client.post(
        "/api/annotations",
        json={
            "session_id": s1["session_id"],
            "image_id": img2,
            "client_request_id": "req-anna-1",
            "stage0_usability": "PG_INDOOR",
            "labels": {},
        },
    )
    assert conflict.status_code == 409

    # Returning case-insensitively triggers return prompt and continues at index 1
    lu2 = client.post(
        "/api/sessions/lookup",
        json={"campaign_id": cid, "password": "test", "labeler_name": "  anna "},
    ).json()
    assert lu2["has_previous_labels"] is True
    assert lu2["latest_session"]["labeled_count"] == 1

    s1_resumed = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "anna",
            "mode": "continue",
        },
    ).json()["session"]
    assert s1_resumed["session_id"] == s1["session_id"]
    assert (
        client.get(f"/api/sessions/{s1_resumed['session_id']}/workspace").json()[
            "first_unlabeled_index"
        ]
        == 1
    )

    # "Start fresh" creates Attempt #2 and NEVER modifies Attempt #1
    s2 = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Anna",
            "mode": "fresh",
        },
    ).json()["session"]
    assert s2["attempt_no"] == 2
    assert (
        client.post(
            "/api/annotations",
            json={
                "session_id": s2["session_id"],
                "image_id": img1,
                "stage0_usability": "PG_INDOOR",
                "labels": {},
                "elapsed_ms": 1800,
            },
        ).status_code
        == 200
    )

    # Verify BOTH attempts coexist in JSON export, Parquet export, and NDJSON journal
    j_export = client.get("/api/admin/export/json", headers=headers).json()
    assert j_export["annotation_count"] == 2
    assert j_export["event_count"] == 2
    assert {
        (a["attempt_no"], a["stage0_usability"]) for a in j_export["annotations"]
    } == {
        (1, "PG_OUTDOOR_SCENE"),
        (2, "PG_INDOOR"),
    }

    pq_resp = client.get("/api/admin/export/parquet", headers=headers)
    assert pq_resp.status_code == 200
    tbl = pq.read_table(io.BytesIO(pq_resp.content))
    assert tbl.num_rows == 2
    assert set(tbl.column("attempt_no").to_pylist()) == {1, 2}
    assert set(tbl.column("original_filename").to_pylist()) == {
        im["original_filename"]
        for im in client.app.state.db.get_campaign_images(cid)
        if im["public_id"] == img1
    }
    assert (
        len(settings.journal_path.read_text(encoding="utf-8").strip().splitlines()) == 2
    )

    # Archiving campaign blocks new lookups, workspace reads, image fetches, and writes (exports remain readable)
    assert (
        client.patch(
            f"/api/admin/campaigns/{cid}", headers=headers, json={"is_active": False}
        ).status_code
        == 200
    )
    assert (
        client.post(
            "/api/sessions/lookup",
            json={"campaign_id": cid, "password": "test", "labeler_name": "Bob"},
        ).status_code
        == 403
    )
    assert client.get(f"/api/sessions/{s2['session_id']}/workspace").status_code == 403
    assert client.get(f"/api/campaigns/{cid}/images/{img2}").status_code == 403
    assert (
        client.post(
            "/api/annotations",
            json={
                "session_id": s2["session_id"],
                "image_id": img2,
                "stage0_usability": "PG_INDOOR",
                "labels": {},
            },
        ).status_code
        == 403
    )
    assert (
        client.get(
            f"/api/admin/export/json?campaign_id={cid}", headers=headers
        ).status_code
        == 200
    )


def test_concurrent_multi_labeler_writes_zero_loss_and_hot_backup(client_and_settings):
    client, settings = client_and_settings
    camp = upload_sample_campaign(client, name="Concurrency Stress", n_images=8)
    cid = camp["id"]

    raters = [TestClient(client.app) for _ in range(8)]
    sessions = [
        raters[i]
        .post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": f"rater_{i:02d}",
                "mode": "continue",
            },
        )
        .json()["session"]
        for i in range(8)
    ]
    ws = raters[0].get(f"/api/sessions/{sessions[0]['session_id']}/workspace").json()
    image_ids = [im["image_id"] for im in ws["images"]]
    jobs = [
        (s["session_id"], iid, idx)
        for idx, s in enumerate(sessions)
        for iid in image_ids
    ]

    def worker(job):
        sid, iid, idx = job
        return (
            raters[idx]
            .post(
                "/api/annotations",
                json={
                    "session_id": sid,
                    "image_id": iid,
                    "stage0_usability": "PG_OUTDOOR_SCENE",
                    "stage0_viewpoint": "VP_GROUND",
                    "labels": {
                        "LC01": {"certainty": "clear", "subtypes": []},
                        "AC01": {"certainty": "probable", "subtypes": []},
                    },
                    "dominant_code": "LC01",
                    "elapsed_ms": 2000 + idx * 100,
                },
            )
            .status_code
        )

    with ThreadPoolExecutor(max_workers=16) as pool:
        codes = list(pool.map(worker, jobs))
    assert all(c == 200 for c in codes)

    headers = {"X-Admin-Token": TEST_ADMIN_TOKEN}
    stats = client.get("/api/admin/stats", headers=headers).json()
    assert stats["summary"]["total_labels"] == 64
    assert stats["summary"]["total_events"] == 64
    assert stats["summary"]["unique_labelers"] == 8
    assert stats["summary"]["double_coded_images"] == 8
    assert stats["summary"]["backup_count"] >= 1
    assert stats["summary"]["backup_every_n_saves"] == 5

    # Verify strict monotonic event_id ordering in NDJSON mirror
    journal_events = [
        json.loads(line)
        for line in settings.journal_path.read_text(encoding="utf-8")
        .strip()
        .splitlines()
    ]
    assert len(journal_events) == 64
    assert [e["event_id"] for e in journal_events] == list(range(1, 65))

    bk = client.get("/api/admin/backup/sqlite", headers=headers)
    assert bk.status_code == 200
    snap_file = settings.data_dir / "downloaded_snap.sqlite"
    snap_file.write_bytes(bk.content)
    with sqlite3.connect(snap_file) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert conn.execute("SELECT COUNT(*) FROM annotations").fetchone()[0] == 64
