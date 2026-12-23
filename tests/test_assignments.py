"""Tests for dynamic quota allocation, IRR interleaving, lease reclamation, and coverage."""

from __future__ import annotations

import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.db_assignments import get_campaign_coverage
from app.main import create_app
from app.participants import password_record

ADMIN_TOKEN = "assignments-admin-token-999999"


def _jpeg_bytes(idx: int = 1) -> bytes:
    im = Image.new("RGB", (48, 36), ((idx * 37) % 255, (idx * 71) % 255, 110))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=80)
    return buf.getvalue()


def _upload_campaign(
    client: TestClient,
    name: str,
    n_images: int,
    batch_size: int = 200,
    irr_count: int = 0,
    lease_ttl_hours: int = 72,
    allow_overlap: bool = False,
) -> dict:
    files = [
        ("files", (f"img_{i:04d}.jpg", _jpeg_bytes(i), "image/jpeg"))
        for i in range(1, n_images + 1)
    ]
    resp = client.post(
        "/api/admin/campaigns",
        headers={"X-Admin-Token": ADMIN_TOKEN},
        data={
            "name": name,
            "allow_overlap": str(allow_overlap).lower(),
            "batch_size": str(batch_size),
            "irr_count": str(irr_count),
            "lease_ttl_hours": str(lease_ttl_hours),
        },
        files=files,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["campaign"]


def _save_label(client: TestClient, session_id: str, image_id: str) -> None:
    r = client.post(
        "/api/annotations",
        json={
            "session_id": session_id,
            "image_id": image_id,
            "stage0_usability": "PG_OUTDOOR_SCENE",
            "stage0_viewpoint": "VP_GROUND",
            "labels": {"LC01": {"certainty": "clear", "subtypes": []}},
            "elapsed_ms": 1500,
        },
    )
    assert r.status_code == 200, r.text


@pytest.fixture()
def app_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", ADMIN_TOKEN)
    cfg = Settings.from_env(data_dir_override=tmp_path / "data")
    with TestClient(create_app(cfg)) as client:
        yield client, cfg


def test_concurrent_disjoint_batch_allocation_and_full_coverage(app_client):
    client, _ = app_client
    camp = _upload_campaign(client, "Disjoint 100", n_images=100, batch_size=20)
    cid = camp["id"]

    def start_worker(i: int) -> tuple[str, list[str]]:
        rater = TestClient(client.app)
        s = rater.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": f"labeler_{i:02d}",
                "mode": "continue",
                "requested_count": 10,
            },
        )
        assert s.status_code == 200, s.text
        sid = s.json()["session"]["session_id"]
        ws = rater.get(f"/api/sessions/{sid}/workspace").json()
        return sid, [im["image_id"] for im in ws["images"]]

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(start_worker, range(10)))

    all_ids: list[str] = []
    for _, ids in results:
        assert len(ids) == 10
        all_ids.extend(ids)
    # 10 concurrent labelers get 100 completely disjoint images covering 100% of the campaign
    assert len(set(all_ids)) == 100

    stats = client.get(
        f"/api/admin/stats?campaign_id={cid}", headers={"X-Admin-Token": ADMIN_TOKEN}
    ).json()
    assert stats["summary"]["untouched_images"] == 0
    assert stats["summary"]["leased_in_progress"] == 100
    assert stats["summary"]["unique_labelers"] == 10


def test_dynamic_topup_full_campaign_and_release_unfinished(app_client):
    client, _ = app_client
    camp = _upload_campaign(client, "Dynamic Topup", n_images=30, batch_size=10)
    cid = camp["id"]

    s1 = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Alice",
            "mode": "continue",
            "requested_count": 10,
        },
    ).json()["session"]
    sid = s1["session_id"]
    ws = client.get(f"/api/sessions/{sid}/workspace").json()
    assert len(ws["images"]) == 10
    assert ws["campaign"]["image_count"] == 30
    assert ws["campaign"]["remaining_unassigned_for_session"] == 20

    # Add +8 more dynamically
    add1 = client.post(
        f"/api/sessions/{sid}/allocate", json={"count": 8, "all_remaining": False}
    )
    assert add1.status_code == 200, add1.text
    assert add1.json()["allocation"]["allocated_count"] == 8
    assert "breakdown" not in add1.json()["allocation"]
    assert len(add1.json()["images"]) == 18

    # Label 3 images then release the remaining 15 unfinished images
    for im in add1.json()["images"][:3]:
        _save_label(client, sid, im["image_id"])

    rel = client.post(f"/api/sessions/{sid}/release-unfinished")
    assert rel.status_code == 200, rel.text
    assert rel.json()["released_count"] == 15
    assert rel.json()["completed_count"] == 3
    assert len(rel.json()["images"]) == 3
    assert "coverage" not in rel.json()
    assert get_campaign_coverage(client.app.state.db, cid)["untouched_images"] == 27

    # Single labeler can still request ALL remaining images (all 30)
    add_all = client.post(f"/api/sessions/{sid}/allocate", json={"all_remaining": True})
    assert add_all.status_code == 200, add_all.text
    assert add_all.json()["allocation"]["allocated_count"] == 27
    assert len(add_all.json()["images"]) == 30
    assert add_all.json()["allocation"]["remaining_available"] == 0

    # Requesting again when already assigned all 30 cleanly returns 0
    add_zero = client.post(
        f"/api/sessions/{sid}/allocate", json={"count": 5, "all_remaining": False}
    )
    assert add_zero.status_code == 200
    assert add_zero.json()["allocation"]["allocated_count"] == 0


def test_stale_lease_auto_recycle_admin_release_and_zero_loss(app_client):
    client, cfg = app_client
    headers = {"X-Admin-Token": ADMIN_TOKEN}
    camp = _upload_campaign(
        client,
        "Stale Lease Recovery",
        n_images=10,
        batch_size=6,
        lease_ttl_hours=24,
        allow_overlap=True,
    )
    cid = camp["id"]

    # Alice takes 6 images, labels 2, and goes inactive for 36 hours (> 24h TTL)
    s_alice = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Alice",
            "mode": "continue",
            "requested_count": 6,
        },
    ).json()["session"]
    alice_imgs = client.get(f"/api/sessions/{s_alice['session_id']}/workspace").json()[
        "images"
    ]
    _save_label(client, s_alice["session_id"], alice_imgs[0]["image_id"])
    _save_label(client, s_alice["session_id"], alice_imgs[1]["image_id"])

    old_ts = (datetime.now(timezone.utc) - timedelta(hours=36)).isoformat(
        timespec="seconds"
    )
    with sqlite3.connect(cfg.db_path) as conn:
        conn.execute(
            "UPDATE sessions SET last_activity_at = ? WHERE id = ?",
            (old_ts, s_alice["session_id"]),
        )
        conn.commit()

    # Bob asks for 8 images: gets the 4 untouched + Alice's 4 stale-abandoned images automatically
    bob = TestClient(client.app)
    s_bob = bob.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Bob",
            "mode": "continue",
            "requested_count": 8,
        },
    ).json()["session"]
    assert s_bob["allocation"]["allocated_count"] == 8
    bob_imgs = bob.get(f"/api/sessions/{s_bob['session_id']}/workspace").json()[
        "images"
    ]
    assert len(bob_imgs) == 8
    for im in bob_imgs:
        _save_label(bob, s_bob["session_id"], im["image_id"])

    # Campaign reaches 10/10 = 100% coverage!
    qstat = bob.get(f"/api/sessions/{s_bob['session_id']}/queue-status").json()
    assert "coverage" not in qstat
    coverage = get_campaign_coverage(client.app.state.db, cid)
    assert coverage["covered_images"] == 10
    assert coverage["coverage_pct"] == 100.0
    assert coverage["reclaimable_stale_leases"] == 0

    # Allocation already reclaimed the stale rows, so administrative cleanup is idempotent.
    rel_stale = client.post(
        f"/api/admin/campaigns/{cid}/release-stale", headers=headers
    )
    assert rel_stale.status_code == 200, rel_stale.text
    assert rel_stale.json()["released_count"] == 0
    assert rel_stale.json()["coverage"]["reclaimable_stale_leases"] == 0

    # Even after release, if Alice's stale tab still saves an annotation, zero data loss occurs
    _save_label(client, s_alice["session_id"], alice_imgs[2]["image_id"])
    alice_ws_after = client.get(
        f"/api/sessions/{s_alice['session_id']}/workspace"
    ).json()
    assert len(alice_ws_after["annotations"]) == 3
    assert len(alice_ws_after["images"]) == 3

    # Charlie takes 5 fresh images (extra overlap), then Admin releases Charlie's unfinished session
    s_charlie = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Charlie",
            "mode": "continue",
            "requested_count": 5,
        },
    ).json()["session"]
    assert s_charlie["allocation"]["allocated_count"] == 5
    rel_charlie = client.post(
        f"/api/admin/sessions/{s_charlie['session_id']}/release-unfinished",
        headers=headers,
    )
    assert rel_charlie.status_code == 200
    assert rel_charlie.json()["released_count"] == 5


def test_irr_interleaving_soft_rescue_and_archive_guards(app_client):
    client, _ = app_client
    headers = {"X-Admin-Token": ADMIN_TOKEN}
    camp = _upload_campaign(
        client,
        "IRR Interleave",
        n_images=20,
        batch_size=10,
        irr_count=4,
        allow_overlap=True,
    )
    cid = camp["id"]
    assert camp["irr_image_count"] == 4

    # Alice labels 10 images (includes 2 IRR anchors spaced across 0..9)
    s_alice = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Alice",
            "mode": "continue",
            "requested_count": 10,
        },
    ).json()["session"]
    alice_imgs = client.get(f"/api/sessions/{s_alice['session_id']}/workspace").json()[
        "images"
    ]
    assert all("requires_double_annotation" not in im for im in alice_imgs)
    irr_ids_db = {
        im["public_id"]
        for im in client.app.state.db.get_campaign_images(cid)
        if im["requires_double_annotation"]
    }
    irr_in_alice = [im["image_id"] for im in alice_imgs if im["image_id"] in irr_ids_db]
    assert len(irr_in_alice) == 2
    for im in alice_imgs:
        _save_label(client, s_alice["session_id"], im["image_id"])

    # Bob asks for 10 images -> gets Alice's 2 IRR anchors (connected rater graph!) + 8 untouched
    s_bob = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Bob",
            "mode": "continue",
            "requested_count": 10,
        },
    ).json()["session"]
    assert "breakdown" not in s_bob["allocation"]
    assert s_bob["allocation"]["allocated_count"] == 10
    bob_imgs = client.get(f"/api/sessions/{s_bob['session_id']}/workspace").json()[
        "images"
    ]
    assert set(irr_in_alice).issubset({im["image_id"] for im in bob_imgs})

    _save_label(client, s_bob["session_id"], irr_in_alice[0])
    rows = client.get("/api/admin/export/json", headers=headers).json()["annotations"]
    assert {
        r["labeler_key"]: r["allocation_kind"]
        for r in rows
        if r["public_id"] == irr_in_alice[0]
    } == {"alice": "untouched", "bob": "irr_overlap"}

    # Dan asks for 6 images while Bob's 8 are fresh-leased -> gets 2 untouched + 4 shared_in_progress
    s_dan = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid,
            "password": "test",
            "labeler_name": "Dan",
            "mode": "continue",
            "requested_count": 6,
        },
    ).json()["session"]
    dan_ids = set(s_dan["allocation"]["allocated_image_ids"])
    assert (
        len(dan_ids) == 6
        and len(dan_ids.intersection(im["image_id"] for im in bob_imgs)) == 4
    )

    # Admin updates lease_ttl_hours and archives campaign -> allocate/release blocked with 403
    upd = client.patch(
        f"/api/admin/campaigns/{cid}",
        headers=headers,
        json={"lease_ttl_hours": 48, "is_active": False},
    )
    assert upd.status_code == 200
    assert upd.json()["lease_ttl_hours"] == 48
    assert (
        client.post(
            f"/api/sessions/{s_dan['session_id']}/allocate",
            json={"count": 2},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/sessions/{s_dan['session_id']}/release-unfinished"
        ).status_code
        == 403
    )
    assert (
        client.post("/api/sessions/bad-id/allocate", json={"count": 2}).status_code
        == 400
    )


def test_legacy_db_schema_migration_preserves_annotations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", ADMIN_TOKEN)
    data_dir = tmp_path / "legacy_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "annotations.sqlite"

    # Build a pre-upgrade DB without default_batch_size, lease_ttl_hours, or session_assignments
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE campaigns (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
                taxonomy_json TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL
            );
            CREATE TABLE campaign_images (
                id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL, seq INTEGER NOT NULL,
                blind_id TEXT NOT NULL, original_filename TEXT NOT NULL, stored_relpath TEXT NOT NULL,
                batch INTEGER NOT NULL DEFAULT 1, requires_double_annotation INTEGER NOT NULL DEFAULT 0,
                sha256 TEXT NOT NULL, width INTEGER NOT NULL DEFAULT 0, height INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE sessions (
                id TEXT PRIMARY KEY, campaign_id TEXT NOT NULL, labeler_key TEXT NOT NULL,
                labeler_name TEXT NOT NULL, attempt_no INTEGER NOT NULL,
                started_at TEXT NOT NULL, last_activity_at TEXT NOT NULL
            );
            CREATE TABLE annotations (
                session_id TEXT NOT NULL, campaign_id TEXT NOT NULL, image_id TEXT NOT NULL,
                blind_id TEXT NOT NULL, batch INTEGER NOT NULL, labeler_key TEXT NOT NULL,
                labeler_name TEXT NOT NULL, attempt_no INTEGER NOT NULL,
                stage0_usability TEXT NOT NULL, stage0_viewpoint TEXT, labels_json TEXT NOT NULL,
                dominant_code TEXT, flagged_uncertain INTEGER NOT NULL DEFAULT 0,
                notes TEXT NOT NULL DEFAULT '', elapsed_ms INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, image_id)
            );
            INSERT INTO campaigns VALUES ('camp-1', 'Legacy', '', '{"stage_0_photo_gate":{"scene_usability":{"options":[{"code":"PG_INDOOR","label":"Indoor","proceed_to_layer_1":false}]},"viewpoint":{"options":[]}},"axes":[]}', 1, '2026-01-01T00:00:00+00:00');
            INSERT INTO campaign_images VALUES ('camp-1__00001', 'camp-1', 1, 'RS_0001', 'a.jpg', 'a.jpg', 1, 0, 'abc', 64, 48, '2026-01-01T00:00:00+00:00');
            INSERT INTO sessions VALUES ('0123456789abcdef0123456789abcdef', 'camp-1', 'anna', 'Anna', 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            INSERT INTO annotations VALUES ('0123456789abcdef0123456789abcdef', 'camp-1', 'camp-1__00001', 'RS_0001', 1, 'anna', 'Anna', 1, 'PG_INDOOR', NULL, '{}', NULL, 0, '', 1000, 1, '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            """
        )

    cfg = Settings.from_env(data_dir_override=data_dir)
    with TestClient(create_app(cfg)) as client:
        login = {"labeler_name": "Anna", "password": "test", "campaign_id": "camp-1"}
        assert client.post("/api/sessions/start", json=login).status_code == 403
        with client.app.state.db.write_tx() as conn:
            conn.execute(
                "UPDATE participants SET credential=?", (password_record("test"),)
            )
        assert client.post("/api/sessions/start", json=login).status_code == 200
        ws = client.get("/api/sessions/0123456789abcdef0123456789abcdef/workspace")
        assert ws.status_code == 200, ws.text
        body = ws.json()
        assert len(body["images"]) == 1
        assert len(body["annotations"]) == 1
        assert body["campaign"]["lease_ttl_hours"] == 72
        assert body["campaign"]["default_batch_size"] == 200


def test_peer_review_regressions_fresh_release_irr_self_and_scoped_admin(app_client):
    client, _ = app_client
    headers = {"X-Admin-Token": ADMIN_TOKEN}
    c1 = _upload_campaign(
        client, "PR Regressions 1", n_images=12, batch_size=6, irr_count=4
    )
    c2 = _upload_campaign(client, "PR Regressions 2", n_images=8, batch_size=4)
    cid1, cid2 = c1["id"], c2["id"]

    # M1: 0-label session dynamically trims or grows when returning with an explicit requested_count
    s0 = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid1,
            "password": "test",
            "labeler_name": "ZeroUser",
            "mode": "continue",
            "requested_count": 10,
        },
    ).json()["session"]
    assert s0["assigned_count"] == 10
    s0_trim = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid1,
            "password": "test",
            "labeler_name": "ZeroUser",
            "mode": "continue",
            "requested_count": 4,
        },
    ).json()["session"]
    assert s0_trim["session_id"] == s0["session_id"]
    assert s0_trim["assigned_count"] == 4
    s0_grow = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid1,
            "password": "test",
            "labeler_name": "ZeroUser",
            "mode": "continue",
            "requested_count": 6,
        },
    ).json()["session"]
    assert s0_grow["assigned_count"] == 6
    client.post(f"/api/sessions/{s0['session_id']}/release-unfinished")

    # H1 + H2: Fresh attempt releases prior unfinished leases AND never prioritizes own labeled IRR anchors
    s_a1 = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid1,
            "password": "test",
            "labeler_name": "Anna",
            "mode": "continue",
            "requested_count": 6,
        },
    ).json()["session"]
    a1_imgs = client.get(f"/api/sessions/{s_a1['session_id']}/workspace").json()[
        "images"
    ]
    # Label first 2 images (image 0 is IRR anchor in DB because irr_count=4 -> indices 0, 3, 6, 9; blinded in UI)
    assert "requires_double_annotation" not in a1_imgs[0]
    irr_ids_c1 = {
        im["public_id"]
        for im in client.app.state.db.get_campaign_images(cid1)
        if im["requires_double_annotation"]
    }
    a1_imgs.sort(key=lambda i: i["image_id"] not in irr_ids_c1)
    assert a1_imgs[0]["image_id"] in irr_ids_c1
    _save_label(client, s_a1["session_id"], a1_imgs[0]["image_id"])
    _save_label(client, s_a1["session_id"], a1_imgs[1]["image_id"])

    # Starting Attempt #2 must release Anna's 4 unfinished leases from Attempt #1 and skip her own IRR image
    s_a2 = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid1,
            "password": "test",
            "labeler_name": "Anna",
            "mode": "fresh",
            "requested_count": 5,
        },
    ).json()["session"]
    assert s_a2["attempt_no"] == 2
    assert s_a2["allocation"]["allocated_count"] == 5
    a2_ids = {
        im["image_id"]
        for im in client.get(f"/api/sessions/{s_a2['session_id']}/workspace").json()[
            "images"
        ]
    }
    assert a1_imgs[0]["image_id"] not in a2_ids

    # Releasing Attempt #2 unfinished must leave ZERO leaked leases from Attempt #1
    rel_a2 = client.post(
        f"/api/sessions/{s_a2['session_id']}/release-unfinished"
    ).json()
    assert rel_a2["released_count"] == 5
    assert get_campaign_coverage(client.app.state.db, cid1)["leased_in_progress"] == 0
    assert get_campaign_coverage(client.app.state.db, cid1)["untouched_images"] == 10

    # H3: Admin scoped labeler release across multiple campaigns
    client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid1,
            "password": "test",
            "labeler_name": "MultiCamp",
            "mode": "continue",
            "requested_count": 4,
        },
    )
    client.post(
        "/api/sessions/start",
        json={
            "campaign_id": cid2,
            "password": "test",
            "labeler_name": "MultiCamp",
            "mode": "continue",
            "requested_count": 3,
        },
    )
    rel_c1 = client.post(
        "/api/admin/labelers/release-unfinished",
        headers=headers,
        json={"labeler_key": "multicamp", "campaign_id": cid1},
    )
    assert rel_c1.status_code == 200
    assert rel_c1.json()["released_count"] == 4
    rel_all = client.post(
        "/api/admin/labelers/release-unfinished",
        headers=headers,
        json={"labeler_key": "multicamp", "campaign_id": None},
    )
    assert rel_all.status_code == 200
    assert rel_all.json()["released_count"] == 3


def test_anchor_slot_decorrelation_and_irr_only_pair_overlap() -> None:
    from app.assignment_ranker import (
        compute_pair_overlap,
        rank_candidates,
        select_prioritized_ids,
        slot_digest,
    )

    # 1. Universal anchors must NOT distort pairwise IRR overlap counts
    images = [
        {
            "id": f"anc_{i}",
            "seq": i,
            "is_anchor": 1,
            "requires_double_annotation": 0,
            "target_raters": 10,
            "priority": 350.0,
        }
        for i in range(1, 21)
    ] + [
        {
            "id": f"img_{i}",
            "seq": 20 + i,
            "is_anchor": 0,
            "requires_double_annotation": 1 if i <= 20 else 0,
            "target_raters": 2 if i <= 20 else 1,
            "priority": 400.0,
        }
        for i in range(1, 81)
    ]
    state = {
        "images": images,
        "done_raters": {f"anc_{i}": {"alice", "bob"} for i in range(1, 21)},
        "fresh_claims": {},
        "stale_claims": {},
    }
    assert compute_pair_overlap(state, "alice")["bob"] == 0

    # 2. Anchor selection hash must be decorrelated from slot_order hash (no Q1 clumping!)
    buckets = rank_candidates(state, "carol", set())
    chosen, _ = select_prioritized_ids(50, buckets)
    chosen.sort(key=lambda iid: slot_digest("carol", iid))
    anchor_positions = [
        idx for idx, iid in enumerate(chosen, 1) if iid.startswith("anc_")
    ]
    assert len(anchor_positions) == 5
    # With correlated hashes all 5 anchors sat in slots 1..15; decorrelated spans past slot 25
    assert max(anchor_positions) > 25


def test_irr_select_decorrelation_and_peer_cap_one() -> None:
    from app.assignment_ranker import (
        rank_candidates,
        select_prioritized_ids,
        slot_digest,
    )

    # 1. irr_ready selection hash must be decorrelated from slot_order hash
    images = [
        {
            "id": f"irr_{i}",
            "seq": i,
            "is_anchor": 0,
            "requires_double_annotation": 1,
            "target_raters": 2,
            "priority": 400.0,
        }
        for i in range(1, 31)
    ] + [
        {
            "id": f"sgl_{i}",
            "seq": 30 + i,
            "is_anchor": 0,
            "requires_double_annotation": 0,
            "target_raters": 1,
            "priority": 400.0,
        }
        for i in range(1, 201)
    ]
    # 6 distinct peers each own 5 open IRR items -> peer_cap=1 grabs at most 1 per peer (6 total)
    peers = [f"peer_{p}" for p in range(6)]
    done_raters = {f"irr_{i}": {peers[(i - 1) // 5]} for i in range(1, 31)}
    state = {
        "images": images,
        "done_raters": done_raters,
        "fresh_claims": {},
        "stale_claims": {},
    }
    buckets = rank_candidates(state, "dave", set())
    # Verify irr_ready sort key uses irr_select hash, not raw slot_digest(labeler, iid)
    irr_rows = buckets["irr_ready"]
    assert all(r[4] == slot_digest("dave", f"irr_select:{r[-1]}") for r in irr_rows)

    chosen, kinds = select_prioritized_ids(50, buckets)
    picked_irr = [iid for iid in chosen if kinds[iid] == "irr_overlap"]
    # peer_cap=1 limits early-wave IRR grabs to at most 1 per peer -> 6 peers = 6 items
    assert len(picked_irr) == 6
    picked_peers = [next(iter(done_raters[iid])) for iid in picked_irr]
    assert len(set(picked_peers)) == 6

