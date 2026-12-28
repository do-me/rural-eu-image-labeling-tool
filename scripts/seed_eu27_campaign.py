"""Import an existing GRANULAR blind benchmark package (ZIP or directory) into data/."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import sys
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.config import Settings
from app.db import Database
from app.db_campaigns import _normalize_image_flags
from app.routes_media import CAMPAIGN_ID_RE
from app.taxonomy import load_default_taxonomy, validate_taxonomy_structure
from app.upload_manifest import (
    manifest_rows_from_csv_bytes,
    manifest_rows_from_filenames,
)
from app.uploads import (
    ALLOWED_IMAGE_EXTENSIONS,
    normalize_photo,
    sanitize_original_filename,
)


def _parse_json_manifest(data: bytes) -> list[dict[str, Any]]:
    raw = json.loads(data.decode("utf-8-sig"))
    return raw.get("images") if isinstance(raw, dict) else raw


def _resolve_manifest(
    has_file: Callable[[str], bool],
    read_file: Callable[[str], bytes],
    raw_paths: Callable[[], list[str]],
    source_desc: Path,
    allow_no_manifest: bool,
    missing_exc: type[Exception],
) -> list[dict[str, Any]]:
    for name, parser in (
        (
            "manifest.csv",
            lambda b: manifest_rows_from_csv_bytes(b, sanitize_original_filename),
        ),
        ("manifest.json", _parse_json_manifest),
        ("blind_annotation_manifest.json", _parse_json_manifest),
    ):
        if has_file(name):
            return parser(read_file(name))
    if allow_no_manifest:
        return manifest_rows_from_filenames(raw_paths(), ALLOWED_IMAGE_EXTENSIONS)
    raise missing_exc(
        f"No manifest.csv, manifest.json, or blind_annotation_manifest.json in {source_desc} "
        "(pass --allow-no-manifest for flat image-only packages)"
    )


def _load_zip_source(
    pkg_zip: Path, allow_no_manifest: bool
) -> tuple[list[dict[str, Any]], Callable[[str], bytes], Path | None]:
    zf = zipfile.ZipFile(pkg_zip, "r")
    try:
        raw_members = [n for n in zf.namelist() if not n.endswith("/")]
        names: dict[str, str] = {}
        for m in raw_members:
            if not any(p == "__MACOSX" or p.startswith(".") for p in Path(m).parts):
                names.setdefault(Path(m).name, m)
        manifest = _resolve_manifest(
            names.__contains__,
            lambda k: zf.read(names[k]),
            lambda: raw_members,
            pkg_zip,
            allow_no_manifest,
            ValueError,
        )
    except BaseException:
        zf.close()
        raise

    def _read_zip_image(fname: str) -> bytes:
        if (member := names.get(fname)) is None:
            raise ValueError(f"Missing image in ZIP archive: {fname}")
        return zf.read(member)

    _read_zip_image._zf = zf  # type: ignore[attr-defined]
    return manifest, _read_zip_image, None


def _load_package_source(
    pkg_zip: Path | None, pkg_dir: Path | None, *, allow_no_manifest: bool = False
) -> tuple[list[dict[str, Any]], Callable[[str], bytes], Path | None]:
    """Load manifest rows + image byte reader from a ZIP archive or directory."""
    if pkg_zip is not None:
        return _load_zip_source(pkg_zip, allow_no_manifest)
    assert pkg_dir is not None
    images_dir = (
        (pkg_dir / "images_blind").resolve()
        if (pkg_dir / "images_blind").is_dir()
        or (pkg_dir / "blind_annotation_manifest.json").is_file()
        else pkg_dir
    )
    manifest = _resolve_manifest(
        lambda k: (pkg_dir / k).is_file(),
        lambda k: (pkg_dir / k).read_bytes(),
        lambda: [
            p.name for p in images_dir.iterdir() if p.is_file() and not p.is_symlink()
        ],
        pkg_dir,
        allow_no_manifest,
        FileNotFoundError,
    )

    def _read_dir_image(fname: str) -> bytes:
        src = images_dir / fname
        if not src.is_file() or src.is_symlink():
            raise ValueError(f"Missing or invalid source image: {fname}")
        return src.read_bytes()

    return manifest, _read_dir_image, pkg_dir / "labeling_ui" / "exemplars"


def validate_manifest(
    manifest: list[dict[str, Any]],
    read_image: Callable[[str], bytes],
    campaign_id: str,
) -> None:
    if not isinstance(manifest, list) or not manifest:
        raise ValueError("Expected a non-empty image manifest.")
    ids, files = set(), set()
    for entry in manifest:
        batch = entry.get("batch", 1)
        if type(batch) is not int or not 1 <= batch <= 2147483647:
            raise ValueError(f"Invalid manifest batch {batch!r}")
        fname, blind_id = entry["filename"], entry["blind_id"]
        priority = float(entry.get("priority", 0.0))
        target_raters = entry.get(
            "target_raters", 2 if entry.get("requires_double_annotation", False) else 1
        )
        if (
            not isinstance(blind_id, str)
            or not blind_id.strip()
            or blind_id != blind_id.strip()
            or not isinstance(entry.get("requires_double_annotation", False), bool)
            or not isinstance(entry.get("is_anchor", False), bool)
            or type(target_raters) is not int
            or not 1 <= target_raters <= 100
            or not math.isfinite(priority)
            or len(blind_id) > 128
            or not isinstance(fname, str)
            or not fname
            or Path(fname).name != fname
        ):
            raise ValueError(f"Invalid manifest entry in {campaign_id}: {fname}")
        if blind_id in ids or fname in files:
            raise ValueError(f"Duplicate manifest ID or file: {fname}")
        if not read_image(fname):
            raise ValueError(f"Empty source image: {fname}")
        ids.add(blind_id)
        files.add(fname)


def _collect_image_records(
    manifest: list[dict[str, Any]],
    read_image: Callable[[str], bytes],
    dest_images_dir: Path,
    campaign_id: str,
) -> list[dict[str, Any]]:
    records = []
    for seq, item in enumerate(manifest, 1):
        fname = item["filename"]
        raw = read_image(fname)
        content, width, height = normalize_photo(raw)
        digest = hashlib.sha256(raw).hexdigest()
        if item.get("sha256") and item["sha256"] != digest:
            raise ValueError(f"Source digest mismatch: {fname}")
        stored_name = f"{seq:06d}.png"
        with (dest_images_dir / stored_name).open("xb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        req_dbl, is_anchor, target_raters = _normalize_image_flags(item)
        records.append(
            {
                "id": f"{campaign_id}__{item['blind_id']}",
                "seq": seq,
                "blind_id": str(item["blind_id"]),
                "original_filename": fname,
                "stored_relpath": stored_name,
                "batch": int(item.get("batch", 1)),
                "requires_double_annotation": bool(req_dbl),
                "is_anchor": bool(is_anchor),
                "target_raters": target_raters,
                "priority": float(item.get("priority", 0.0)),
                "license_info": str(item.get("license_info") or "")[:240],
                "sha256": digest,
                "media_sha256": hashlib.sha256(content).hexdigest(),
                "width": width,
                "height": height,
            }
        )
    return records


def verify_existing(
    db: Database,
    campaign_id: str,
    manifest: list[dict[str, Any]],
    read_image: Callable[[str], bytes],
    taxonomy: dict[str, Any],
    dest: Path,
    *,
    allow_overlap: bool = False,
) -> None:
    with db.read_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM campaign_images WHERE campaign_id=? ORDER BY seq",
            (campaign_id,),
        ).fetchall()
    existing = db.get_campaign(campaign_id)
    if (
        existing is None
        or len(rows) != len(manifest)
        or existing["taxonomy"] != taxonomy
        or bool(existing["allow_overlap"]) != bool(allow_overlap)
    ):
        raise ValueError("Existing campaign count, overlap mode, or taxonomy differs.")
    for row, item in zip(rows, manifest, strict=True):
        fname = item["filename"]
        stored = dest / row["stored_relpath"]
        exp_dbl, exp_anchor, exp_target = _normalize_image_flags(item)
        raw_sha = hashlib.sha256(read_image(fname)).hexdigest()
        actual = (
            row["original_filename"],
            row["blind_id"],
            row["batch"],
            int(bool(row["requires_double_annotation"])),
            int(bool(row["is_anchor"])),
            int(row["target_raters"]),
            str(row["license_info"] or ""),
            row["sha256"],
        )
        expected = (
            fname,
            str(item["blind_id"]),
            int(item.get("batch", 1)),
            exp_dbl,
            exp_anchor,
            exp_target,
            str(item.get("license_info") or "")[:240],
            raw_sha,
        )
        if (
            actual != expected
            or not math.isclose(
                float(row["priority"]), float(item.get("priority", 0.0)), abs_tol=1e-6
            )
            or (item.get("sha256") and row["sha256"] != item["sha256"])
            or (row["media_sha256"] or row["sha256"])
            != hashlib.sha256(stored.read_bytes()).hexdigest()
        ):
            raise ValueError(f"Existing campaign differs at {fname}")


def _copy_exemplars(exemplars_src: Path | None, exemplars_dst: Path) -> None:
    if exemplars_src is None or not exemplars_src.is_dir():
        return
    exemplars_dst.mkdir(parents=True, exist_ok=True)
    for src_file in exemplars_src.iterdir():
        dst = exemplars_dst / src_file.name
        if not src_file.is_file() or dst.exists():
            continue
        try:
            os.link(src_file, dst)
        except OSError:
            shutil.copy2(src_file, dst)


def _load_taxonomy(taxonomy_file: str | None, allow_legacy: bool) -> dict[str, Any]:
    raw_tax = (
        json.loads(Path(taxonomy_file).expanduser().resolve().read_text("utf-8"))
        if taxonomy_file
        else load_default_taxonomy()
    )
    taxonomy = validate_taxonomy_structure(raw_tax)
    tax_ver = str(taxonomy.get("version") or "")
    if not allow_legacy and not tax_ver.startswith("3.2.4"):
        raise SystemExit(
            f"Refusing to seed unexpected taxonomy version '{tax_ver}'. "
            "Pass --allow-legacy-taxonomy to override intentionally."
        )
    return taxonomy


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed an existing blind annotation package (ZIP or directory) into SQLite."
    )
    src = parser.add_mutually_exclusive_group(required=True)
    src.add_argument("--pkg-zip", help="Path to blind campaign ZIP archive")
    src.add_argument("--pkg-dir", help="Path to extracted package directory")
    add = parser.add_argument
    add("--expected-count", type=int, help="Require exact row count")
    add("--data-dir", default=None, help="Override LABELER_DATA_DIR")
    add("--campaign-id", default="ruralsense-chunk1-v324")
    add("--campaign-name", default="RuralSense Europe Chunk 1 (v3.2.4)")
    add(
        "--description",
        default="Stratified Continental Europe blind rural benchmark (v3.2.4)",
    )
    add("--taxonomy-file", default=None, help="Explicit taxonomy JSON")
    add("--batch-size", type=int, default=50)
    add("--lease-ttl-hours", type=int, default=72)
    add(
        "--allow-overlap", action="store_true", help="Allow extra overlap across raters"
    )
    add(
        "--allow-no-manifest",
        action="store_true",
        help="Allow flat image-only packages",
    )
    add(
        "--allow-legacy-taxonomy", action="store_true", help="Allow non-3.2.4* taxonomy"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if not CAMPAIGN_ID_RE.fullmatch(args.campaign_id):
        raise SystemExit(
            f"Invalid --campaign-id '{args.campaign_id}': must match {CAMPAIGN_ID_RE.pattern}"
        )
    pkg_zip = Path(args.pkg_zip).expanduser().resolve() if args.pkg_zip else None
    pkg_dir = Path(args.pkg_dir).expanduser().resolve() if args.pkg_dir else None
    if pkg_dir is not None and pkg_dir.is_file() and pkg_dir.suffix.lower() == ".zip":
        pkg_zip, pkg_dir = pkg_dir, None

    settings = Settings.from_env(Path(args.data_dir) if args.data_dir else None)
    db = Database(
        db_path=settings.db_path,
        journal_path=settings.journal_path,
        backups_dir=settings.backups_dir,
        backup_every_n_saves=settings.backup_every_n_saves,
        max_backups=settings.max_backups,
    )
    manifest, read_image, exemplars_src = _load_package_source(
        pkg_zip, pkg_dir, allow_no_manifest=args.allow_no_manifest
    )
    try:
        taxonomy = _load_taxonomy(args.taxonomy_file, args.allow_legacy_taxonomy)
        campaign_root = settings.campaigns_dir / args.campaign_id
        if campaign_root.is_symlink():
            raise ValueError("Refusing to seed a symlinked directory")
        dest_images_dir = (campaign_root / "images").resolve()
        validate_manifest(manifest, read_image, args.campaign_id)
        if args.expected_count is not None and args.expected_count != len(manifest):
            raise ValueError(
                f"Expected {args.expected_count} images, found {len(manifest)} in manifest"
            )
        if db.get_campaign(args.campaign_id):
            verify_existing(
                db,
                args.campaign_id,
                manifest,
                read_image,
                taxonomy,
                dest_images_dir,
                allow_overlap=args.allow_overlap,
            )
            _copy_exemplars(exemplars_src, settings.exemplars_dir)
            print(f"Verified existing campaign with {len(manifest)} images.")
            return
        campaign_root.mkdir(exist_ok=False)
        try:
            dest_images_dir.mkdir()
            records = _collect_image_records(
                manifest, read_image, dest_images_dir, args.campaign_id
            )
            if not records:
                raise SystemExit("No valid images found in package; aborting seed.")
            db.create_campaign(
                args.campaign_id,
                args.campaign_name,
                args.description,
                taxonomy,
                records,
                default_batch_size=args.batch_size,
                lease_ttl_hours=args.lease_ttl_hours,
                allow_overlap=args.allow_overlap,
            )
        except BaseException:
            if db.get_campaign(args.campaign_id) is None:
                shutil.rmtree(campaign_root)
            raise
        _copy_exemplars(exemplars_src, settings.exemplars_dir)
        sys.stdout.write(
            f"Seeded campaign '{args.campaign_id}' with {len(records):,} images into {settings.data_dir}\n"
        )
    finally:
        if (zf := getattr(read_image, "_zf", None)) is not None:
            zf.close()


if __name__ == "__main__":
    main()
