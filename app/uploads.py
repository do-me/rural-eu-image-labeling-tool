"""Streaming, bounded multi-file and ZIP campaign image ingestion with Pillow verification."""

from __future__ import annotations

import hashlib
import io
import re
import secrets
import shutil
import tempfile
import zipfile
from pathlib import Path
from typing import Any

from fastapi import UploadFile
from PIL import Image
from starlette.concurrency import run_in_threadpool

from app.config import Settings

Image.MAX_IMAGE_PIXELS = 40_000_000

ALLOWED_IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
SLUG_RE = re.compile(r"[^a-z0-9]+")
SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
FORMAT_TO_EXT = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}
EXIF_ORIENTATION_TAG = 274
MAX_DIMENSION = 12_000


def make_campaign_id(name: str) -> str:
    slug = SLUG_RE.sub("-", name.strip().lower()).strip("-")[:40] or "campaign"
    return f"{slug}-{secrets.token_hex(3)}"


def sanitize_original_filename(raw_name: str) -> str:
    leaf = Path(raw_name.replace("\\", "/")).name
    leaf = SAFE_FILENAME_RE.sub("_", leaf).strip("._")
    if not leaf:
        leaf = "image.jpg"
    return leaf[:120]


def verify_image_bytes(raw_bytes: bytes) -> tuple[str, int, int]:
    """Validate format, dimensions, and bitstream without transposing full pixels in RAM."""
    try:
        with Image.open(io.BytesIO(raw_bytes)) as im:
            fmt = (im.format or "").upper()
            if fmt not in FORMAT_TO_EXT:
                raise ValueError(f"Unsupported image format: {fmt or 'unknown'}")
            width, height = im.size
            if (
                width < 16
                or height < 16
                or width > MAX_DIMENSION
                or height > MAX_DIMENSION
            ):
                raise ValueError(f"Image dimensions out of bounds: {width}x{height}")
            if width * height > Image.MAX_IMAGE_PIXELS:
                raise ValueError("Image pixel count exceeds safety limit.")
            exif = im.getexif()
            orientation = exif.get(EXIF_ORIENTATION_TAG, 1) if exif else 1
            if orientation in (5, 6, 7, 8):
                width, height = height, width
            im.verify()
        return FORMAT_TO_EXT[fmt], int(width), int(height)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            f"Corrupt or unreadable image file: {type(exc).__name__}"
        ) from exc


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


def _unique_blind_id(clean_name: str, fallback_idx: int, seen: set[str]) -> str:
    stem = Path(clean_name).stem or f"img_{fallback_idx:04d}"
    blind_id = stem[:80]
    suffix_n = 2
    while blind_id.casefold() in seen:
        blind_id = f"{stem[:72]}_{suffix_n}"
        suffix_n += 1
    seen.add(blind_id.casefold())
    return blind_id


def _write_verified_image(
    orig_name: str,
    data: bytes,
    images_dir: Path,
    campaign_id: str,
    batch_size: int,
    records: list[dict[str, Any]],
    seen_ids: set[str],
    skipped: list[str],
) -> None:
    try:
        norm_ext, width, height = verify_image_bytes(data)
    except ValueError as err:
        skipped.append(f"{orig_name}: {err}")
        return

    clean_name = sanitize_original_filename(orig_name)
    seq = len(records) + 1
    blind_id = _unique_blind_id(clean_name, seq, seen_ids)
    stored_name = f"{seq:05d}_{secrets.token_hex(4)}{norm_ext}"
    tmp_path = images_dir / f".{stored_name}.tmp"
    tmp_path.write_bytes(data)
    tmp_path.replace(images_dir / stored_name)

    records.append(
        {
            "id": f"{campaign_id}__{seq:05d}",
            "seq": seq,
            "blind_id": blind_id,
            "original_filename": clean_name,
            "stored_relpath": stored_name,
            "batch": ((seq - 1) // max(1, batch_size)) + 1,
            "requires_double_annotation": False,
            "sha256": hashlib.sha256(data).hexdigest(),
            "width": width,
            "height": height,
        }
    )


def _process_spooled_uploads_sync(
    spooled: list[tuple[str, Path, bool]],
    settings: Settings,
    campaign_id: str,
    batch_size: int,
    skipped: list[str],
) -> tuple[list[dict[str, Any]], list[str]]:
    campaign_root = settings.campaigns_dir / campaign_id
    images_dir = campaign_root / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    cumulative_bytes = 0
    max_zip_entries = settings.max_upload_files * 5

    try:
        for orig_name, tmp_path, is_zip in sorted(
            spooled, key=lambda x: x[0].casefold()
        ):
            if not is_zip:
                if len(records) >= settings.max_upload_files:
                    raise ValueError(
                        f"Upload exceeds maximum image limit ({settings.max_upload_files:,})."
                    )
                data = tmp_path.read_bytes()
                cumulative_bytes += len(data)
                if cumulative_bytes > settings.max_upload_zip_bytes:
                    raise ValueError(
                        "Total uploaded image size exceeds campaign upload cap."
                    )
                _write_verified_image(
                    orig_name,
                    data,
                    images_dir,
                    campaign_id,
                    batch_size,
                    records,
                    seen_ids,
                    skipped,
                )
                continue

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
                            raise ValueError(
                                f"Unsafe path in ZIP archive: {info.filename}"
                            )
                        if "__MACOSX/" in norm or Path(norm).name.startswith("."):
                            continue
                        if Path(norm).suffix.lower() not in ALLOWED_IMAGE_EXTENSIONS:
                            continue
                        if len(records) >= settings.max_upload_files:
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
                        _write_verified_image(
                            Path(norm).name,
                            data,
                            images_dir,
                            campaign_id,
                            batch_size,
                            records,
                            seen_ids,
                            skipped,
                        )
            except zipfile.BadZipFile as exc:
                raise ValueError("Uploaded ZIP archive is invalid or corrupt.") from exc

        if not records:
            raise ValueError("All uploaded files failed image validation.")
    except Exception:
        shutil.rmtree(campaign_root, ignore_errors=True)
        raise

    return records, skipped


async def ingest_campaign_uploads(
    settings: Settings,
    campaign_id: str,
    files: list[UploadFile],
    batch_size: int = 200,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Spool uploads to temp storage, then validate and persist in a worker thread."""
    if not files:
        raise ValueError("Upload at least one image file or ZIP archive.")

    spool_dir = Path(tempfile.mkdtemp(prefix="rl_upload_"))
    spooled: list[tuple[str, Path, bool]] = []
    skipped: list[str] = []
    total_spooled = 0

    try:
        for idx, up in enumerate(files):
            fname = up.filename or ""
            ext = Path(fname).suffix.lower()
            if ext == ".zip":
                dest = spool_dir / f"up_{idx:05d}.zip"
                nbytes = await _spool_upload_to_disk(
                    up, dest, settings.max_upload_zip_bytes
                )
                total_spooled += nbytes
                if total_spooled > settings.max_upload_zip_bytes:
                    raise ValueError("Total upload size exceeds campaign upload cap.")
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
                    raise ValueError("Total upload size exceeds campaign upload cap.")
                spooled.append((fname, dest, False))
            else:
                skipped.append(f"{fname or 'unnamed'}: unsupported extension")

        if not spooled:
            raise ValueError("No valid JPG, PNG, or WEBP images found in upload.")

        return await run_in_threadpool(
            _process_spooled_uploads_sync,
            spooled,
            settings,
            campaign_id,
            batch_size,
            skipped,
        )
    finally:
        shutil.rmtree(spool_dir, ignore_errors=True)
