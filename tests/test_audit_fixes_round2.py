"""Regression tests for Track B Round-2 adversarial peer-review fixes."""

from __future__ import annotations

import io
import random
import zipfile
from collections import defaultdict
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.assignment_ranker import rank_candidates, select_prioritized_ids
from app.config import STATIC_DIR, Settings
from app.main import create_app
from app.storage_lock import CrossProcessRLock
from app.upload_manifest import apply_zip_manifest
from tests.test_app import TEST_ADMIN_TOKEN, make_jpeg_bytes


def _make_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **env: str):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", TEST_ADMIN_TOKEN)
    for key, val in env.items():
        monkeypatch.setenv(key, val)
    settings = Settings.from_env(data_dir_override=tmp_path / "data")
    return create_app(settings), settings


def test_r2_p0a_invite_code_exposed_in_api_and_frontend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _make_client(tmp_path, monkeypatch, LABELER_INVITE_CODE="TEAM-EU27")
    with TestClient(app) as client:
        data = client.get("/api/campaigns").json()
        assert data["invite_code_required"] is True
        assert data["allow_self_registration"] is True

    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    js = (STATIC_DIR / "entry_controls.js").read_text(encoding="utf-8")
    url_js = (STATIC_DIR / "url_state.js").read_text(encoding="utf-8")
    app_js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
    assert 'id="inviteCodeInput"' in html
    assert "invite_code_required" in js
    assert "invite_code:" in js
    assert 'params.get("invite")' in url_js
    assert "rl_pending_invite" in app_js
    assert "rl_pending_invite" in js


def test_r2_p1a_target_raters_irr_sync_downgrade_and_blind_id_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _make_client(tmp_path, monkeypatch)
    buf = io.BytesIO()
    rows = ["filename,priority,is_anchor,target_raters,license_info"]
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        for i in range(1, 21):
            fname = f"photo_{i:03d}.jpg"
            zf.writestr(fname, make_jpeg_bytes((20 + i * 7, 90, 60)))
            is_anchor = 1 if i <= 2 else 0
            target = 5 if is_anchor else (2 if i <= 10 else 1)
            rows.append(f"{fname},{100 - i},{is_anchor},{target},CC BY 4.0")
        zf.writestr("manifest.csv", "\n".join(rows))

    with TestClient(app) as client:
        resp = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
            data={"name": "Sync Test", "allow_overlap": "false", "batch_size": "10"},
            files=[("files", ("sync.zip", buf.getvalue(), "application/zip"))],
        )
        assert resp.status_code == 201, resp.text
        camp = resp.json()["campaign"]
        assert camp["irr_image_count"] == 8

        stats = client.get(
            f"/api/admin/stats?campaign_id={camp['id']}",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
        ).json()
        c_row = stats["campaigns"][0]
        assert c_row["anchor_target_images"] == 2
        assert c_row["irr_target_images"] == 8

        # Downgrading an IRR image via requires_double_annotation=False must lower target_raters to 1
        imgs = client.app.state.db.get_campaign_images(camp["id"])
        irr_img = next(im for im in imgs if im["requires_double_annotation"])
        down = client.post(
            f"/api/admin/campaigns/{camp['id']}/flags",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
            json={
                "flags": {irr_img["public_id"]: {"requires_double_annotation": False}}
            },
        )
        assert down.status_code == 200 and down.json()["updated_count"] == 1
        updated = next(
            im
            for im in client.app.state.db.get_campaign_images(camp["id"])
            if im["public_id"] == irr_img["public_id"]
        )
        assert updated["requires_double_annotation"] is False
        assert updated["target_raters"] == 1

        # Duplicate blind_id in manifest must fail cleanly with HTTP 400 (no SQLite UNIQUE crash)
        bad_zip = io.BytesIO()
        with zipfile.ZipFile(bad_zip, "w", compression=zipfile.ZIP_STORED) as zf:
            zf.writestr("a.jpg", make_jpeg_bytes((10, 20, 30)))
            zf.writestr("b.jpg", make_jpeg_bytes((40, 50, 60)))
            zf.writestr(
                "manifest.csv", "filename,blind_id\na.jpg,DUP_01\nb.jpg,DUP_01\n"
            )
        bad_resp = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": TEST_ADMIN_TOKEN},
            data={"name": "Collide Test", "allow_overlap": "false", "batch_size": "2"},
            files=[("files", ("bad.zip", bad_zip.getvalue(), "application/zip"))],
        )
        assert bad_resp.status_code == 400
        assert "blind_id" in bad_resp.text

    # Partial manifest colliding with an unmatched record's existing blind_id also raises ValueError
    with pytest.raises(ValueError, match="Duplicate blind_id"):
        apply_zip_manifest(
            [
                {"original_filename": "a.jpg", "blind_id": "00001"},
                {"original_filename": "b.jpg", "blind_id": "00002"},
            ],
            {"a.jpg": {"blind_id": "00002"}},
        )


def test_r2_p1b_2020_random_priority_staggered_zero_stranded_and_anchor_cap() -> None:
    rng = random.Random(2026)
    images = []
    for i in range(1, 2021):
        is_anchor = 1 if i <= 20 else 0
        is_irr = 1 if (20 < i <= 300) else 0
        target = 10 if is_anchor else (2 if is_irr else 1)
        images.append(
            {
                "id": f"im_{i:04d}",
                "seq": i,
                "priority": round(rng.uniform(0.0, 100.0), 4),
                "requires_double_annotation": is_irr,
                "is_anchor": is_anchor,
                "target_raters": target,
            }
        )

    done_raters: dict[str, set[str]] = defaultdict(set)
    fresh_claims: dict[str, dict[str, str]] = defaultdict(dict)
    assigned_by_rater: dict[str, set[str]] = defaultdict(set)
    raters = [f"r{k:02d}" for k in range(1, 11)]

    # 10 raters work in staggered 50-image batches (5 batches each = 2,500 slots for 2,480 targets)
    for wave in range(5):
        order = list(raters)
        rng.shuffle(order)
        wave_batches: list[tuple[str, list[str]]] = []
        for rater in order:
            state = {
                "images": images,
                "done_raters": done_raters,
                "fresh_claims": fresh_claims,
                "stale_claims": {},
            }
            buckets = rank_candidates(state, rater, assigned_by_rater[rater])
            buckets["in_progress"] = []
            buckets["extra"] = []
            picked, _ = select_prioritized_ids(50, buckets)
            for iid in picked:
                assigned_by_rater[rater].add(iid)
                fresh_claims[iid][rater] = f"2026-12-22T0{wave}:00:00Z"
            wave_batches.append((rater, picked))
        for rater, picked in wave_batches:
            for iid in picked:
                done_raters[iid].add(rater)
                fresh_claims[iid].pop(rater, None)

    anchor_counts = [len(done_raters[f"im_{i:04d}"]) for i in range(1, 21)]
    irr_counts = [len(done_raters[f"im_{i:04d}"]) for i in range(21, 301)]
    single_counts = [len(done_raters[f"im_{i:04d}"]) for i in range(301, 2021)]

    assert all(c == 10 for c in anchor_counts), (
        f"Anchors incomplete: {set(anchor_counts)}"
    )
    assert all(c == 2 for c in irr_counts), (
        f"Stranded IRR detected: {sum(1 for c in irr_counts if c == 1)} at 1, "
        f"{sum(1 for c in irr_counts if c == 0)} at 0"
    )
    assert all(c >= 1 for c in single_counts), "Uncovered single images remain"

    # 11th rater must receive 0 anchors once all 20 anchors have reached target_raters=10
    state_final = {
        "images": images,
        "done_raters": done_raters,
        "fresh_claims": {},
        "stale_claims": {},
    }
    b11 = rank_candidates(state_final, "r11", set())
    b11["in_progress"] = []
    b11["extra"] = []
    picked11, _ = select_prioritized_ids(50, b11)
    assert picked11 == []


def test_r2_p1c_github_cross_process_lock_present(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app, _ = _make_client(tmp_path, monkeypatch)
    assert isinstance(app.state.db._github_lock, CrossProcessRLock)
    assert app.state.db._github_lock._lock_path.name == ".github.lock"
