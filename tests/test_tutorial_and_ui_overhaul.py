"""Tests for Tutorial mode, taxonomy v3.2.4 readability, exclusive groups, and UI overhaul invariants."""

from __future__ import annotations

import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import STATIC_DIR, Settings
from app.main import create_app
from app.taxonomy import load_default_taxonomy, validate_annotation_payload


def _make_client(tmp_path: Path) -> TestClient:
    cfg = Settings.from_env(data_dir_override=tmp_path / "data")
    return TestClient(create_app(cfg))


def test_tutorial_endpoint_and_images_are_read_only_and_blinded(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    resp = client.get("/api/tutorial")
    assert resp.status_code == 200
    body = resp.json()
    assert body["mode"] == "tutorial"
    assert "research_metadata" not in body["taxonomy"]
    assert "migration" not in body["taxonomy"]
    items = body["items"]
    assert len(items) == 20

    tax = load_default_taxonomy()
    bare_code_re = re.compile(
        r"(?<!\()\b(?:LC\d{2}|BF\d{2}[ab]?|AC\d{2}|CM\d{2}|OR\d{2}[ab]?|QA00)\b(?!\))"
    )
    for item in items:
        assert item["blind_id"].startswith("TUT_")
        assert item["rationale"].strip()
        assert (item.get("license_info") or "").strip(), (
            f"missing license_info on {item['blind_id']}"
        )
        assert bare_code_re.search(item["title"]) is None, (
            f"code in title: {item['title']}"
        )
        assert bare_code_re.search(item["rationale"]) is None, (
            f"bare code in {item['blind_id']}: {item['rationale']}"
        )
        cleaned, err = validate_annotation_payload(item["annotation"], tax)
        assert err is None and cleaned is not None
        img_resp = client.get(item["url"])
        assert img_resp.status_code == 200
        assert img_resp.headers["content-type"].startswith("image/")
        assert len(img_resp.content) > 2000

    assert client.get("/api/tutorial/images/../tutorial_20.json").status_code in (
        400,
        404,
    )
    assert client.get("/api/tutorial/images/INVALID.jpg").status_code == 400


def test_taxonomy_readability_zero_unresolved_and_exclusive_validation() -> None:
    tax = load_default_taxonomy()
    bare_re = re.compile(
        r"(?<!\()\b(?:LC\d{2}|BF\d{2}[ab]?|AC\d{2}|CM\d{2}|OR\d{2}[ab]?|QA00)\b(?!\))"
    )
    by_code = {lbl["code"]: lbl for ax in tax["axes"] for lbl in ax["labels"]}
    assert len(by_code) == 63
    assert "regional_anchors" in by_code["CM01"]
    assert len(by_code["CM01"]["regional_anchors"]) == 6

    for code, lbl in by_code.items():
        assert lbl.get("summary")
        assert lbl.get("include_bullets")
        assert lbl.get("exclude_bullets")
        for field in ("label", "summary", "definition"):
            val = lbl.get(field) or ""
            assert "unresolved" not in val.lower(), f"unresolved in {code}.{field}"
            if field != "label":
                assert bare_re.search(val) is None, (
                    f"bare code in {code}.{field}: {val}"
                )

    # LC01 has exclusive_subtypes=True: broadleaf + conifer simultaneously must be rejected on submit
    bad_lc01 = {
        "status": "submitted",
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {
            "LC01": {"certainty": "clear", "subtypes": ["broadleaf", "conifer"]}
        },
        "dominant_code": "LC01",
    }
    _, err = validate_annotation_payload(bad_lc01, tax)
    assert err is not None and "at most one subtype" in err
    assert "Woodland or forest (LC01)" in err

    # Required subtype error includes human label + code
    missing_sub = {
        "status": "submitted",
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {"BF18": {"certainty": "clear", "subtypes": []}},
        "dominant_code": "BF18",
    }
    _, err_sub = validate_annotation_payload(missing_sub, tax)
    assert err_sub is not None and "Renewable energy equipment (BF18)" in err_sub

    # QA00 combined with another class returns human-readable error message
    bad_qa00 = {
        "status": "submitted",
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {
            "QA00": {"certainty": "clear", "subtypes": []},
            "LC03": {"certainty": "clear", "subtypes": []},
        },
        "dominant_code": "LC03",
    }
    _, err_qa = validate_annotation_payload(bad_qa00, tax)
    assert (
        err_qa is not None and "QA00" in err_qa and "must be selected alone" in err_qa
    )

    # Default v3.2.4 permits OR03a + OR03b together when distinct farm and pet/non-farm animals co-occur
    both_animals = {
        "status": "submitted",
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {
            "OR03a": {"certainty": "clear", "subtypes": ["sheep_or_goats"]},
            "OR03b": {"certainty": "clear", "subtypes": ["companion_or_riding_cued"]},
        },
        "dominant_code": "OR03a",
    }
    cleaned_animals, err_animals = validate_annotation_payload(both_animals, tax)
    assert err_animals is None and cleaned_animals is not None

    # Schema-driven exclusive_group enforcement on custom taxonomy
    custom_tax = load_default_taxonomy()
    custom_tax = {**custom_tax, "axes": [dict(ax) for ax in custom_tax["axes"]]}
    ax4 = custom_tax["axes"][-1]
    ax4["labels"] = [
        (
            {**lbl, "exclusive_group": "animal_role"}
            if lbl["code"] in ("OR03a", "OR03b")
            else lbl
        )
        for lbl in ax4["labels"]
    ]
    bad_group = {
        "status": "submitted",
        "stage0_usability": "PG_OUTDOOR_SCENE",
        "stage0_viewpoint": "VP_GROUND",
        "labels": {
            "OR03a": {"certainty": "clear", "subtypes": []},
            "OR03b": {"certainty": "clear", "subtypes": []},
        },
        "dominant_code": "OR03a",
    }
    _, err_grp = validate_annotation_payload(bad_group, custom_tax)
    assert err_grp is not None and "animal_role" in err_grp


def test_ui_html_and_default_exemplars_invariants(tmp_path: Path) -> None:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    assert 'id="jumpInput"' not in html
    assert 'id="jumpBtn"' not in html
    assert "CM01 Regional Vernacular Anchors" not in html
    assert 'id="panelSplitter"' in html
    assert 'id="toastRegion"' in html and 'popover="manual"' in html
    assert 'id="classHovercard"' in html
    assert 'id="boundariesPopover"' not in html
    assert 'id="activePhotoViewport"' in html
    assert 'id="activePhotoLicense"' in html
    assert 'id="lightboxLicense"' in html
    assert 'id="subtypeDrawer"' in html
    assert 'id="taxonomySearchBar"' in html
    assert 'id="cardsPerRowInput"' in html
    assert 'id="examplesCountInput"' in html
    assert 'id="examplesSwitch"' not in html
    assert "cards per row</label>" in html
    assert ">and</span>" in html
    assert "example images per card</label>" in html
    assert 'ID: <strong id="blindIdBadge">' in html
    assert 'id="tutorialBanner"' in html

    client = _make_client(tmp_path)
    ex_resp = client.get("/api/tutorial")
    exemplars = ex_resp.json()["exemplars"]
    sub_map = exemplars.get("_subtypes") or {}
    stage0_map = exemplars.get("_stage0") or {}
    parent_keys = [k for k in exemplars if not k.startswith("_")]
    assert len(parent_keys) == 62
    assert all(len(exemplars[k]) == 3 for k in parent_keys)
    assert len(sub_map) == 83
    assert len(stage0_map) == 12
    assert all(isinstance(v, list) and len(v) == 3 for v in stage0_map.values())
    assert "meadow" in (stage0_map["PG_OUTDOOR_SCENE"][0].get("caption") or "").lower()
    assert stage0_map["PG_OUTDOOR_SCENE"][0].get("license") == "CC BY-SA 4.0"
    assert "map" in (stage0_map["PG_NON_PHOTO_GRAPHIC"][0].get("caption") or "").lower()
    sample_file = next(iter(sub_map.values()))["filename"]
    sample_s0 = stage0_map["PG_NON_PHOTO_GRAPHIC"][0]["filename"]
    assert client.get(f"/exemplars/{sample_file}").status_code == 200
    assert client.get(f"/exemplars/{sample_s0}").status_code == 200
    assert client.get("/exemplars/../../secret.txt").status_code in (400, 404)

    # Upgrade safety: stale data/exemplars manifest lacking list-valued _stage0 falls back to bundled defaults
    stale_dir = tmp_path / "stale_data" / "exemplars"
    stale_dir.mkdir(parents=True)
    (stale_dir / "manifest.json").write_text(
        '{"LC01": [], "_subtypes": {"LC01:mixed": {}}, "_stage0": {"PG_OUTDOOR_SCENE": {"filename": "old.jpg"}}}',
        encoding="utf-8",
    )
    stale_cfg = Settings.from_env(data_dir_override=tmp_path / "stale_data")
    stale_client = TestClient(create_app(stale_cfg))
    stale_ex = stale_client.get("/api/tutorial").json()["exemplars"]
    assert len(stale_ex.get("_subtypes") or {}) == 83
    assert len(stale_ex.get("_stage0") or {}) == 12
    assert isinstance(stale_ex["_stage0"]["PG_OUTDOOR_SCENE"], list)


def test_campaign_image_license_info_round_trip(tmp_path: Path) -> None:
    cfg = Settings.from_env(data_dir_override=tmp_path / "data")
    app = create_app(cfg)
    db = app.state.db
    db.create_campaign(
        campaign_id="lic-test",
        name="License Test Campaign",
        description="Checks license_info persistence",
        taxonomy=load_default_taxonomy(),
        images=[
            {
                "id": "lic-test__00001",
                "seq": 1,
                "blind_id": "LIC_001",
                "original_filename": "LIC_001.jpg",
                "stored_relpath": "00001.jpg",
                "batch": 1,
                "requires_double_annotation": False,
                "priority": 0.0,
                "license_info": "CC BY-SA 4.0 (Wikimedia Commons; author blinded during coding)",
                "sha256": "0" * 64,
                "width": 512,
                "height": 384,
            }
        ],
    )
    client = TestClient(app)
    start = client.post(
        "/api/sessions/start",
        json={
            "campaign_id": "lic-test",
            "password": "test",
            "labeler_name": "Tester",
            "mode": "fresh",
            "requested_count": 1,
        },
    )
    assert start.status_code == 200
    sid = start.json()["session"]["session_id"]
    ws = client.get(f"/api/sessions/{sid}/workspace")
    assert ws.status_code == 200
    imgs = ws.json()["images"]
    assert len(imgs) == 1
    assert "Wikimedia" not in imgs[0]["license_info"]
    assert "blinded" in imgs[0]["license_info"].lower()
    stored = db.get_campaign_images("lic-test")
    assert (
        stored[0]["license_info"]
        == "CC BY-SA 4.0 (Wikimedia Commons; author blinded during coding)"
    )


def test_static_demo_site_build_and_relative_js_imports(tmp_path: Path) -> None:
    from scripts.build_demo_site import build_demo_site

    # Every ES module in app/static must use relative imports so both FastAPI and GitHub Pages subpaths work
    for js_file in sorted(STATIC_DIR.glob("*.js")):
        txt = js_file.read_text(encoding="utf-8")
        assert 'from "/static/' not in txt, (
            f"Absolute /static/ import found in {js_file.name}"
        )

    out_dir = tmp_path / "_site"
    bundle = build_demo_site(out_dir)

    assert len(bundle["demo_images"]) == 10
    assert len(bundle["tutorial_items"]) == 20
    assert "research_metadata" not in bundle["taxonomy"]
    assert "migration" not in bundle["taxonomy"]
    assert (out_dir / ".nojekyll").is_file()
    assert (out_dir / "demo-bundle.json").is_file()
    assert (out_dir / "static" / "demo_backend.js").is_file()
    assert (out_dir / "static" / "demo_admin.js").is_file()

    index_html = (out_dir / "index.html").read_text(encoding="utf-8")
    admin_html = (out_dir / "admin.html").read_text(encoding="utf-8")
    for doc in (index_html, admin_html):
        assert '<meta name="labeler-demo-mode" content="true">' in doc
        assert 'http-equiv="Content-Security-Policy"' in doc
        assert 'href="/static/' not in doc
        assert 'src="/static/' not in doc
    assert 'href="./admin.html"' in index_html
    assert 'href="./"' in admin_html
