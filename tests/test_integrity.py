"""Cross-layer regressions for participant isolation, storage, and recovery."""

import io
import json
import shutil
import sqlite3
import sys
import zipfile

import pyarrow.parquet as pq
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db as database
from app import db_campaigns, recovery, routes_admin
from app.config import Settings
from app.exports import build_json_export_bytes, stream_events
from app.main import create_app
from app.recovery import last_snapshot, mirror_matches
from app.uploads import normalize_photo
from scripts import seed_eu27_campaign
from scripts.backup_campaigns import create_backup, verify_backup
from scripts.build_demo_site import build_demo_site

ADMIN = {"X-Admin-Token": "tests-admin-only-123456"}
SECRET = "location-marker-123"


def photo(fmt="PNG", exif=False):
    buf = io.BytesIO()
    metadata = Image.Exif()
    metadata[270] = SECRET
    metadata[274] = 6
    kwargs = {"exif": metadata} if exif else {}
    Image.new("RGB", (96, 64), "purple").save(buf, format=fmt, **kwargs)
    return buf.getvalue()


def upload(client, *files):
    return client.post(
        "/api/admin/campaigns",
        headers=ADMIN,
        data={"name": "Test"},
        files=[("files", (name, data)) for name, data in files],
    )


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", ADMIN["X-Admin-Token"])
    monkeypatch.setenv("LABELER_BACKUP_EVERY_N_SAVES", "2")
    cfg = Settings.from_env(tmp_path / "data")
    with TestClient(create_app(cfg)) as client:
        camp = upload(
            client,
            (SECRET + ".jpg", photo("JPEG", True)),
            ("example.png", photo()),
            ("web.webp", photo("WEBP")),
        ).json()["campaign"]
        yield (
            client,
            cfg,
            {"campaign_id": camp["id"], "labeler_name": "Ava", "password": "1234"},
        )


def start(client, login, count=1):
    res = client.post("/api/sessions/start", json={**login, "requested_count": count})
    assert res.status_code == 200, res.text
    session = res.json()["session"]
    assert "breakdown" not in res.text and "coverage" not in res.text
    return session["session_id"]


def workspace(client, sid):
    res = client.get(f"/api/sessions/{sid}/workspace")
    assert res.status_code == 200, res.text
    return res.json()


def label(client, sid):
    return {
        "session_id": sid,
        "image_id": workspace(client, sid)["images"][0]["image_id"],
        "stage0_usability": "PG_INDOOR",
        "elapsed_ms": 2000,
    }


def test_identity_and_media(setup):
    client, cfg, login = setup
    assert (
        client.post(
            "/api/sessions/start", json={**login, "password": "abc"}
        ).status_code
        == 400
    )
    assert (
        client.post("/api/sessions/start", json={**login, "password": None}).status_code
        == 422
    )
    sid = start(client, login, 3)
    ws = workspace(client, sid)
    assert SECRET not in json.dumps(ws)
    assert "coverage" not in ws
    assert len(ws["images"]) == 3
    for image in ws["images"]:
        assert len(image["image_id"]) == 32
        response = client.get(image["url"])
        assert response.status_code == 200 and SECRET.encode() not in response.content
        with Image.open(io.BytesIO(response.content)) as pic:
            assert not pic.getexif()
    with TestClient(client.app) as stranger:
        wrong = {**login, "labeler_name": " ava ", "password": "abcd", "mode": "fresh"}
        for action in ("lookup", "start"):
            assert (
                stranger.post("/api/sessions/" + action, json=wrong).status_code == 401
            )
        for action in ("allocate", "release-unfinished"):
            assert (
                stranger.post(
                    f"/api/sessions/{sid}/" + action, json={"count": 1}
                ).status_code
                == 401
            )
        assert stranger.get(f"/api/sessions/{sid}/workspace").status_code == 401
        assert stranger.get(image["url"]).status_code == 401
        assert (
            stranger.post("/api/annotations", json=label(client, sid)).status_code
            == 401
        )
        assert start(stranger, {**login, "labeler_name": " ava "}, 3) == sid
        stranger.post("/api/sessions/logout")
        assert stranger.get(image["url"]).status_code == 401
    exported = client.get("/api/admin/export/json", headers=ADMIN).json()
    assert exported["campaigns"][0]["image_count"] == 3
    assert cfg.db_path.is_file()


def test_revision_intent_and_research_views(setup):
    client, _, login = setup
    sid = start(client, login)
    payload = {
        **label(client, sid),
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {"QA00": {"certainty": "clear", "subtypes": []}},
        "client_request_id": "confirm1",
    }

    def send(**patch):
        return client.post("/api/annotations", json={**payload, **patch})

    assert send().status_code == 200
    assert send().json()["deduplicated"]
    assert send(status="draft").status_code == 409
    assert send(client_request_id="stale").status_code == 409
    assert (
        send(
            base_revision=1,
            status="draft",
            client_request_id="draft2",
            notes="in progress",
        ).status_code
        == 200
    )
    assert send().status_code == 409
    assert send(base_revision=1, client_request_id="other").status_code == 409
    ws = workspace(client, sid)
    assert ws["annotations"][payload["image_id"]]["notes"] == ""
    assert ws["drafts"][payload["image_id"]]["notes"] == "in progress"
    stats = client.get("/api/admin/stats", headers=ADMIN).json()
    assert stats["top_features"] == []
    assert stats["labelers"][0]["completion_pct"] == 100
    assert stats["labelers"][0]["campaign_coverage_pct"] == 33.3
    for include, expected in ((False, ["submitted"]), (True, ["submitted", "draft"])):
        suffix = f"?include_drafts={include}"
        data = client.get("/api/admin/export/json" + suffix, headers=ADMIN).json()
        rows = pq.read_table(
            io.BytesIO(
                client.get("/api/admin/export/parquet" + suffix, headers=ADMIN).content
            )
        ).to_pylist()
        assert (
            [r["status"] for r in rows]
            == [r["status"] for r in data["annotations"]]
            == expected
        )
        assert rows[0]["layer1_codes"] == "QA00" and rows[0]["layer1_code_count"] == 0
        assert rows[0]["taxonomy_version"].startswith("3.2.4")
        assert data["campaigns"][0]["label_count"] == 1
    assert (
        send(base_revision=2, client_request_id="reconfirm", elapsed_ms=20).json()[
            "saved"
        ]["elapsed_ms"]
        == 2000
    )
    assert not workspace(client, sid)["drafts"]


def test_released_and_unassigned_drafts_and_resume(setup):
    client, _, login = setup
    sid = start(client, login)
    payload = label(client, sid)
    assert client.post("/api/annotations", json=payload).status_code == 200
    second = start(client, {**login, "mode": "fresh"})
    draft = {**label(client, second), "status": "draft"}
    assert client.post("/api/annotations", json=draft).status_code == 200
    assert (
        client.post(
            "/api/annotations", json={**payload, "session_id": second}
        ).status_code
        == 404
    )
    lookup = client.post("/api/sessions/lookup", json=login).json()
    assert lookup["latest_session"]["session_id"] == second
    assert lookup["sessions"][0]["draft_count"] == 1
    client.post(f"/api/sessions/{second}/release-unfinished")
    assert start(client, {**login, "session_id": second}) == second
    assert workspace(client, second)["images"][0]["image_id"] == draft["image_id"]
    other = start(client, {**login, "labeler_name": "Bob"}, 3)
    queue = workspace(client, other)["images"]
    assert len(queue) == 1 and queue[0]["image_id"] not in {
        draft["image_id"],
        payload["image_id"],
    }


def test_snapshot_interleaving_and_event_stream(setup, monkeypatch):
    client, _, login = setup
    sid = start(client, login)
    payload = label(client, sid)
    db = client.app.state.db
    original = db_campaigns.list_campaigns_in_conn

    def interleave(*args, **kwargs):
        rows = original(*args, **kwargs)
        assert client.post("/api/annotations", json=payload).status_code == 200
        return rows

    monkeypatch.setattr(db_campaigns, "list_campaigns_in_conn", interleave)
    result = json.loads(build_json_export_bytes(db))
    assert (
        result["event_watermark"]
        == result["annotation_count"]
        == result["campaigns"][0]["label_count"]
        == 0
    )
    events = stream_events(db)
    assert (
        client.post(
            "/api/annotations", json={**payload, "base_revision": 1}
        ).status_code
        == 200
    )
    assert [json.loads(line)["event_id"] for line in b"".join(events).splitlines()] == [
        1
    ]


def test_mirror_reconciliation_snapshot_restart_and_restore(
    setup, tmp_path, monkeypatch
):
    client, cfg, login = setup
    sid = start(client, login, 3)
    payload = {**label(client, sid), "client_request_id": "first"}
    assert list(cfg.backups_dir.glob("*.sqlite"))

    def fail(*args):
        raise OSError("test medium full")

    with monkeypatch.context() as patch:
        patch.setattr(database, "append_journal_line", fail)
        assert client.post("/api/annotations", json=payload).status_code == 200
        assert client.get("/api/health").status_code == 503
    assert client.post("/api/annotations", json=payload).json()["deduplicated"]
    assert client.get("/api/health").status_code == 200
    cfg.journal_path.write_bytes(b"partial")
    with TestClient(create_app(cfg)) as restarted:
        assert start(restarted, login, 3) == sid
        assert (
            restarted.post(
                "/api/annotations",
                json={**payload, "base_revision": 1, "client_request_id": "second"},
            ).status_code
            == 200
        )
        assert last_snapshot(cfg.backups_dir)[0] == 2
        with restarted.app.state.db.read_conn() as conn:
            assert mirror_matches(conn, cfg.journal_path)
    backup = tmp_path / "bundle"
    create_backup(cfg, backup)
    fresh = tmp_path / "restore"
    shutil.copytree(backup, fresh)
    verify_backup(fresh)
    with TestClient(create_app(Settings.from_env(fresh))) as restored:
        assert restored.get("/api/health").status_code == 200
        assert start(restored, login, 3) == sid
        for item in workspace(restored, sid)["images"]:
            assert restored.get(item["url"]).status_code == 200
        result = restored.get("/api/admin/export/json", headers=ADMIN).json()
        assert result["annotation_count"] == 1 and result["event_watermark"] == 2
        next((fresh / "campaigns").rglob("*.png")).unlink()
        assert restored.get("/api/health").status_code == 503
    next((backup / "campaigns").rglob("*.png")).write_bytes(b"damaged")
    with pytest.raises(ValueError):
        verify_backup(backup)


def test_ingestion_and_build_ownership(setup, monkeypatch, tmp_path):
    client, cfg, login = setup
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("a.png", photo())
        archive.writestr("b.png", photo(exif=True))
        archive.writestr("c.tiff", b"unsupported")
    result = upload(client, ("images.zip", data.getvalue())).json()
    assert result["skipped_count"] == 1 and result["skipped"][0].startswith("c.tiff")
    assert result["campaign"]["image_count"] == 2
    assert (
        upload(
            client, ("good.png", photo()), ("broken.jpg", photo("JPEG")[:-30])
        ).status_code
        == 400
    )
    sentinel = next((cfg.campaigns_dir / login["campaign_id"]).rglob("*.png"))
    before = sentinel.read_bytes()
    monkeypatch.setattr(
        routes_admin, "make_campaign_id", lambda name: login["campaign_id"]
    )
    assert upload(client, ("collision.png", photo())).status_code == 400
    with pytest.raises(ValueError):
        build_demo_site(tmp_path)
    assert sentinel.read_bytes() == before


def test_manifest_atomicity_and_rerun(tmp_path, monkeypatch):
    package = tmp_path / "pkg"
    data = tmp_path / "data"
    images = package / "images_blind"
    images.mkdir(parents=True)
    records = [{"filename": f"{n}.png", "blind_id": f"id-{n}"} for n in range(2)]
    (package / "blind_annotation_manifest.json").write_text(json.dumps(records))
    (images / "0.png").write_bytes(photo())
    monkeypatch.setattr(
        sys, "argv", ["seed", "--pkg-dir", str(package), "--data-dir", str(data)]
    )
    with pytest.raises(ValueError, match="Missing"):
        seed_eu27_campaign.main()
    assert not list((data / "campaigns").iterdir())
    (images / "1.png").write_bytes(photo(exif=True))
    sys.argv.extend(["--expected-count", "3"])
    with pytest.raises(ValueError, match="Expected 3"):
        seed_eu27_campaign.main()
    sys.argv[-1] = "2"
    seed_eu27_campaign.main()
    seed_eu27_campaign.main()
    assert len(list((data / "campaigns").rglob("*.png"))) == 2
    (images / "1.png").write_bytes(photo())
    with pytest.raises(ValueError, match="differs"):
        seed_eu27_campaign.main()


def test_preserve_high_bit_depth_png():
    source = Image.new("I;16", (64, 64))
    values = [0, 256, 4096, 32768, 65535]
    for x, value in enumerate(values):
        source.putpixel((x, 0), value)
    encoded = io.BytesIO()
    source.save(encoded, format="PNG")
    normalized, _, _ = normalize_photo(encoded.getvalue())
    with Image.open(io.BytesIO(normalized)) as output:
        assert [output.getpixel((x, 0)) for x in range(len(values))] == values


def test_snapshot_retries_and_restart_after_failed_publication(setup, monkeypatch):
    client, cfg, login = setup
    db = client.app.state.db

    def transient(*args):
        raise sqlite3.OperationalError("simulated transient failure")

    with monkeypatch.context() as patch:
        patch.setattr(recovery, "event_watermark", transient)
        db.maintain()
        assert db.backup_pending
    db.maintain()
    assert not db.backup_pending
    with monkeypatch.context() as patch:
        patch.setattr(db, "create_hot_backup", transient)
        second = upload(client, ("second.png", photo())).json()["campaign"]["id"]
        assert db.backup_pending
    assert last_snapshot(cfg.backups_dir)[2] == {login["campaign_id"]}
    create_app(cfg)
    assert last_snapshot(cfg.backups_dir)[2] == {login["campaign_id"], second}


def test_migration_of_draft_over_confirmed_answer(setup):
    client, cfg, login = setup
    sid = start(client, login)
    payload = label(client, sid)
    assert client.post("/api/annotations", json=payload).status_code == 200
    assert (
        client.post(
            "/api/annotations",
            json={**payload, "base_revision": 1, "status": "draft", "notes": "revisit"},
        ).status_code
        == 200
    )
    with client.app.state.db.write_tx() as conn:
        conn.execute("DELETE FROM annotation_drafts")
        conn.execute("UPDATE annotations SET status='draft',revision=2,notes='revisit'")
    for _ in range(2):
        with TestClient(create_app(cfg)) as migrated:
            assert start(migrated, login) == sid
            data = workspace(migrated, sid)
            answer = data["annotations"][payload["image_id"]]
            draft = data["drafts"][payload["image_id"]]
            assert (answer["revision"], answer["notes"]) == (1, "")
            assert (draft["revision"], draft["notes"]) == (2, "revisit")
            assert migrated.app.state.db.count_events() == 2


def test_stale_reassignment_does_not_revive_previous_lease(setup):
    client, _, login = setup
    sid = start(client, login, 3)
    stale = label(client, sid)
    with client.app.state.db.write_tx() as conn:
        conn.execute(
            "UPDATE sessions SET last_activity_at='2020-01-01' WHERE id=?", (sid,)
        )
    bob = start(client, {**login, "labeler_name": "Bob"}, 3)
    assert len(workspace(client, bob)["images"]) == 3
    assert start(client, login, 3) == sid
    assert not workspace(client, sid)["images"]
    assert client.post("/api/annotations", json=stale).status_code == 200
    row = client.get("/api/admin/export/json", headers=ADMIN).json()["annotations"][0]
    assert row["released_at"] and row["allocation_kind"] == "untouched"


def test_nullable_exclusions_in_another_campaign(setup):
    client, _, login = setup
    sid = start(client, login)
    assert client.post("/api/annotations", json=label(client, sid)).status_code == 200
    other = upload(client, ("other.png", photo())).json()["campaign"]["id"]
    with client.app.state.db.write_tx() as conn:
        conn.execute(
            "UPDATE campaigns SET taxonomy_json=json_set(taxonomy_json,'$.research_metadata.excluded_from_feature_counts',null) WHERE id=?",
            (other,),
        )
    for suffix in ("", "?campaign_id=" + login["campaign_id"]):
        for endpoint in ("stats", "export/json", "export/parquet"):
            res = client.get("/api/admin/" + endpoint + suffix, headers=ADMIN)
            assert res.status_code == 200
        assert pq.read_table(io.BytesIO(res.content))["labeler_key"].to_pylist() == [
            "ava"
        ]
