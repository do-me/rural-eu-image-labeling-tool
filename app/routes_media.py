"""Protected campaign photographs and public tutorial examples."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from app.config import Settings
from app.db import Database
from app.participants import Participants
from app.recovery import verified_photo, verify_photo_cached
from app.taxonomy import (
    blind_taxonomy_for_rater,
    extract_taxonomy_rules,
    load_default_taxonomy,
    serialize_taxonomy_rules,
)
from app.tutorial import (
    TUTORIAL_FNAME_RE,
    TUTORIAL_IMAGES_DIR,
    load_tutorial_manifest,
    resolve_exemplars_dir,
)
from app.uploads import normalize_photo

logger = logging.getLogger(__name__)
EXEMPLAR_FNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}\.(jpg|jpeg|png|webp)$")
CAMPAIGN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


def load_exemplars_manifest(exemplars_dir: Path) -> dict[str, Any]:
    resolved = resolve_exemplars_dir(exemplars_dir)
    manifest_path = resolved / "manifest.json"
    if not manifest_path.is_file():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        logger.warning(
            "Failed to parse exemplar manifest at %s", manifest_path, exc_info=True
        )
        return {}


def register_media_routes(
    router: APIRouter, cfg: Settings, db: Database, auth: Participants
):
    @router.get("/api/campaigns/{campaign_id}/images/{image_id}")
    def serve_campaign_image(
        campaign_id: str, image_id: str, request: Request
    ) -> Response:
        if not CAMPAIGN_ID_RE.match(campaign_id):
            raise HTTPException(status_code=400, detail="Invalid campaign id.")
        sid = auth.require(request)
        with db.read_conn() as conn:
            rec = conn.execute(
                "SELECT ci.campaign_id,ci.sha256,ci.stored_relpath,ci.media_sha256,c.is_active FROM campaign_images ci "
                "JOIN campaigns c ON c.id=ci.campaign_id JOIN session_assignments sa ON sa.image_id=ci.id "
                "WHERE c.id=? AND ci.public_id=? AND sa.session_id=? AND sa.status!='released'",
                (campaign_id, image_id, sid),
            ).fetchone()
        if rec is None:
            raise HTTPException(status_code=404, detail="Image not found.")
        if not rec["is_active"]:
            raise HTTPException(status_code=403, detail="This campaign is archived.")
        base_dir = (cfg.campaigns_dir / campaign_id / "images").resolve()
        target = (base_dir / rec["stored_relpath"]).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise HTTPException(status_code=404, detail="Image file missing on disk.")
        if not rec["media_sha256"]:
            try:
                content = verified_photo(cfg.campaigns_dir, rec)
            except OSError as exc:
                raise HTTPException(503, "Photo integrity check failed.") from exc
            try:
                content, _, _ = normalize_photo(content)
            except ValueError as exc:
                raise HTTPException(422, "Image failed validation.") from exc
            return Response(
                content,
                media_type="image/png",
                headers={"Cache-Control": "private, no-store"},
            )
        try:
            verify_photo_cached(cfg.campaigns_dir, rec, db.photos, db._state_lock)
        except OSError as exc:
            raise HTTPException(503, "Photo integrity check failed.") from exc
        return FileResponse(
            target,
            media_type="image/png",
            headers={"Cache-Control": "private, no-store"},
        )

    @router.get("/exemplars/{filename}")
    def serve_exemplar(filename: str) -> FileResponse:
        if not EXEMPLAR_FNAME_RE.match(filename):
            raise HTTPException(status_code=400, detail="Invalid exemplar filename.")
        base_dir = resolve_exemplars_dir(cfg.exemplars_dir).resolve()
        target = (base_dir / filename).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise HTTPException(status_code=404, detail="Exemplar not found.")
        return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})

    @router.get("/api/tutorial")
    def get_tutorial() -> dict[str, Any]:
        taxonomy = load_default_taxonomy()
        rules = extract_taxonomy_rules(taxonomy)
        manifest = load_tutorial_manifest()
        return {
            "mode": "tutorial",
            "taxonomy": blind_taxonomy_for_rater(taxonomy),
            "taxonomy_rules": serialize_taxonomy_rules(rules),
            "exemplars": load_exemplars_manifest(cfg.exemplars_dir),
            "items": manifest.get("items") or [],
        }

    @router.get("/api/tutorial/images/{filename}")
    def serve_tutorial_image(filename: str) -> FileResponse:
        if not TUTORIAL_FNAME_RE.match(filename):
            raise HTTPException(status_code=400, detail="Invalid tutorial filename.")
        base_dir = TUTORIAL_IMAGES_DIR.resolve()
        target = (base_dir / filename).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise HTTPException(status_code=404, detail="Tutorial image not found.")
        return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})
