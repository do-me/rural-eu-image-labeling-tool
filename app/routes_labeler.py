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

from app import db_assignments, db_leases
from app.config import Settings
from app.db import CampaignInactiveError, Database, RequestIdConflictError
from app.taxonomy import (
    extract_taxonomy_rules,
    load_default_taxonomy,
    validate_annotation_payload,
)
from app.tutorial import (
    TUTORIAL_FNAME_RE,
    TUTORIAL_IMAGES_DIR,
    load_tutorial_manifest,
    resolve_exemplars_dir,
)

logger = logging.getLogger(__name__)
EXEMPLAR_FNAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,96}\.(jpg|jpeg|png|webp)$")
CAMPAIGN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,63}$")
SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")


class SessionLookupRequest(BaseModel):
    campaign_id: str = Field(..., min_length=1, max_length=64)
    labeler_name: str = Field(..., min_length=1, max_length=64)


class SessionStartRequest(BaseModel):
    campaign_id: str = Field(..., min_length=1, max_length=64)
    labeler_name: str = Field(..., min_length=1, max_length=64)
    mode: str = Field("continue", pattern="^(continue|fresh)$")
    session_id: str | None = Field(default=None, max_length=64)
    requested_count: int | None = Field(default=None, ge=1, le=100_000)
    all_remaining: bool = False


class SessionAllocateRequest(BaseModel):
    count: int | None = Field(default=None, ge=1, le=100_000)
    all_remaining: bool = False


class AnnotationSaveRequest(BaseModel):
    session_id: str = Field(..., min_length=8, max_length=64)
    image_id: str = Field(..., min_length=1, max_length=128)
    client_request_id: str | None = Field(default=None, max_length=128)
    status: str = Field(default="submitted", pattern="^(draft|submitted)$")
    stage0_usability: str = Field(default="", max_length=64)
    stage0_viewpoint: str | None = Field(default=None, max_length=64)
    labels: dict[str, Any] = Field(default_factory=dict)
    dominant_code: str | None = Field(default=None, max_length=32)
    flagged_uncertain: bool = False
    unmapped_feature: bool = False
    historic_or_archival_photo: bool = False
    notes: str = Field(default="", max_length=600)
    elapsed_ms: int = Field(default=0, ge=0)


def _load_exemplars_manifest(exemplars_dir: Path) -> dict[str, Any]:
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


def _serialize_taxonomy_rules(rules: dict[str, Any]) -> dict[str, Any]:
    return {
        "non_outdoor_gates": sorted(rules["non_outdoor_gates"]),
        "restricted_gates": {
            k: sorted(v) for k, v in rules["restricted_gates"].items()
        },
        "requires_layer1_gates": sorted(rules["requires_layer1_gates"]),
        "viewpoint_optional_gates": sorted(rules["viewpoint_optional_gates"]),
        "required_subtype_parents": sorted(rules["required_subtypes"]),
        "exclusive_subtypes_parents": sorted(
            rules.get("exclusive_subtypes_parents") or set()
        ),
        "exclusive_groups": {
            k: sorted(v) for k, v in (rules.get("exclusive_groups") or {}).items()
        },
        "exclusive_fallback_codes": sorted(rules["exclusive_fallback_codes"]),
    }


def _blind_taxonomy_for_rater(taxonomy: dict[str, Any]) -> dict[str, Any]:
    """Strip hidden research metadata, migration notes, and Compass links before serving to raters."""
    cleaned = {
        k: v for k, v in taxonomy.items() if k not in ("research_metadata", "migration")
    }
    blind_axes = []
    for ax in taxonomy.get("axes") or []:
        blind_labels = [
            {
                k: v
                for k, v in lbl.items()
                if k not in ("compass_components", "compass_functions")
            }
            for lbl in (ax.get("labels") or [])
        ]
        blind_axes.append({**ax, "labels": blind_labels})
    cleaned["axes"] = blind_axes
    return cleaned


def _format_queue_images(
    campaign_id: str, images: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    return [
        {
            "image_id": im["image_id"],
            "seq": im["seq"],
            "slot_order": im.get("slot_order", im["seq"]),
            "blind_id": im["blind_id"],
            "batch": im["batch"],
            "license_info": im.get("license_info") or "",
            "url": f"/api/campaigns/{campaign_id}/images/{quote(im['image_id'], safe='')}",
        }
        for im in images
    ]


def _build_workspace_response(
    cfg: Settings, db: Database, session_id: str
) -> dict[str, Any]:
    if not SESSION_ID_RE.match(session_id):
        raise HTTPException(status_code=400, detail="Invalid session id.")
    sess = db.get_session(session_id)
    if sess is None:
        raise HTTPException(status_code=404, detail="Session not found.")
    campaign = db.get_campaign(sess["campaign_id"])
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if not campaign["is_active"]:
        raise HTTPException(status_code=403, detail="This campaign is archived.")

    images = db_leases.get_session_queue_images(db, session_id)
    coverage = db_assignments.get_campaign_coverage(db, campaign["id"])
    saved = db.get_session_annotations(session_id)
    rules = extract_taxonomy_rules(campaign["taxonomy"])
    first_unlabeled = max(0, len(images) - 1)
    for idx, item in enumerate(images):
        ann = saved.get(item["image_id"])
        if ann is None or ann.get("status") != "submitted":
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
            "image_count": coverage["total_images"],
            "assigned_count": len(images),
            "remaining_unassigned_for_session": max(
                0, coverage["total_images"] - len(images)
            ),
            "default_batch_size": campaign["default_batch_size"],
            "lease_ttl_hours": campaign["lease_ttl_hours"],
        },
        "coverage": coverage,
        "taxonomy": _blind_taxonomy_for_rater(campaign["taxonomy"]),
        "taxonomy_rules": _serialize_taxonomy_rules(rules),
        "exemplars": _load_exemplars_manifest(cfg.exemplars_dir),
        "images": _format_queue_images(campaign["id"], images),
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
        if (
            req.requested_count is not None
            and req.requested_count > cfg.max_upload_files
        ):
            raise HTTPException(
                status_code=400,
                detail=f"requested_count cannot exceed {cfg.max_upload_files:,}.",
            )
        try:
            sess = db.start_or_resume_session(
                req.campaign_id,
                req.labeler_name,
                req.mode,
                session_id=req.session_id,
                requested_count=req.requested_count,
                all_remaining=req.all_remaining,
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


def _register_queue_routes(router: APIRouter, cfg: Settings, db: Database) -> None:
    @router.get("/api/sessions/{session_id}/queue-status")
    def get_queue_status(session_id: str) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        sess = db.get_session(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="Session not found.")
        camp = db.get_campaign(sess["campaign_id"])
        if camp is None:
            raise HTTPException(status_code=404, detail="Campaign not found.")
        if not camp["is_active"]:
            raise HTTPException(status_code=403, detail="This campaign is archived.")
        queue = db_leases.get_session_queue_images(db, session_id)
        saved = db.get_session_annotations(session_id)
        coverage = db_assignments.get_campaign_coverage(db, camp["id"])
        submitted_ids = {
            iid for iid, ann in saved.items() if ann.get("status") == "submitted"
        }
        unfinished = sum(1 for im in queue if im["image_id"] not in submitted_ids)
        return {
            "assigned_count": len(queue),
            "labeled_count": len(submitted_ids),
            "unfinished_count": unfinished,
            "campaign_total": coverage["total_images"],
            "remaining_unassigned_for_session": max(
                0, coverage["total_images"] - len(queue)
            ),
            "coverage": coverage,
        }

    @router.post("/api/sessions/{session_id}/allocate")
    def allocate_more(session_id: str, req: SessionAllocateRequest) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        if not req.all_remaining and req.count is None:
            raise HTTPException(
                status_code=400, detail="Specify count or set all_remaining=true."
            )
        if req.count is not None and req.count > cfg.max_upload_files:
            raise HTTPException(
                status_code=400,
                detail=f"count cannot exceed {cfg.max_upload_files:,}.",
            )
        try:
            res = db_assignments.allocate_session_images(
                db,
                session_id,
                requested_count=req.count,
                all_remaining=req.all_remaining,
            )
            sess = db.get_session(session_id)
            queue = db_leases.get_session_queue_images(db, session_id)
            cid = sess["campaign_id"] if sess else ""
            return {
                "ok": True,
                "allocation": res["allocation"],
                "coverage": res["coverage"],
                "images": _format_queue_images(cid, queue),
            }
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/sessions/{session_id}/release-unfinished")
    def release_unfinished(session_id: str) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        try:
            res = db_leases.release_session_unfinished(
                db, session_id, require_active=True
            )
            queue = db_leases.get_session_queue_images(db, session_id)
            return {
                "ok": True,
                **res,
                "images": _format_queue_images(res["campaign_id"], queue),
            }
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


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
            "taxonomy": _blind_taxonomy_for_rater(taxonomy),
            "taxonomy_rules": _serialize_taxonomy_rules(rules),
            "exemplars": _load_exemplars_manifest(cfg.exemplars_dir),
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


def build_labeler_router(cfg: Settings, db: Database) -> APIRouter:
    router = APIRouter()
    _register_session_routes(router, cfg, db)
    _register_queue_routes(router, cfg, db)
    _register_annotation_and_media_routes(router, cfg, db)
    return router
