"""Tests for CLI campaign seeding from flat manifest.csv ZIP archives and directories."""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from app.config import Settings
from app.db import Database
from scripts import seed_eu27_campaign


def _jpeg_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (48, 36), color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


def _write_chunk_zip(path: Path) -> None:
    manifest_buf = io.StringIO()
    writer = csv.DictWriter(
        manifest_buf,
        fieldnames=[
            "filename",
            "blind_id",
            "priority",
            "requires_double_annotation",
            "is_anchor",
            "target_raters",
            "batch",
            "license_info",
        ],
    )
    writer.writeheader()
    writer.writerow(
        {
            "filename": "RSE_0001.jpg",
            "blind_id": "RSE_0001",
            "priority": "350",
            "requires_double_annotation": "1",
            "is_anchor": "1",
            "target_raters": "10",
            "batch": "1",
            "license_info": "CC-BY-SA",
        }
    )
    writer.writerow(
        {
            "filename": "RSE_0002.jpg",
            "blind_id": "RSE_0002",
            "priority": "400",
            "requires_double_annotation": "1",
            "is_anchor": "0",
            "target_raters": "2",
            "batch": "1",
            "license_info": "CC-BY",
        }
    )
    writer.writerow(
        {
            "filename": "RSE_0003.jpg",
            "blind_id": "RSE_0003",
            "priority": "100",
            "requires_double_annotation": "0",
            "is_anchor": "0",
            "target_raters": "1",
            "batch": "4",
            "license_info": "Open Public License",
        }
    )
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("manifest.csv", manifest_buf.getvalue().encode("utf-8"))
        zf.writestr("RSE_0001.jpg", _jpeg_bytes((40, 120, 60)))
        zf.writestr("RSE_0002.jpg", _jpeg_bytes((120, 80, 40)))
        zf.writestr("RSE_0003.jpg", _jpeg_bytes((60, 90, 160)))


def test_seed_from_flat_manifest_csv_zip_and_reverify(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    data_dir = tmp_path / "data"
    pkg_zip = tmp_path / "chunk1.zip"
    _write_chunk_zip(pkg_zip)

    argv = [
        "--pkg-zip",
        str(pkg_zip),
        "--data-dir",
        str(data_dir),
        "--expected-count",
        "3",
        "--campaign-id",
        "chunk1-test",
        "--campaign-name",
        "Chunk 1 Test",
    ]
    seed_eu27_campaign.main(argv)
    out = capsys.readouterr().out
    assert "Seeded campaign 'chunk1-test' with 3 images" in out

    settings = Settings.from_env(data_dir, read_only=True)
    db = Database(
        db_path=settings.db_path,
        journal_path=settings.journal_path,
        backups_dir=settings.backups_dir,
    )
    camp = db.get_campaign("chunk1-test")
    assert camp is not None
    assert camp["lease_ttl_hours"] == 72

    with db.read_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM campaign_images WHERE campaign_id=? ORDER BY seq",
            ("chunk1-test",),
        ).fetchall()
    assert len(rows) == 3
    # Anchor row had requires_double_annotation=1 in CSV, normalized to 0 cleanly
    assert rows[0]["is_anchor"] == 1
    assert rows[0]["requires_double_annotation"] == 0
    assert rows[0]["target_raters"] == 10
    assert rows[0]["license_info"] == "CC-BY-SA"
    assert rows[1]["requires_double_annotation"] == 1
    assert rows[1]["target_raters"] == 2
    assert rows[2]["batch"] == 4
    assert rows[2]["priority"] == 100.0

    # Re-running verifies cleanly (even with normalized anchor flag!)
    seed_eu27_campaign.main(argv)
    out2 = capsys.readouterr().out
    assert "Verified existing campaign with 3 images." in out2

    # Tampering a stored flag must fail verification
    with db.write_tx() as conn:
        conn.execute(
            "UPDATE campaign_images SET priority=999.0 WHERE blind_id='RSE_0003'"
        )
    with pytest.raises(ValueError, match="Existing campaign differs"):
        seed_eu27_campaign.main(argv)
