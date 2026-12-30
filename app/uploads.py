"""Streaming, bounded multi-file and ZIP campaign image ingestion with Pillow verification."""

from __future__ import annotations

import hashlib
import io
import os
import re
import secrets
import shutil
import tempfile
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from PIL import Image, ImageCms, ImageOps
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.upload_manifest import apply_zip_manifest, parse_zip_manifest_bytes

Image.MAX_IMAGE_PIXELS = 40_000_000

ALLOWED_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
SLUG_RE = re.compile(r"[^a-z0-9]+")
SAFE_FILENAME_RE = re.compile(r"[^\w .()-]+", re.UNICODE)
FORMAT_TO_EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
MAX_DIMENSION = 12_000


@dataclass
class UploadBatchState:
    campaign_id: str
    images_dir: Path
    batch_size: int
    records: list[dict[str, Any]] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def make_campaign_id(name: str) -> str:
    slug = SLUG_RE.sub("-", name.strip().lower()).strip("-")[:40] or "campaign"
    return f"{slug}-{secrets.token_hex(3)}"


def sanitize_original_filename(raw_name: str) -> str:
    leaf = unicodedata.normalize("NFC", Path(raw_name.replace("\\", "/")).name)
    parsed = Path(leaf)
    ext = (
        parsed.suffix.lower()
        if parsed.suffix.lower() in ALLOWED_IMAGE_EXTENSIONS
        else ""
    )
    stem = parsed.stem if ext else leaf
    clean_stem = " ".join(SAFE_FILENAME_RE.sub("_", stem).split()).strip("._ ")
    if not clean_stem:
        clean_stem = "image"
    max_stem = max(1, 120 - len(ext))
    return f"{clean_stem[:max_stem]}{ext or '.jpg'}"


def _display_pixels(source):
    profile = source.info.get("icc_profile")
    if source.mode == "I;16":
        if profile or source.has_transparency_data:
            raise ValueError(
                "Convert profiled or transparent 16-bit grayscale to sRGB before uploading."
            )
        return source.copy()
    mode = "RGBA" if source.has_transparency_data else "RGB"
    if not profile:
        return source.convert(mode)
    try:
        embedded = ImageCms.ImageCmsProfile(io.BytesIO(profile))
        if source.mode == "P":
            source = source.convert(mode)
        return ImageCms.profileToProfile(
            source, embedded, ImageCms.createProfile("sRGB"), outputMode=mode
        )
    except (ImageCms.PyCMSError, OSError, ValueError) as exc:
        raise ValueError("Could not convert embedded color profile to sRGB.") from exc


def normalize_photo(raw_bytes: bytes) -> tuple[bytes, int, int]:
    """Decode bounded stills, orient pixels and write a lossless, metadata-free copy."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            if probe.format not in FORMAT_TO_EXT:
                raise ValueError(f"Unsupported image format: {probe.format}")
            width, height = probe.size
            if (
                min(width, height) < 16
                or max(width, height) > MAX_DIMENSION
                or width * height > Image.MAX_IMAGE_PIXELS
            ):
                raise ValueError(f"Image dimensions out of bounds: {width}x{height}")
            probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as source:
            if getattr(source, "n_frames", 1) != 1:
                raise ValueError("Use a still photo.")
            source.load()
            ImageOps.exif_transpose(source, in_place=True)
            with _display_pixels(source) as pixels:
                pixels.info.clear()
                out = io.BytesIO()
                pixels.save(out, format="PNG", compress_level=1)
                return out.getvalue(), pixels.width, pixels.height
    except ValueError:
        raise
    except (OSError, SyntaxError, RuntimeError, Image.DecompressionBombError) as exc:
        raise ValueError(f"Image decoding failed ({type(exc).__name__}).") from exc


async def _spool_upload_to_disk(upload: UploadFile, dest: Path, max_bytes: int) -> int:
    total = 0
    with open(dest, "wb") as out_fh:
        while True:
            chunk = await upload.read(256 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                limit_mb = max(1, max_bytes // (1024 * 1024))
                raise ValueError(
                    f"File '{upload.filename}' exceeds size limit ({limit_mb} MB)."
                )
            out_fh.write(chunk)
    return total


def _write_verified_image(ctx: UploadBatchState, orig_name: str, data: bytes) -> None:
    try:
        content, width, height = normalize_photo(data)
    except ValueError as err:
        raise ValueError(f"{orig_name}: {err}") from err

    clean_name = sanitize_original_filename(orig_name)
    seq = len(ctx.records) + 1
    blind_id = secrets.token_hex(12)
    stored_name = f"{seq:05d}_{secrets.token_hex(4)}.png"
    tmp_path = ctx.images_dir / f".{stored_name}.tmp"
    with tmp_path.open("xb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())
    tmp_path.replace(ctx.images_dir / stored_name)

    ctx.records.append(
        {
            "id": f"{ctx.campaign_id}__{seq:05d}",
            "seq": seq,
            "blind_id": blind_id,
            "original_filename": clean_name,
            "stored_relpath": stored_name,
            "batch": ((seq - 1) // max(1, ctx.batch_size)) + 1,
            "requires_double_annotation": False,
            "sha256": hashlib.sha256(data).hexdigest(),
            "media_sha256": hashlib.sha256(content).hexdigest(),
            "width": width,
            "height": height,
        }
    )


def _ingest_zip_file(
    tmp_path: Path,
    ctx: UploadBatchState,
    settings: Settings,
    cumulative_bytes: int,
) -> tuple[int, bool]:
    max_zip_entries = settings.max_upload_files * 5
    manifest_map: dict[str, dict[str, Any]] = {}
    start_count = len(ctx.records)
    try:
        with zipfile.ZipFile(tmp_path) as zf:
            entries = zf.infolist()
            if len(entries) > max_zip_entries:
                raise ValueError("ZIP archive contains too many entries.")
            entries.sort(key=lambda info: info.filename.casefold())
            for info in entries:
                if info.is_dir():
                    continue
                norm = info.filename.replace("\\", "/")
                if norm.startswith("/") or ".." in Path(norm).parts:
                    raise ValueError(f"Unsafe path in ZIP archive: {info.filename}")
                if "__MACOSX/" in norm or Path(norm).name.startswith("."):
                    continue
                leaf_lower = Path(norm).name.lower()
                if leaf_lower in (
                    "manifest.csv",
                    "manifest.json",
                    "blind_annotation_manifest.json",
                ):
                    if info.file_size > 16 * 1024 * 1024:
                        raise ValueError("ZIP manifest exceeds 16 MB limit.")
                    with zf.open(info, "r") as zfh:
                        raw_manifest = zfh.read(16 * 1024 * 1024 + 1)
                    if len(raw_manifest) > 16 * 1024 * 1024:
                        raise ValueError("ZIP manifest exceeds 16 MB limit.")
                    manifest_map.update(
                        parse_zip_manifest_bytes(
                            leaf_lower, raw_manifest, sanitize_original_filename
                        )
                    )
                    continue
                if Path(norm).suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS:
                    ctx.skipped.append(f"{norm}: unsupported extension")
                    continue
                if len(ctx.records) >= settings.max_upload_files:
                    raise ValueError(
                        f"ZIP exceeds maximum image limit ({settings.max_upload_files:,})."
                    )
                if info.file_size > settings.max_upload_image_bytes:
                    raise ValueError(
                        f"Image '{info.filename}' exceeds max single-image size."
                    )
                with zf.open(info, "r") as zfh:
                    data = zfh.read(settings.max_upload_image_bytes + 1)
                if len(data) > settings.max_upload_image_bytes:
                    raise ValueError(
                        f"Image '{info.filename}' exceeds max single-image size."
                    )
                cumulative_bytes += len(data)
                if cumulative_bytes > settings.max_upload_zip_bytes:
                    raise ValueError(
                        "Total decompressed image size exceeds upload cap."
                    )
                _write_verified_image(ctx, Path(norm).name, data)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, zlib.error) as exc:
        raise ValueError(
            "Uploaded ZIP archive is invalid, encrypted, or uses an unsupported codec."
        ) from exc
    apply_zip_manifest(
        ctx.records[start_count:],
        manifest_map,
        existing_blinds={rec["blind_id"] for rec in ctx.records[:start_count]},
    )
    has_explicit_irr = any(
        ("requires_double_annotation" in spec)
        or ("target_raters" in spec)
        or ("is_anchor" in spec)
        for spec in manifest_map.values()
    )
    return cumulative_bytes, has_explicit_irr


def _mark_irr_anchors(records: list[dict[str, Any]], irr_count: int) -> None:
    """Evenly flag irr_count non-anchor images across the campaign for independent double-coding."""
    eligible = [r for r in records if not r.get("is_anchor")]
    total = len(eligible)
    count = min(max(0, int(irr_count)), total)
    if count <= 0:
        return
    for k in range(count):
        idx = int((k * total) / count)
        eligible[idx]["requires_double_annotation"] = True
        eligible[idx]["target_raters"] = max(
            2, int(eligible[idx].get("target_raters") or 1)
        )


def _process_spooled_uploads_sync(
    spooled: list[tuple[str, Path, bool]],
    settings: Settings,
    campaign_id: str,
    batch_size: int,
    irr_count: int,
    skipped: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    campaign_root = settings.campaigns_dir / campaign_id
    images_dir = campaign_root / "images"
    try:
        campaign_root.mkdir(exist_ok=False)
    except FileExistsError as exc:
        raise ValueError(
            "Campaign directory already exists. Retry with a new ID."
        ) from exc
    ctx = UploadBatchState(
        campaign_id=campaign_id,
        images_dir=images_dir,
        batch_size=batch_size,
        skipped=skipped,
    )
    cumulative_bytes = 0
    has_manifest_irr = False

    try:
        images_dir.mkdir()
        for orig_name, tmp_path, is_zip in sorted(
            spooled, key=lambda x: x[0].casefold()
        ):
            if is_zip:
                cumulative_bytes, zip_has_irr = _ingest_zip_file(
                    tmp_path, ctx, settings, cumulative_bytes
                )
                has_manifest_irr = has_manifest_irr or zip_has_irr
                continue
            if len(ctx.records) >= settings.max_upload_files:
                raise ValueError(
                    f"Upload exceeds maximum image limit ({settings.max_upload_files:,})."
                )
            data = tmp_path.read_bytes()
            cumulative_bytes += len(data)
            if cumulative_bytes > settings.max_upload_zip_bytes:
                raise ValueError(
                    "Total uploaded image size exceeds campaign upload cap."
                )
            _write_verified_image(ctx, orig_name, data)

        if not ctx.records:
            raise ValueError("All uploaded files failed image validation.")
        if not has_manifest_irr:
            _mark_irr_anchors(ctx.records, irr_count)
    except Exception:
        shutil.rmtree(campaign_root, ignore_errors=True)
        raise

    return ctx.records, ctx.skipped


async def ingest_campaign_uploads(
    settings: Settings,
    campaign_id: str,
    files: list[UploadFile],
    batch_size: int = 200,
    irr_count: int = 0,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Spool uploads to temp storage, then validate and persist in a worker thread."""
    if not files:
        raise ValueError("Upload at least one image file or ZIP archive.")

    settings.tmp_dir.mkdir(parents=True, exist_ok=True)
    spool_dir = Path(tempfile.mkdtemp(prefix="rl_upload_", dir=settings.tmp_dir))
    spooled: list[tuple[str, Path, bool]] = []
    skipped: list[str] = []
    total_spooled = 0

    try:
        for idx, up in enumerate(files):
            try:
                fname = up.filename or ""
                ext = Path(fname).suffix.lower()
                if ext == ".zip":
                    dest = spool_dir / f"up_{idx:05d}.zip"
                    nbytes = await _spool_upload_to_disk(
                        up, dest, settings.max_upload_zip_bytes
                    )
                    total_spooled += nbytes
                    if total_spooled > settings.max_upload_zip_bytes:
                        raise ValueError(
                            "Total upload size exceeds campaign upload cap."
                        )
                    spooled.append((fname, dest, True))
                elif ext in ALLOWED_IMAGE_EXTENSIONS:
                    if len(spooled) >= settings.max_upload_files:
                        raise ValueError(
                            f"Upload exceeds maximum image limit ({settings.max_upload_files:,})."
                        )
                    dest = spool_dir / f"up_{idx:05d}{ext}"
                    nbytes = await _spool_upload_to_disk(
                        up, dest, settings.max_upload_image_bytes
                    )
                    total_spooled += nbytes
                    if total_spooled > settings.max_upload_zip_bytes:
                        raise ValueError(
                            "Total upload size exceeds campaign upload cap."
                        )
                    spooled.append((fname, dest, False))
                else:
                    skipped.append(f"{fname or 'unnamed'}: unsupported extension")
            finally:
                await up.close()

        if not spooled:
            raise ValueError("No valid JPG, PNG, or WEBP images found in upload.")

        return await run_in_threadpool(
            _process_spooled_uploads_sync,
            spooled,
            settings,
            campaign_id,
            batch_size,
            irr_count,
            skipped,
        )
    finally:
        for up in files:
            try:
                await up.close()
            except Exception:
                pass
        shutil.rmtree(spool_dir, ignore_errors=True)
