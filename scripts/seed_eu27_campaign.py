"""Import an existing GRANULAR blind benchmark package (manifest + images + exemplars) into data/."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings  # noqa: E402
from app.db import Database  # noqa: E402
from app.routes_labeler import CAMPAIGN_ID_RE  # noqa: E402
from app.taxonomy import load_default_taxonomy, validate_taxonomy_structure  # noqa: E402


def link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Seed an existing blind annotation package into SQLite."
    )
    parser.add_argument(
        "--pkg-dir", required=True, help="Path to benchmark_annotation_pkg directory"
    )
    parser.add_argument("--data-dir", default=None, help="Override LABELER_DATA_DIR")
    parser.add_argument("--campaign-id", default="eu27-rural-v311")
    parser.add_argument("--campaign-name", default="EU-27 Rural Benchmark v3.1.1")
    parser.add_argument(
        "--description", default="Stratified 2,000-image EU-27 blind rural benchmark"
    )
    args = parser.parse_args()

    if not CAMPAIGN_ID_RE.match(args.campaign_id):
        raise SystemExit(
            f"Invalid --campaign-id '{args.campaign_id}': must match {CAMPAIGN_ID_RE.pattern}"
        )

    pkg_dir = Path(args.pkg_dir).expanduser().resolve()
    manifest_path = pkg_dir / "blind_annotation_manifest.json"
    images_src_dir = (pkg_dir / "images_blind").resolve()
    tax_path = pkg_dir / "taxonomy_v3_1.json"
    exemplars_src = pkg_dir / "labeling_ui" / "exemplars"

    settings = Settings.from_env(Path(args.data_dir) if args.data_dir else None)
    db = Database(
        db_path=settings.db_path,
        journal_path=settings.journal_path,
        backups_dir=settings.backups_dir,
        backup_every_n_saves=settings.backup_every_n_saves,
        max_backups=settings.max_backups,
    )

    if db.get_campaign(args.campaign_id) is not None:
        sys.stdout.write(
            f"Campaign '{args.campaign_id}' already exists in {settings.db_path}.\n"
        )
        return

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw_tax = (
        json.loads(tax_path.read_text(encoding="utf-8"))
        if tax_path.is_file()
        else load_default_taxonomy()
    )
    taxonomy = validate_taxonomy_structure(raw_tax)

    dest_images_dir = (settings.campaigns_dir / args.campaign_id / "images").resolve()
    dest_images_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict] = []
    for seq, item in enumerate(manifest, start=1):
        fname = Path(str(item["filename"])).name
        src_img = (images_src_dir / fname).resolve()
        if not src_img.is_relative_to(images_src_dir) or not src_img.is_file():
            continue
        dst_img = (dest_images_dir / fname).resolve()
        if not dst_img.is_relative_to(dest_images_dir):
            raise ValueError(f"Unsafe target filename: {fname}")
        link_or_copy(src_img, dst_img)
        raw = src_img.read_bytes()
        with Image.open(src_img) as im:
            width, height = im.size
        records.append(
            {
                "id": f"{args.campaign_id}__{item['blind_id']}",
                "seq": seq,
                "blind_id": str(item["blind_id"]),
                "original_filename": fname,
                "stored_relpath": fname,
                "batch": int(item.get("batch", 1)),
                "requires_double_annotation": bool(
                    item.get("requires_double_annotation", False)
                ),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "width": int(width),
                "height": int(height),
            }
        )

    if not records:
        shutil.rmtree(settings.campaigns_dir / args.campaign_id, ignore_errors=True)
        raise SystemExit(
            f"No valid images found under {images_src_dir}; aborting seed."
        )

    db.create_campaign(
        campaign_id=args.campaign_id,
        name=args.campaign_name,
        description=args.description,
        taxonomy=taxonomy,
        images=records,
    )

    if exemplars_src.is_dir():
        settings.exemplars_dir.mkdir(parents=True, exist_ok=True)
        for src_file in exemplars_src.iterdir():
            if src_file.is_file():
                link_or_copy(src_file, settings.exemplars_dir / src_file.name)

    sys.stdout.write(
        f"Seeded campaign '{args.campaign_id}' with {len(records):,} images into {settings.data_dir}\n"
    )


if __name__ == "__main__":
    main()
