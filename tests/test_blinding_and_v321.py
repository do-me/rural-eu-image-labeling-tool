"""Tests for rater blinding, draft-vs-submitted lifecycle, unmapped_feature, and v3.2.1 rules."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pyarrow.parquet as pq
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings
from app.main import create_app

SAME_ORIGIN = {"Origin": "http://testserver"}


def _make_jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 36), color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _login_admin(client: TestClient, token: str) -> None:
    r = client.post("/api/admin/login", json={"token": token}, headers=SAME_ORIGIN)
    assert r.status_code == 200, r.text


def _upload_campaign(client: TestClient, name: str, count: int = 4) -> dict:
    files = [
        (
            "files",
            (
                f"img_{i:03d}.jpg",
                _make_jpeg_bytes((40 + i * 20, 120, 80)),
                "image/jpeg",
            ),
        )
        for i in range(count)
    ]
    resp = client.post(
        "/api/admin/campaigns",
        data={"name": name, "description": "Blind pilot test", "irr_count": "2"},
        files=files,
        headers=SAME_ORIGIN,
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["campaign"]


def test_blinding_strips_compass_metadata_and_irr_flags(tmp_path: Path) -> None:
    app = create_app(Settings.from_env(data_dir_override=tmp_path))
    with TestClient(app) as client:
        _login_admin(client, app.state.settings.admin_token)
        camp = _upload_campaign(client, "v321-blind-pilot", count=4)
        cid = camp["id"]

        sess = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "Rater1",
                "mode": "continue",
                "requested_count": 4,
            },
        ).json()["session"]
        ws = client.get(f"/api/sessions/{sess['session_id']}/workspace").json()

        # Research metadata and Compass links must never reach the rater client.
        assert "research_metadata" not in ws["taxonomy"]
        for ax in ws["taxonomy"]["axes"]:
            for lbl in ax["labels"]:
                assert "compass_components" not in lbl
                assert "compass_functions" not in lbl
        for img in ws["images"]:
            assert "requires_double_annotation" not in img

        # Default v3.2.4 taxonomy honors explicit require_subtype strictly (8 required parents).
        req_parents = set(ws["taxonomy_rules"]["required_subtype_parents"])
        assert req_parents == {
            "LC04",
            "LC05",
            "BF09",
            "BF14",
            "BF15",
            "BF18",
            "CM05",
            "CM08",
        }
        assert "QA00" in ws["taxonomy_rules"]["exclusive_fallback_codes"]
        assert "PG_OUTDOOR_CLOSEUP" in ws["taxonomy_rules"]["viewpoint_optional_gates"]


def test_draft_autosave_vs_submitted_completion_and_exports(tmp_path: Path) -> None:
    app = create_app(Settings.from_env(data_dir_override=tmp_path))
    with TestClient(app) as client:
        _login_admin(client, app.state.settings.admin_token)
        camp = _upload_campaign(client, "draft-submit-test", count=3)
        cid = camp["id"]

        sess = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "RaterDraft",
                "mode": "continue",
                "requested_count": 3,
            },
        ).json()["session"]
        sid = sess["session_id"]
        imgs = client.get(f"/api/sessions/{sid}/workspace").json()["images"]
        img0 = imgs[0]["image_id"]

        # 1. Incomplete auto-save draft persists safely in SQLite without counting as covered/completed.
        draft_resp = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": img0,
                "status": "draft",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": None,
                "labels": {"LC04": {"certainty": "clear", "subtypes": []}},
                "unmapped_feature": True,
                "notes": "Lighthouse visible",
                "elapsed_ms": 1200,
            },
        )
        assert draft_resp.status_code == 200, draft_resp.text
        d_body = draft_resp.json()
        assert d_body["saved"]["status"] == "draft"
        assert d_body["saved"]["unmapped_feature"] is True
        assert d_body["total_saved"] == 0

        qstat = client.get(f"/api/sessions/{sid}/queue-status").json()
        assert qstat["labeled_count"] == 0
        assert qstat["unfinished_count"] == 3
        assert "coverage" not in qstat

        # 2. Submitting QA00 alongside another feature must be rejected.
        bad_qa = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": img0,
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {
                    "QA00": {"certainty": "clear", "subtypes": []},
                    "LC01": {"certainty": "clear", "subtypes": []},
                },
            },
        )
        assert bad_qa.status_code == 400
        assert "QA00" in bad_qa.json()["detail"]

        # 3. Submitting type_unclear combined with a specific subtype must be rejected.
        bad_sub = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": img0,
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {
                    "LC04": {
                        "certainty": "clear",
                        "subtypes": ["grazing_visible", "type_unclear"],
                    },
                },
            },
        )
        assert bad_sub.status_code == 400

        # 4. Valid explicit confirmation transitions draft -> submitted and updates coverage.
        sub_resp = client.post(
            "/api/annotations",
            json={
                "base_revision": 1,
                "session_id": sid,
                "image_id": img0,
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {
                    "LC04": {"certainty": "clear", "subtypes": ["grazing_visible"]},
                    "BF20": {"certainty": "probable", "subtypes": []},
                },
                "dominant_code": "BF20",
                "unmapped_feature": True,
                "notes": "Coastal lighthouse",
                "elapsed_ms": 4800,
            },
        )
        assert sub_resp.status_code == 200, sub_resp.text
        assert sub_resp.json()["saved"]["status"] == "submitted"
        assert sub_resp.json()["total_saved"] == 1

        qstat2 = client.get(f"/api/sessions/{sid}/queue-status").json()
        assert qstat2["labeled_count"] == 1
        assert "coverage" not in qstat2

        # 5. JSON and Parquet exports preserve status and unmapped_feature columns.
        j_exp = client.get(f"/api/admin/export/json?campaign_id={cid}").json()
        assert len(j_exp["annotations"]) == 1
        assert j_exp["annotations"][0]["status"] == "submitted"
        assert j_exp["annotations"][0]["unmapped_feature"] is True

        pq_resp = client.get(f"/api/admin/export/parquet?campaign_id={cid}")
        assert pq_resp.status_code == 200
        tbl = pq.read_table(io.BytesIO(pq_resp.content))
        assert tbl["status"].to_pylist() == ["submitted"]
        assert tbl["unmapped_feature"].to_pylist() == [True]


def test_explicit_require_subtype_false_overrides_legacy_defaults(
    tmp_path: Path,
) -> None:
    app = create_app(Settings.from_env(data_dir_override=tmp_path))
    custom_tax = {
        "name": "Custom Explicit Tax",
        "version": "1.0",
        "stage_0_photo_gate": {
            "scene_usability": {
                "options": [
                    {
                        "code": "PG_OUTDOOR_SCENE",
                        "label": "Scene",
                        "proceed_to_layer_1": True,
                    }
                ]
            },
            "viewpoint": {"options": [{"code": "VP_GROUND", "label": "Ground"}]},
        },
        "axes": [
            {
                "id": "a1",
                "label": "Axis 1",
                "labels": [
                    {
                        "code": "LC05",
                        "label": "Arable optional",
                        "subtypes": ["crop", "type_unclear"],
                        "require_subtype": False,
                    }
                ],
            }
        ],
    }
    with TestClient(app) as client:
        _login_admin(client, app.state.settings.admin_token)
        resp = client.post(
            "/api/admin/campaigns",
            data={"name": "explicit-false"},
            files=[
                ("files", ("a.jpg", _make_jpeg_bytes((10, 20, 30)), "image/jpeg")),
                (
                    "taxonomy_file",
                    ("tax.json", json.dumps(custom_tax).encode(), "application/json"),
                ),
            ],
            headers=SAME_ORIGIN,
        )
        assert resp.status_code == 201, resp.text
        cid = resp.json()["campaign"]["id"]
        sess = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "Tester",
                "mode": "continue",
            },
        ).json()["session"]
        ws = client.get(f"/api/sessions/{sess['session_id']}/workspace").json()
        assert ws["taxonomy_rules"]["required_subtype_parents"] == []
        img0 = ws["images"][0]["image_id"]
        ok = client.post(
            "/api/annotations",
            json={
                "session_id": sess["session_id"],
                "image_id": img0,
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"LC05": {"certainty": "clear", "subtypes": []}},
            },
        )
        assert ok.status_code == 200, ok.text


def test_hidden_priority_scheduling_and_v324_default(tmp_path: Path) -> None:
    app = create_app(Settings.from_env(data_dir_override=tmp_path))
    with TestClient(app) as client:
        _login_admin(client, app.state.settings.admin_token)
        camp = _upload_campaign(client, "priority-test", count=5)
        cid = camp["id"]
        imgs_db = client.app.state.db.get_campaign_images(cid)
        # Boost the last two images (seq 4 and 5) to high priority via blind_id and filename.
        prio_resp = client.post(
            f"/api/admin/campaigns/{cid}/priorities",
            json={
                "priorities": {
                    imgs_db[4]["blind_id"]: 100.0,
                    imgs_db[3]["original_filename"]: 50.0,
                }
            },
            headers=SAME_ORIGIN,
        )
        assert prio_resp.status_code == 200, prio_resp.text
        assert prio_resp.json()["updated_count"] == 2

        sess = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "PrioRater",
                "mode": "continue",
                "requested_count": 2,
            },
        ).json()["session"]
        ws = client.get(f"/api/sessions/{sess['session_id']}/workspace").json()
        assert ws["taxonomy"]["version"] == "3.2.4-freeze-candidate"
        got_ids = [im["image_id"] for im in ws["images"]]
        assert set(got_ids) == {imgs_db[4]["public_id"], imgs_db[3]["public_id"]}
        assert all("priority" not in im for im in ws["images"])


def test_v323_historic_flag_closeup_optional_vp_and_bf14_subtypes(
    tmp_path: Path,
) -> None:
    app = create_app(Settings.from_env(data_dir_override=tmp_path))
    with TestClient(app) as client:
        _login_admin(client, app.state.settings.admin_token)
        camp = _upload_campaign(client, "v323-features-test", count=2)
        cid = camp["id"]
        sess = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "V323Rater",
                "mode": "continue",
                "requested_count": 2,
            },
        ).json()["session"]
        sid = sess["session_id"]
        imgs = client.get(f"/api/sessions/{sid}/workspace").json()["images"]

        # 1. BF14 requires a Blue Economy subtype under v3.2.3.
        bad_bf14 = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": imgs[0]["image_id"],
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"BF14": {"certainty": "clear", "subtypes": []}},
            },
        )
        assert bad_bf14.status_code == 400

        # 2. Valid BF14 + historic_or_archival_photo flag persists across SQLite, JSON, and Parquet.
        ok_bf14 = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": imgs[0]["image_id"],
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {
                    "BF14": {
                        "certainty": "clear",
                        "subtypes": ["aquaculture_or_fishing_structure"],
                    },
                    "AC01": {"certainty": "probable", "subtypes": ["forestry_work"]},
                },
                "dominant_code": "BF14",
                "historic_or_archival_photo": True,
            },
        )
        assert ok_bf14.status_code == 200, ok_bf14.text
        assert ok_bf14.json()["saved"]["historic_or_archival_photo"] is True

        # 3. PG_OUTDOOR_CLOSEUP allows null viewpoint and unlocks CM05 dry-stone wall close-ups.
        ok_closeup = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": imgs[1]["image_id"],
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_CLOSEUP",
                "stage0_viewpoint": None,
                "labels": {
                    "CM05": {
                        "certainty": "clear",
                        "subtypes": ["dry_stone_or_field_wall"],
                    }
                },
                "dominant_code": "CM05",
            },
        )
        assert ok_closeup.status_code == 200, ok_closeup.text
        assert ok_closeup.json()["saved"]["stage0_viewpoint"] is None

        # 4. Parquet export includes historic_or_archival_photo column.
        pq_resp = client.get(f"/api/admin/export/parquet?campaign_id={cid}")
        assert pq_resp.status_code == 200
        tbl = pq.read_table(io.BytesIO(pq_resp.content))
        assert dict(
            zip(
                tbl["public_id"].to_pylist(),
                tbl["historic_or_archival_photo"].to_pylist(),
            )
        ) == {imgs[0]["image_id"]: True, imgs[1]["image_id"]: False}


def test_v324_cm08_split_qa00_null_dominant_and_seeder_guard(tmp_path: Path) -> None:
    app = create_app(Settings.from_env(data_dir_override=tmp_path))
    with TestClient(app) as client:
        _login_admin(client, app.state.settings.admin_token)
        camp = _upload_campaign(client, "v324-checks", count=2)
        cid = camp["id"]
        sess = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "V324Rater",
                "mode": "continue",
                "requested_count": 2,
            },
        ).json()["session"]
        sid = sess["session_id"]
        imgs = client.get(f"/api/sessions/{sid}/workspace").json()["images"]

        # 1. CM08 split subtypes (dry_bed_or_cracked_soil vs inundation_or_flood_water)
        ok_cm08 = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": imgs[0]["image_id"],
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {
                    "CM08": {
                        "certainty": "clear",
                        "subtypes": ["dry_bed_or_cracked_soil"],
                    }
                },
                "dominant_code": "CM08",
            },
        )
        assert ok_cm08.status_code == 200, ok_cm08.text

        # 2. QA00 exclusive fallback strips dominant_code to None (dominance inapplicable)
        ok_qa00 = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": imgs[1]["image_id"],
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"QA00": {"certainty": "clear", "subtypes": []}},
                "dominant_code": "QA00",
            },
        )
        assert ok_qa00.status_code == 200, ok_qa00.text
        assert ok_qa00.json()["saved"]["dominant_code"] is None

        # 3. Submitted annotation with an unselected/invalid dominant_code must fail (never masquerade as tie)
        bad_dom = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": imgs[0]["image_id"],
                "status": "submitted",
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"LC03": {"certainty": "clear", "subtypes": []}},
                "dominant_code": "BF07",
            },
        )
        assert bad_dom.status_code == 400
        assert "Dominant feature" in bad_dom.json()["detail"]
