"""Public labeler session, workspace, annotation, and media serving routes."""

from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.config import Settings
from app.db import CampaignInactiveError, Database, RequestIdConflictError
from app.taxonomy import extract_taxonomy_rules, validate_annotation_payload

logger = logging.getLogger(__name__)
EXEMPLAR_FNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}\.(jpg|jpeg|png|webp)$")
CAMPAIGN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")


class SessionLookupRequest(BaseModel):
    campaign_id: str = Field(..., min_length=1, max_length=64)
    labeler_name: str = Field(..., min_length=1, max_length=64)


class SessionStartRequest(BaseModel):
    campaign_id: str = Field(..., min_length=1, max_length=64)
    labeler_name: str = Field(..., min_length=1, max_length=64)
    mode: str = Field("continue", pattern="^(continue|fresh)$")
    session_id: str | None = Field(default=None, max_length=64)


class AnnotationSaveRequest(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=64)
    image_id: str = Field(..., min_length=1, max_length=128)
    client_request_id: str | None = Field(default=None, max_length=128)
    stage0_usability: str = Field(..., min_length=1, max_length=64)
    stage0_viewpoint: str | None = Field(default=None, max_length=64)
    labels: dict[str, Any] = Field(default_factory=dict)
    dominant_code: str | None = Field(default=None, max_length=32)
    flagged_uncertain: bool = False
    notes: str = Field(default="", max_length=600)
    elapsed_ms: int = Field(default=0, ge=0)


def _load_exemplars_manifest(exemplars_dir: Path) -> dict[str, Any]:
    manifest_path = exemplars_dir / "manifest.json"
    if not manifest_path.is_file():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        logger.warning(
            "Failed to parse exemplar manifest at %s", manifest_path, exc_info=True
        )
        return {}


def _build_workspace_response(
    cfg: Settings, db: Database, session_id: str
) -> dict[str, Any]:
    sess = db.get_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    campaign = db.get_campaign(sess["campaign_id"])
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if not campaign["is_active"]:
        raise HTTPException(status_code=403, detail="This campaign is archived.")

    images = db.get_campaign_images(campaign["id"])
    saved = db.get_session_annotations(session_id)
    rules = extract_taxonomy_rules(campaign["taxonomy"])
    first_unlabeled = max(0, len(images) - 1)
    for idx, item in enumerate(images):
        if item["image_id"] not in saved:
            first_unlabeled = idx
            break

    return {
        "session": {
            "session_id": sess["id"],
            "campaign_id": sess["campaign_id"],
            "labeler_name": sess["labeler_name"],
            "attempt_no": int(sess["attempt_no"]),
            "started_at": sess["started_at"],
            "last_activity_at": sess["last_activity_at"],
        },
        "campaign": {
            "id": campaign["id"],
            "name": campaign["name"],
            "description": campaign["description"],
            "image_count": len(images),
        },
        "taxonomy": campaign["taxonomy"],
        "taxonomy_rules": {
            "non_outdoor_gates": sorted(rules["non_outdoor_gates"]),
            "restricted_gates": {
                k: sorted(v) for k, v in rules["restricted_gates"].items()
            },
            "requires_layer1_gates": sorted(rules["requires_layer1_gates"]),
            "required_subtype_parents": sorted(rules["required_subtypes"]),
        },
        "exemplars": _load_exemplars_manifest(cfg.exemplars_dir),
        "images": [
            {
                "image_id": im["image_id"],
                "seq": im["seq"],
                "blind_id": im["blind_id"],
                "batch": im["batch"],
                "requires_double_annotation": im["requires_double_annotation"],
                "url": f"/api/campaigns/{campaign['id']}/images/{quote(im['image_id'], safe='')}",
            }
            for im in images
        ],
        "annotations": saved,
        "first_unlabeled_index": first_unlabeled,
    }


def _register_session_routes(router: APIRouter, cfg: Settings, db: Database) -> None:
    @router.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "campaigns": db.count_campaigns()}

    @router.get("/api/campaigns")
    def public_campaigns() -> dict[str, Any]:
        return {"campaigns": db.list_campaigns(active_only=True)}

    @router.post("/api/sessions/lookup")
    def lookup_session(req: SessionLookupRequest) -> dict[str, Any]:
        try:
            return db.lookup_labeler_sessions(req.campaign_id, req.labeler_name)
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/sessions/start")
    def start_session(req: SessionStartRequest) -> dict[str, Any]:
        try:
            sess = db.start_or_resume_session(
                req.campaign_id, req.labeler_name, req.mode, req.session_id
            )
            return {"session": sess}
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/sessions/{session_id}/workspace")
    def get_workspace(session_id: str) -> dict[str, Any]:
        return _build_workspace_response(cfg, db, session_id)


def _register_annotation_and_media_routes(
    router: APIRouter, cfg: Settings, db: Database
) -> None:
    @router.post("/api/annotations")
    def save_annotation(req: AnnotationSaveRequest) -> dict[str, Any]:
        sess = db.get_session(req.session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="Unknown labeling session.")
        campaign = db.get_campaign(sess["campaign_id"])
        if campaign is None:
            raise HTTPException(status_code=404, detail="Campaign not found.")
        if not campaign["is_active"]:
            raise HTTPException(status_code=403, detail="This campaign is archived.")

        cleaned, err = validate_annotation_payload(
            req.model_dump(), campaign["taxonomy"]
        )
        if err or cleaned is None:
            raise HTTPException(
                status_code=400, detail=err or "Invalid annotation payload."
            )

        try:
            result = db.save_annotation(
                req.session_id, req.image_id, cleaned, req.client_request_id
            )
            return {"ok": True, **result}
        except RequestIdConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/campaigns/{campaign_id}/images/{image_id}")
    def serve_campaign_image(campaign_id: str, image_id: str) -> FileResponse:
        if not CAMPAIGN_ID_RE.match(campaign_id):
            raise HTTPException(status_code=400, detail="Invalid campaign id.")
        rec = db.get_image_record(campaign_id, image_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Image not found.")
        if not rec["is_active"]:
            raise HTTPException(status_code=403, detail="This campaign is archived.")
        base_dir = (cfg.campaigns_dir / campaign_id / "images").resolve()
        target = (base_dir / rec["stored_relpath"]).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise HTTPException(status_code=404, detail="Image file missing on disk.")
        return FileResponse(target, headers={"Cache-Control": "private, max-age=86400"})

    @router.get("/exemplars/{filename}")
    def serve_exemplar(filename: str) -> FileResponse:
        if not EXEMPLAR_FNAME_RE.match(filename):
            raise HTTPException(status_code=400, detail="Invalid exemplar filename.")
        base_dir = cfg.exemplars_dir.resolve()
        target = (base_dir / filename).resolve()
        if not target.is_relative_to(base_dir) or not target.is_file():
            raise HTTPException(status_code=404, detail="Exemplar not found.")
        return FileResponse(target, headers={"Cache-Control": "public, max-age=86400"})


def build_labeler_router(cfg: Settings, db: Database) -> APIRouter:
    router = APIRouter()
    _register_session_routes(router, cfg, db)
    _register_annotation_and_media_routes(router, cfg, db)
    return router
