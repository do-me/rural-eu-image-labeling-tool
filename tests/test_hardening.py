"""Regression tests for SWE review hardening fixes."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.config import Settings, load_dotenv_if_present
from app.main import create_app
from app.uploads import sanitize_original_filename

ADMIN_TOKEN = "hardening-admin-token-123456"


def _jpeg_bytes(color: tuple[int, int, int] = (50, 120, 80)) -> bytes:
    im = Image.new("RGB", (64, 48), color)
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def test_dotenv_loader_and_empty_env_vars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# comment\n"
        'LABELER_TEST_A="quoted value"\n'
        "export LABELER_TEST_B=plain\n"
        "LABELER_TEST_EXISTING=from_file\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("LABELER_TEST_A", raising=False)
    monkeypatch.delenv("LABELER_TEST_B", raising=False)
    monkeypatch.setenv("LABELER_TEST_EXISTING", "from_process")
    load_dotenv_if_present(env_file)
    assert os.environ["LABELER_TEST_A"] == "quoted value"
    assert os.environ["LABELER_TEST_B"] == "plain"
    assert os.environ["LABELER_TEST_EXISTING"] == "from_process"

    # Empty LABELER_DATA_DIR must never resolve to cwd / repo root
    monkeypatch.setenv("LABELER_DATA_DIR", "   ")
    cfg = Settings.from_env(data_dir_override=tmp_path / "safe_data")
    assert cfg.data_dir == (tmp_path / "safe_data").resolve()
    assert cfg.tmp_dir.is_dir()


def test_long_idle_elapsed_ms_unicode_and_static_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", ADMIN_TOKEN)
    cfg = Settings.from_env(data_dir_override=tmp_path / "data")
    with TestClient(create_app(cfg)) as client:
        assert client.get("/static/app.js").headers.get("cache-control") == "no-cache"

        # Non-ASCII filenames preserve Unicode stem and extension
        assert sanitize_original_filename("фото_луг.jpg") == "фото_луг.jpg"
        assert sanitize_original_filename("straße_01.PNG") == "straße_01.png"

        up = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": ADMIN_TOKEN},
            data={"name": "Unicode & Idle Test"},
            files=[("files", ("фото_луг.jpg", _jpeg_bytes(), "image/jpeg"))],
        )
        assert up.status_code == 201, up.text
        cid = up.json()["campaign"]["id"]

        # NFD and NFC forms of "José" resolve to the exact same session
        nfd_name = "Jose\u0301"
        nfc_name = "Jos\u00e9"
        s1 = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": nfd_name,
                "mode": "continue",
            },
        )
        assert s1.status_code == 200, s1.text
        sid = s1.json()["session"]["session_id"]
        ws = client.get(f"/api/sessions/{sid}/workspace").json()
        img_id = ws["images"][0]["image_id"]

        # 2-hour idle elapsed_ms clamps cleanly to 3_600_000 instead of 422
        save = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": img_id,
                "stage0_usability": "PG_OUTDOOR_SCENE",
                "stage0_viewpoint": "VP_GROUND",
                "labels": {"LC01": {"certainty": "clear", "subtypes": []}},
                "elapsed_ms": 7_200_000,
            },
        )
        assert save.status_code == 200, save.text
        assert save.json()["saved"]["elapsed_ms"] == 3_600_000

        lu = client.post(
            "/api/sessions/lookup",
            json={"campaign_id": cid, "password": "test", "labeler_name": nfc_name},
        ).json()
        assert lu["has_previous_labels"] is True
        assert lu["latest_session"]["session_id"] == sid

        ev_resp = client.get(
            "/api/admin/export/events.ndjson", headers={"X-Admin-Token": ADMIN_TOKEN}
        )
        assert ev_resp.status_code == 200
        assert len(ev_resp.text.strip().splitlines()) == 1


def test_proxy_forwarded_host_and_custom_restricted_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("LABELER_ADMIN_TOKEN", ADMIN_TOKEN)
    monkeypatch.setenv("LABELER_TRUSTED_PROXIES", "testclient")
    monkeypatch.setenv("LABELER_SECURE_COOKIES", "1")
    cfg = Settings.from_env(data_dir_override=tmp_path / "data")
    with TestClient(create_app(cfg), base_url="https://testserver") as client:
        # Reverse proxy sending X-Forwarded-Host with :443 matches https://labels.example.org
        ok = client.post(
            "/api/admin/login",
            json={"token": ADMIN_TOKEN},
            headers={
                "Origin": "https://labels.example.org",
                "X-Forwarded-Host": "labels.example.org:443",
            },
        )
        assert ok.status_code == 200, ok.text

        # HTTP origin rejected when secure_cookies=True
        bad_scheme = client.post(
            "/api/admin/logout",
            headers={
                "Origin": "http://labels.example.org",
                "X-Forwarded-Host": "labels.example.org",
            },
        )
        assert bad_scheme.status_code == 403

        # Custom taxonomy with organisms_and_foreground_only enforces allowed_foreground_codes
        custom_tax = {
            "stage_0_photo_gate": {
                "scene_usability": {
                    "options": [
                        {
                            "code": "CLOSEUP_CUSTOM",
                            "label": "Closeup",
                            "proceed_to_layer_1": "organisms_and_foreground_only",
                            "allowed_foreground_codes": ["FG1"],
                        }
                    ]
                },
                "viewpoint": {"options": [{"code": "VP1", "label": "Eye"}]},
            },
            "axes": [
                {
                    "id": "ax1",
                    "label": "Axis 1",
                    "labels": [
                        {"code": "FG1", "label": "Flower"},
                        {"code": "BG1", "label": "Valley"},
                    ],
                }
            ],
        }
        up = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": ADMIN_TOKEN},
            data={"name": "Custom Restricted Gate"},
            files=[
                ("files", ("flower.jpg", _jpeg_bytes(), "image/jpeg")),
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
        assert up.status_code == 201, up.text
        cid = up.json()["campaign"]["id"]
        sid = client.post(
            "/api/sessions/start",
            json={
                "campaign_id": cid,
                "password": "test",
                "labeler_name": "Rater",
                "mode": "continue",
            },
        ).json()["session"]["session_id"]
        img_id = client.get(f"/api/sessions/{sid}/workspace").json()["images"][0][
            "image_id"
        ]
        # BG1 must be rejected for CLOSEUP_CUSTOM; FG1 must pass
        rej = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": img_id,
                "stage0_usability": "CLOSEUP_CUSTOM",
                "stage0_viewpoint": "VP1",
                "labels": {"BG1": {"certainty": "clear", "subtypes": []}},
            },
        )
        assert rej.status_code == 400
        acc = client.post(
            "/api/annotations",
            json={
                "session_id": sid,
                "image_id": img_id,
                "stage0_usability": "CLOSEUP_CUSTOM",
                "stage0_viewpoint": "VP1",
                "labels": {"FG1": {"certainty": "clear", "subtypes": []}},
            },
        )
        assert acc.status_code == 200

        # Corrupt deflate stream ZIP returns 400 (never 500)
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("a.jpg", _jpeg_bytes())
        corrupted = bytearray(zbuf.getvalue())
        corrupted[40:55] = b"\xff" * 15
        bad_zip = client.post(
            "/api/admin/campaigns",
            headers={"X-Admin-Token": ADMIN_TOKEN},
            data={"name": "Corrupt Deflate Zip"},
            files=[("files", ("bad.zip", bytes(corrupted), "application/zip"))],
        )
        assert bad_zip.status_code == 400
