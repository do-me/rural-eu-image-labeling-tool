"""Import an existing GRANULAR blind benchmark package (ZIP or directory) into data/."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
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
from app.upload_manifest import parse_zip_manifest_bytes
from app.uploads import normalize_photo, sanitize_original_filename


def link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        return
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def _rows_from_csv_bytes(data: bytes) -> list[dict[str, Any]]:
    parsed = parse_zip_manifest_bytes("manifest.csv", data, sanitize_original_filename)
    ordered_rows: list[dict[str, Any]] = []
    seen_files: set[str] = set()
    for raw_row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        raw_fn = str(
            raw_row.get("filename") or raw_row.get("original_filename") or ""
        ).strip()
        if not raw_fn:
            continue
        fname = Path(raw_fn).name
        if fname in seen_files:
            raise ValueError(f"Duplicate manifest filename: {fname}")
        seen_files.add(fname)
        spec = dict(
            parsed.get(fname) or parsed.get(sanitize_original_filename(raw_fn)) or {}
        )
        spec["filename"] = fname
        spec.setdefault("blind_id", Path(fname).stem)
        spec.setdefault("batch", 1)
        spec.setdefault("requires_double_annotation", False)
        spec.setdefault("is_anchor", False)
        spec.setdefault(
            "target_raters",
            2 if spec["requires_double_annotation"] else 1,
        )
        spec.setdefault("priority", 0.0)
        spec.setdefault("license_info", "")
        ordered_rows.append(spec)
    return ordered_rows


def _load_package_source(
    pkg_zip: Path | None, pkg_dir: Path | None
) -> tuple[list[dict[str, Any]], Callable[[str], bytes], Path | None]:
    """Load manifest rows + image byte reader from a ZIP archive or directory."""
    if pkg_zip is not None:
        zf = zipfile.ZipFile(pkg_zip, "r")
        names = {Path(n).name: n for n in zf.namelist() if not n.endswith("/")}
        if "manifest.csv" in names:
            manifest = _rows_from_csv_bytes(zf.read(names["manifest.csv"]))
        elif "manifest.json" in names:
            raw_json = json.loads(zf.read(names["manifest.json"]).decode("utf-8-sig"))
            manifest = (
                raw_json.get("images") if isinstance(raw_json, dict) else raw_json
            )
        elif "blind_annotation_manifest.json" in names:
            manifest = json.loads(
                zf.read(names["blind_annotation_manifest.json"]).decode("utf-8-sig")
            )
        else:
            zf.close()
            raise ValueError(
                f"No manifest.csv, manifest.json, or blind_annotation_manifest.json in {pkg_zip}"
            )

        def _read_zip_image(fname: str) -> bytes:
            member = names.get(fname)
            if member is None:
                raise ValueError(f"Missing image in ZIP archive: {fname}")
            return zf.read(member)

        _read_zip_image._zf = zf  # type: ignore[attr-defined]
        return manifest, _read_zip_image, None

    assert pkg_dir is not None
    if (pkg_dir / "blind_annotation_manifest.json").is_file():
        manifest = json.loads(
            (pkg_dir / "blind_annotation_manifest.json").read_text(encoding="utf-8")
        )
        images_dir = (pkg_dir / "images_blind").resolve()
    elif (pkg_dir / "manifest.csv").is_file():
        manifest = _rows_from_csv_bytes((pkg_dir / "manifest.csv").read_bytes())
        images_dir = (
            (pkg_dir / "images_blind").resolve()
            if (pkg_dir / "images_blind").is_dir()
            else pkg_dir
        )
    elif (pkg_dir / "manifest.json").is_file():
        raw_json = json.loads((pkg_dir / "manifest.json").read_text(encoding="utf-8"))
        manifest = raw_json.get("images") if isinstance(raw_json, dict) else raw_json
        images_dir = (
            (pkg_dir / "images_blind").resolve()
            if (pkg_dir / "images_blind").is_dir()
            else pkg_dir
        )
    else:
        raise FileNotFoundError(
            f"No manifest.csv, manifest.json, or blind_annotation_manifest.json in {pkg_dir}"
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
        fname = entry["filename"]
        blind_id = entry["blind_id"]
        priority = float(entry.get("priority", 0.0))
        target_raters = entry.get(
            "target_raters",
            2 if entry.get("requires_double_annotation", False) else 1,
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
) -> None:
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
        fname = item["filename"]
        stored = dest / row["stored_relpath"]
        exp_dbl, exp_anchor, exp_target = _normalize_image_flags(item)
        exp_prio = float(item.get("priority", 0.0))
        exp_lic = str(item.get("license_info") or "")[:240]
        raw_sha = hashlib.sha256(read_image(fname)).hexdigest()
        if (
            row["original_filename"] != fname
            or row["blind_id"] != str(item["blind_id"])
            or row["batch"] != int(item.get("batch", 1))
            or int(bool(row["requires_double_annotation"])) != exp_dbl
            or int(bool(row["is_anchor"])) != exp_anchor
            or int(row["target_raters"]) != exp_target
            or not math.isclose(
                float(row["priority"]), exp_prio, rel_tol=0.0, abs_tol=1e-6
            )
            or str(row["license_info"] or "") != exp_lic
            or row["sha256"] != raw_sha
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
        if src_file.is_file():
            link_or_copy(src_file, exemplars_dst / src_file.name)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Seed an existing blind annotation package (ZIP or directory) into SQLite."
    )
    src_group = parser.add_mutually_exclusive_group(required=True)
    src_group.add_argument(
        "--pkg-zip",
        help="Path to blind campaign ZIP archive (e.g. ruralsense_chunk1_2020_v324.zip)",
    )
    src_group.add_argument(
        "--pkg-dir",
        help="Path to extracted package directory (flat manifest.csv or legacy images_blind/)",
    )
    parser.add_argument(
        "--expected-count", type=int, help="Require exactly this many manifest rows"
    )
    parser.add_argument("--data-dir", default=None, help="Override LABELER_DATA_DIR")
    parser.add_argument("--campaign-id", default="ruralsense-chunk1-v324")
    parser.add_argument("--campaign-name", default="RuralSense Europe Chunk 1 (v3.2.4)")
    parser.add_argument(
        "--description",
        default="Stratified Continental Europe blind rural benchmark (v3.2.4)",
    )
    parser.add_argument(
        "--taxonomy-file",
        default=None,
        help="Optional explicit taxonomy JSON path (defaults to bundled v3.2.4 taxonomy)",
    )
    parser.add_argument("--batch-size", type=int, default=50)
    parser.add_argument("--lease-ttl-hours", type=int, default=72)
    parser.add_argument(
        "--allow-legacy-taxonomy",
        action="store_true",
        help="Allow seeding a taxonomy version other than 3.2.4*",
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
    manifest, read_image, exemplars_src = _load_package_source(pkg_zip, pkg_dir)
    try:
        if args.taxonomy_file:
            raw_tax = json.loads(
                Path(args.taxonomy_file)
                .expanduser()
                .resolve()
                .read_text(encoding="utf-8")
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
        validate_manifest(manifest, read_image, args.campaign_id)
        if args.expected_count is not None and args.expected_count != len(manifest):
            raise ValueError(
                f"Expected {args.expected_count} images, found {len(manifest)} in manifest"
            )
        if db.get_campaign(args.campaign_id):
            verify_existing(
                db, args.campaign_id, manifest, read_image, taxonomy, dest_images_dir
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
        zf = getattr(read_image, "_zf", None)
        if zf is not None:
            zf.close()


if __name__ == "__main__":
    main()
