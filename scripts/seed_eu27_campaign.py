"""Import an existing GRANULAR blind benchmark package (manifest + images + exemplars) into data/."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings
from app.db import Database
from app.routes_media import CAMPAIGN_ID_RE
from app.taxonomy import load_default_taxonomy, validate_taxonomy_structure
from app.uploads import normalize_photo


def link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def validate_manifest(manifest, images_src_dir, campaign_id):
    if not isinstance(manifest, list) or not manifest:
        raise ValueError("Expected a non-empty image manifest.")
    ids, files = set(), set()
    for entry in manifest:
        batch = entry.get("batch", 1)
        if type(batch) is not int or not 1 <= batch <= 2147483647:
            raise ValueError(f"Invalid manifest batch {batch!r}")
        fname = entry["filename"]
        blind_id = entry["blind_id"]
        if (
            not isinstance(blind_id, str)
            or not blind_id.strip()
            or blind_id != blind_id.strip()
            or not isinstance(entry.get("requires_double_annotation", False), bool)
            or len(blind_id) > 128
            or not isinstance(fname, str)
            or not fname
            or Path(fname).name != fname
        ):
            raise ValueError(f"Invalid manifest entry in {campaign_id}: {fname}")
        src = images_src_dir / fname
        if not src.is_file() or src.is_symlink():
            raise ValueError(f"Missing or invalid source image: {fname}")
        if blind_id in ids or fname in files:
            raise ValueError(f"Duplicate manifest ID or file: {fname}")
        ids.add(blind_id)
        files.add(fname)


def _collect_image_records(manifest, images_src_dir, dest_images_dir, campaign_id):
    records = []
    for seq, item in enumerate(manifest, 1):
        fname = item["filename"]
        src = images_src_dir / fname
        raw = src.read_bytes()
        content, width, height = normalize_photo(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if item.get("sha256") and item["sha256"] != digest:
            raise ValueError(f"Source digest mismatch: {fname}")
        stored_name = f"{seq:06d}.png"
        with (dest_images_dir / stored_name).open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        records.append(
            {
                "id": f"{campaign_id}__{item['blind_id']}",
                "seq": seq,
                "blind_id": str(item["blind_id"]),
                "original_filename": fname,
                "stored_relpath": stored_name,
                "batch": int(item.get("batch", 1)),
                "requires_double_annotation": bool(
                    item.get("requires_double_annotation", False)
                ),
                "is_anchor": bool(item.get("is_anchor", False)),
                "target_raters": int(
                    item.get(
                        "target_raters",
                        2 if item.get("requires_double_annotation", False) else 1,
                    )
                ),
                "priority": float(item.get("priority", 0.0)),
                "license_info": str(item.get("license_info") or "")[:240],
                "sha256": digest,
                "media_sha256": hashlib.sha256(content).hexdigest(),
                "width": width,
                "height": height,
            }
        )
    return records


def verify_existing(db, campaign_id, manifest, images_src_dir, taxonomy, dest):
    with db.read_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM campaign_images WHERE campaign_id=? ORDER BY seq",
            (campaign_id,),
        ).fetchall()
    if (
        len(rows) != len(manifest)
        or db.get_campaign(campaign_id)["taxonomy"] != taxonomy
    ):
        raise ValueError("Existing campaign count or taxonomy differs.")
    for row, item in zip(rows, manifest, strict=True):
        source = images_src_dir / item["filename"]
        stored = dest / row["stored_relpath"]
        if (
            row["original_filename"] != source.name
            or row["blind_id"] != str(item["blind_id"])
            or row["batch"] != int(item.get("batch", 1))
            or bool(row["requires_double_annotation"])
            != bool(item.get("requires_double_annotation", False))
            or row["sha256"] != hashlib.sha256(source.read_bytes()).hexdigest()
            or (item.get("sha256") and row["sha256"] != item["sha256"])
            or (row["media_sha256"] or row["sha256"])
            != hashlib.sha256(stored.read_bytes()).hexdigest()
        ):
            raise ValueError(f"Existing campaign differs at {source.name}")


def _copy_exemplars(exemplars_src: Path, exemplars_dst: Path) -> None:
    if not exemplars_src.is_dir():
        return
    exemplars_dst.mkdir(parents=True, exist_ok=True)
    for src_file in exemplars_src.iterdir():
        if src_file.is_file():
            link_or_copy(src_file, exemplars_dst / src_file.name)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed an existing blind annotation package into SQLite."
    )
    parser.add_argument(
        "--pkg-dir", required=True, help="Path to benchmark_annotation_pkg directory"
    )
    parser.add_argument(
        "--expected-count", type=int, help="Require exactly this many manifest rows"
    )
    parser.add_argument("--data-dir", default=None, help="Override LABELER_DATA_DIR")
    parser.add_argument("--campaign-id", default="eu27-rural-v324")
    parser.add_argument("--campaign-name", default="EU-27 Rural Benchmark v3.2.4")
    parser.add_argument(
        "--description", default="Stratified 2,000-image EU-27 blind rural benchmark"
    )
    parser.add_argument(
        "--taxonomy-file",
        default=None,
        help="Optional explicit taxonomy JSON path (defaults to bundled v3.2.4 taxonomy)",
    )
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--lease-ttl-hours", type=int, default=24)
    parser.add_argument(
        "--allow-legacy-taxonomy",
        action="store_true",
        help="Allow seeding a taxonomy version other than 3.2.4*",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()

    if not CAMPAIGN_ID_RE.fullmatch(args.campaign_id):
        raise SystemExit(
            f"Invalid --campaign-id '{args.campaign_id}': must match {CAMPAIGN_ID_RE.pattern}"
        )

    pkg_dir = Path(args.pkg_dir).expanduser().resolve()
    images_src_dir = (pkg_dir / "images_blind").resolve()
    settings = Settings.from_env(Path(args.data_dir) if args.data_dir else None)
    db = Database(
        db_path=settings.db_path,
        journal_path=settings.journal_path,
        backups_dir=settings.backups_dir,
        backup_every_n_saves=settings.backup_every_n_saves,
        max_backups=settings.max_backups,
    )
    manifest = json.loads(
        (pkg_dir / "blind_annotation_manifest.json").read_text(encoding="utf-8")
    )
    if args.taxonomy_file:
        raw_tax = json.loads(
            Path(args.taxonomy_file).expanduser().resolve().read_text(encoding="utf-8")
        )
    else:
        raw_tax = load_default_taxonomy()
    taxonomy = validate_taxonomy_structure(raw_tax)
    tax_ver = str(taxonomy.get("version") or "")
    if not args.allow_legacy_taxonomy and not tax_ver.startswith("3.2.4"):
        raise SystemExit(
            f"Refusing to seed unexpected taxonomy version '{tax_ver}'. "
            "Pass --allow-legacy-taxonomy to override intentionally."
        )

    campaign_root = settings.campaigns_dir / args.campaign_id
    if campaign_root.is_symlink():
        raise ValueError("Refusing to seed a symlinked directory")
    dest_images_dir = (campaign_root / "images").resolve()
    validate_manifest(manifest, images_src_dir, args.campaign_id)
    if args.expected_count is not None and args.expected_count != len(manifest):
        raise ValueError(
            f"Expected {args.expected_count} images, found {len(manifest)} in manifest"
        )
    if db.get_campaign(args.campaign_id):
        verify_existing(
            db, args.campaign_id, manifest, images_src_dir, taxonomy, dest_images_dir
        )
        _copy_exemplars(pkg_dir / "labeling_ui" / "exemplars", settings.exemplars_dir)
        print(f"Verified existing campaign with {len(manifest)} images.")
        return
    campaign_root.mkdir(exist_ok=False)
    try:
        dest_images_dir.mkdir()
        records = _collect_image_records(
            manifest, images_src_dir, dest_images_dir, args.campaign_id
        )
        if not records:
            raise SystemExit(
                f"No valid images found under {images_src_dir}; aborting seed."
            )
        db.create_campaign(
            args.campaign_id,
            args.campaign_name,
            args.description,
            taxonomy,
            records,
            default_batch_size=args.batch_size,
            lease_ttl_hours=args.lease_ttl_hours,
        )
    except BaseException:
        if db.get_campaign(args.campaign_id) is None:
            shutil.rmtree(campaign_root)
        raise
    _copy_exemplars(pkg_dir / "labeling_ui" / "exemplars", settings.exemplars_dir)
    sys.stdout.write(
        f"Seeded campaign '{args.campaign_id}' with {len(records):,} images into {settings.data_dir}\n"
    )


if __name__ == "__main__":
    main()
