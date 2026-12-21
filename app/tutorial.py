"""Read-only tutorial dataset loader and media resolution."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.config import PACKAGE_DIR

TUTORIAL_DIR = PACKAGE_DIR / "defaults" / "tutorial"
TUTORIAL_MANIFEST_PATH = TUTORIAL_DIR / "tutorial_20.json"
TUTORIAL_IMAGES_DIR = TUTORIAL_DIR / "images"
DEFAULT_EXEMPLARS_DIR = PACKAGE_DIR / "defaults" / "exemplars"
TUTORIAL_FNAME_RE = re.compile(r"^TUT_\d{2}\.jpg$")


@lru_cache(maxsize=1)
def load_tutorial_manifest() -> dict[str, Any]:
    if not TUTORIAL_MANIFEST_PATH.is_file():
        return {"version": "", "items": []}
    manifest = json.loads(TUTORIAL_MANIFEST_PATH.read_text(encoding="utf-8"))
    for item in manifest["items"]:
        answer = item["annotation"]
        answer["dominant_tie"] = len(answer["labels"]) > 1 and not answer.get(
            "dominant_code"
        )
    return manifest


def _manifest_is_current(manifest_path: Path) -> bool:
    if not manifest_path.is_file():
        return False
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        stage0 = data.get("_stage0") if isinstance(data, dict) else None
        if (
            not isinstance(data, dict)
            or not data.get("_subtypes")
            or not isinstance(stage0, dict)
            or len(stage0) < 12
            or not all(isinstance(v, list) and len(v) >= 3 for v in stage0.values())
        ):
            return False
        sample_name = (stage0.get("PG_NON_PHOTO_GRAPHIC") or [{}])[0].get("filename")
        return bool(sample_name and (manifest_path.parent / sample_name).is_file())
    except Exception:
        return False


def resolve_exemplars_dir(configured_dir: Path) -> Path:
    cfg_manifest = configured_dir / "manifest.json"
    default_manifest = DEFAULT_EXEMPLARS_DIR / "manifest.json"
    if _manifest_is_current(cfg_manifest):
        return configured_dir
    if default_manifest.is_file():
        return DEFAULT_EXEMPLARS_DIR
    return configured_dir
