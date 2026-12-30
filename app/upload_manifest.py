"""Optional manifest.csv / manifest.json parsing for campaign ZIP uploads."""

from __future__ import annotations

import csv
import io
import json
import math
from pathlib import Path
from typing import Any


def _parse_bool_flag(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in ("1", "true", "yes", "y")


def parse_zip_manifest_bytes(
    name: str, data: bytes, sanitize_filename
) -> dict[str, dict[str, Any]]:
    """Parse optional manifest.csv or manifest.json bundled inside a campaign ZIP."""
    text = data.decode("utf-8-sig")
    if name.lower().endswith(".json"):
        parsed = json.loads(text)
        rows = parsed.get("images") if isinstance(parsed, dict) else parsed
        if not isinstance(rows, list):
            raise ValueError("ZIP manifest.json must be a JSON list of image records.")
    else:
        rows = list(csv.DictReader(io.StringIO(text)))
    by_name: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw_fn = str(row.get("filename") or row.get("original_filename") or "").strip()
        if not raw_fn:
            continue
        clean_fn = sanitize_filename(raw_fn)
        spec: dict[str, Any] = {}
        if row.get("blind_id"):
            bid = str(row["blind_id"]).strip()
            if len(bid) <= 128:
                spec["blind_id"] = bid
        if row.get("priority") not in (None, ""):
            prio = float(row["priority"])
            if not math.isfinite(prio):
                raise ValueError(f"Non-finite priority for {raw_fn} in ZIP manifest.")
            spec["priority"] = max(-1_000_000.0, min(1_000_000.0, prio))
        if row.get("requires_double_annotation") not in (None, ""):
            spec["requires_double_annotation"] = _parse_bool_flag(
                row["requires_double_annotation"]
            )
        if row.get("is_anchor") not in (None, ""):
            spec["is_anchor"] = _parse_bool_flag(row["is_anchor"])
        if row.get("target_raters") not in (None, ""):
            spec["target_raters"] = max(1, min(100, int(row["target_raters"])))
        if row.get("batch") not in (None, ""):
            spec["batch"] = min(2_147_483_647, max(1, int(row["batch"])))
        if row.get("license_info") not in (None, ""):
            spec["license_info"] = str(row["license_info"]).strip()[:240]
        by_name[Path(raw_fn).name] = spec
        by_name[clean_fn] = spec
    return by_name


def apply_zip_manifest(
    records: list[dict[str, Any]],
    manifest_map: dict[str, dict[str, Any]],
    existing_blinds: set[str] | None = None,
) -> None:
    if not manifest_map:
        return
    used_blinds: set[str] = set(existing_blinds or ()) | {
        rec["blind_id"]
        for rec in records
        if not manifest_map.get(rec["original_filename"])
    }
    for rec in records:
        spec = manifest_map.get(rec["original_filename"])
        if not spec:
            continue
        if "blind_id" in spec:
            bid = spec["blind_id"]
            if bid in used_blinds:
                raise ValueError(f"Duplicate blind_id '{bid}' in ZIP manifest.")
            rec["blind_id"] = bid
        elif rec["blind_id"] in used_blinds:
            raise ValueError(
                f"Manifest blind_id collides with default blind_id '{rec['blind_id']}'."
            )
        used_blinds.add(rec["blind_id"])
        for field in (
            "priority",
            "requires_double_annotation",
            "is_anchor",
            "target_raters",
            "batch",
            "license_info",
        ):
            if field in spec:
                rec[field] = spec[field]
        is_anchor = bool(rec.get("is_anchor"))
        raw_target = int(rec.get("target_raters") or 1)
        if is_anchor:
            rec["requires_double_annotation"] = False
            rec["target_raters"] = max(1, raw_target)
        else:
            req_dbl = bool(rec.get("requires_double_annotation")) or raw_target >= 2
            rec["requires_double_annotation"] = req_dbl
            rec["target_raters"] = max(2 if req_dbl else 1, raw_target)


def _default_seed_spec(
    fname: str, base: dict[str, Any] | None = None
) -> dict[str, Any]:
    spec = {
        "blind_id": Path(fname).stem,
        "batch": 1,
        "requires_double_annotation": False,
        "is_anchor": False,
        "priority": 0.0,
        "license_info": "",
        **(base or {}),
        "filename": fname,
    }
    spec.setdefault("target_raters", 2 if spec["requires_double_annotation"] else 1)
    return spec


def manifest_rows_from_csv_bytes(
    data: bytes, sanitize_filename
) -> list[dict[str, Any]]:
    parsed = parse_zip_manifest_bytes("manifest.csv", data, sanitize_filename)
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
        base = parsed.get(fname) or parsed.get(sanitize_filename(raw_fn))
        ordered_rows.append(_default_seed_spec(fname, base))
    return ordered_rows


def manifest_rows_from_filenames(
    raw_paths: list[str], allowed_extensions: frozenset[str]
) -> list[dict[str, Any]]:
    by_name: dict[str, str] = {}
    for raw in raw_paths:
        if any(p == "__MACOSX" or p.startswith(".") for p in Path(raw).parts):
            continue
        fname = Path(raw).name
        if Path(fname).suffix.lower() not in allowed_extensions:
            continue
        if fname in by_name:
            raise ValueError(f"Duplicate image filename in package: {fname}")
        by_name[fname] = raw
    if not by_name:
        raise ValueError("No supported image files found in package.")
    return [_default_seed_spec(fname) for fname in sorted(by_name)]
