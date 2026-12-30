"""Public labeler session, workspace, annotation, and media serving routes."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response

from app import db_assignments, db_leases
from app.config import Settings
from app.db import (
    CampaignInactiveError,
    Database,
    RequestIdConflictError,
    public_answer,
)
from app.participants import COOKIE, Participants
from app.recovery import missing_photos
from app.routes_media import load_exemplars_manifest, register_media_routes
from app.schemas_labeler import (
    AnnotationSaveRequest,
    SessionAllocateRequest,
    SessionLookupRequest,
    SessionStartRequest,
)
from app.security import enforce_same_origin_for_cookie_mutation
from app.taxonomy import (
    blind_taxonomy_for_rater,
    extract_taxonomy_rules,
    serialize_taxonomy_rules,
    validate_annotation_payload,
)

SESSION_ID_RE = re.compile(r"^[0-9a-f]{32}$")
BLINDED_LICENSE_NOTICE = (
    "Open-license archive (source, author, and location blinded during coding)"
)


_serialize_taxonomy_rules = serialize_taxonomy_rules
_blind_taxonomy_for_rater = blind_taxonomy_for_rater


def _format_queue_images(
    campaign_id: str, images: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    return [
        {
            "image_id": im["image_id"],
            "blind_id": im["image_id"][:12],
            "license_info": BLINDED_LICENSE_NOTICE,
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
    if sess is None or db.is_session_deleted(session_id):
        raise HTTPException(status_code=404, detail="Session not found.")
    campaign = db.get_campaign(sess["campaign_id"])
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found.")
    if not campaign["is_active"]:
        raise HTTPException(status_code=403, detail="This campaign is archived.")

    images = db_leases.get_session_queue_images(db, session_id)
    coverage = db_assignments.get_campaign_coverage(db, campaign["id"])
    saved, drafts = db.session_answers(session_id)
    if db.github.mode == "strict":
        with db.read_conn() as conn:
            pending = {
                r[0]
                for r in conn.execute(
                    "SELECT client_request_id FROM annotation_events WHERE session_id=? AND event_id>?",
                    (session_id, db.github.verified),
                )
            }
        for answer in (*saved.values(), *drafts.values()):
            if answer["client_request_id"] in pending:
                answer["verification_pending"] = True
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
            "remaining_unassigned_for_session": db_assignments.available_count(
                db, sess, images
            ),
            "default_batch_size": campaign["default_batch_size"],
            "lease_ttl_hours": campaign["lease_ttl_hours"],
        },
        "taxonomy": _blind_taxonomy_for_rater(campaign["taxonomy"]),
        "taxonomy_rules": _serialize_taxonomy_rules(rules),
        "exemplars": load_exemplars_manifest(cfg.exemplars_dir),
        "images": _format_queue_images(campaign["id"], images),
        "annotations": saved,
        "drafts": drafts,
        "first_unlabeled_index": first_unlabeled,
    }


def _register_session_routes(
    router: APIRouter, cfg: Settings, db: Database, auth: Participants
) -> None:
    @router.get("/api/health")
    def health(response: Response) -> dict[str, Any]:
        with db._write_lock, db.read_conn() as conn:
            watermark = conn.execute(
                "SELECT coalesce(max(event_id),0) FROM annotation_events"
            ).fetchone()[0]
            if not db.mirror_pending and not db.check_mirror_cached(conn, watermark):
                db.mirror_pending = True
        with db.read_conn() as conn:
            missing = missing_photos(conn, cfg.campaigns_dir, db.photos, db._state_lock)
            campaign_count = int(
                conn.execute("SELECT COUNT(*) FROM campaigns").fetchone()[0]
            )
        lag = watermark - db.github.verified if db.github.mode != "off" else 0
        degraded = bool(
            db.quarantined
            or db.github.failed
            or (lag and db.github.mode == "strict")
            or missing
            or db.mirror_pending
            or db.backup_pending
        )
        if degraded:
            response.status_code = 503
        return {
            "status": "degraded" if degraded else "ok",
            "campaigns": campaign_count,
            "missing_photos": missing,
            "github_mode": db.github.mode,
            "github_pending_events": lag,
            "quarantined": db.quarantined,
            "mirror_pending": db.mirror_pending,
            "backup_pending": db.backup_pending,
        }

    @router.get("/api/campaigns")
    def public_campaigns() -> dict[str, Any]:
        fields = ("id", "name", "image_count", "default_batch_size")
        return {
            "campaigns": [
                {k: c[k] for k in fields} for c in db.list_campaigns(active_only=True)
            ],
            "invite_code_required": bool(cfg.invite_code),
            "allow_self_registration": cfg.allow_self_registration,
        }


def _register_login_routes(router, cfg, db, auth):
    @router.post("/api/sessions/logout")
    def logout(request: Request, response: Response):
        enforce_same_origin_for_cookie_mutation(
            request,
            cfg.trusted_proxies,
            cfg.secure_cookies,
            require_header=cfg.require_participant_origin,
            check_admin_cookie=False,
        )
        response.delete_cookie(
            COOKIE,
            path="/api",
            secure=cfg.secure_cookies,
            httponly=True,
            samesite="strict",
        )
        return {"ok": True}

    def authenticate(req, request, register):
        password = req.password.get_secret_value()
        if len(password) < 4:
            raise ValueError("Password must have at least four characters.")
        campaign = db.get_campaign(req.campaign_id)
        if not campaign:
            raise KeyError("Unknown campaign.")
        if not campaign["is_active"]:
            raise CampaignInactiveError("Campaign is archived.")
        invite = getattr(req, "invite_code", "") or ""
        return auth.authenticate(
            request, req.labeler_name, password, register, invite_code=invite
        )

    @router.post("/api/sessions/lookup")
    def lookup_session(req: SessionLookupRequest, request: Request) -> dict[str, Any]:
        try:
            known = authenticate(req, request, False)
            result = db.lookup_labeler_sessions(req.campaign_id, req.labeler_name)
            if not known and result["sessions"]:
                raise HTTPException(401, "Please sign in again.")
            result.pop("coverage")
            return result
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/sessions/start")
    def start_session(
        req: SessionStartRequest, request: Request, response: Response
    ) -> dict[str, Any]:
        if (
            req.requested_count is not None
            and req.requested_count > cfg.max_upload_files
        ):
            raise HTTPException(
                status_code=400,
                detail=f"requested_count cannot exceed {cfg.max_upload_files:,}.",
            )
        effective_count = req.requested_count
        effective_all = req.all_remaining
        if cfg.max_batch_allocation > 0:
            if effective_all:
                effective_all = False
                effective_count = cfg.max_batch_allocation
            elif effective_count is not None:
                effective_count = min(effective_count, cfg.max_batch_allocation)
        try:
            credential = authenticate(req, request, True)
            sess = db.start_or_resume_session(
                req.campaign_id,
                req.labeler_name,
                req.mode,
                session_id=req.session_id,
                requested_count=effective_count,
                all_remaining=effective_all,
                max_batch_allocation=cfg.max_batch_allocation,
            )
            auth.grant(response, sess["session_id"], credential)
            return {"session": sess}
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.get("/api/sessions/{session_id}/workspace")
    def get_workspace(session_id: str, request: Request) -> dict[str, Any]:
        auth.require(request, session_id)
        return _build_workspace_response(cfg, db, session_id)


def _register_queue_routes(
    router: APIRouter, cfg: Settings, db: Database, auth: Participants
) -> None:
    @router.get("/api/sessions/{session_id}/queue-status")
    def get_queue_status(session_id: str, request: Request) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        auth.require(request, session_id)
        sess = db.get_session(session_id)
        if sess is None or db.is_session_deleted(session_id):
            raise HTTPException(status_code=404, detail="Session not found.")
        camp = db.get_campaign(sess["campaign_id"])
        if camp is None:
            raise HTTPException(status_code=404, detail="Campaign not found.")
        if not camp["is_active"]:
            raise HTTPException(status_code=403, detail="This campaign is archived.")
        queue = db_leases.get_session_queue_images(db, session_id)
        saved, _ = db.session_answers(session_id)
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
            "remaining_unassigned_for_session": db_assignments.available_count(
                db, sess, queue
            ),
        }


def _register_allocation_routes(router, cfg, db, auth):
    @router.post("/api/sessions/{session_id}/allocate")
    def allocate_more(
        session_id: str, req: SessionAllocateRequest, request: Request
    ) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        auth.require(request, session_id)
        if not req.all_remaining and req.count is None:
            raise HTTPException(
                status_code=400, detail="Specify count or set all_remaining=true."
            )
        if req.count is not None and req.count > cfg.max_upload_files:
            raise HTTPException(
                status_code=400,
                detail=f"count cannot exceed {cfg.max_upload_files:,}.",
            )
        effective_count = req.count
        effective_all = req.all_remaining
        if cfg.max_batch_allocation > 0:
            if effective_all:
                effective_all = False
                effective_count = cfg.max_batch_allocation
            elif effective_count is not None:
                effective_count = min(effective_count, cfg.max_batch_allocation)
        try:
            res = db_assignments.allocate_session_images(
                db,
                session_id,
                requested_count=effective_count,
                all_remaining=effective_all,
            )
            sess = db.get_session(session_id)
            queue = db_leases.get_session_queue_images(db, session_id)
            cid = sess["campaign_id"] if sess else ""
            return {
                "ok": True,
                "remaining_unassigned_for_session": db_assignments.available_count(
                    db, sess, queue
                ),
                "allocation": res["allocation"],
                "images": _format_queue_images(cid, queue),
            }
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post("/api/sessions/{session_id}/release-unfinished")
    def release_unfinished(session_id: str, request: Request) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        auth.require(request, session_id)
        try:
            res = db_leases.release_session_unfinished(
                db, session_id, require_active=True
            )
            queue = db_leases.get_session_queue_images(db, session_id)
            return {
                "ok": True,
                **{k: v for k, v in res.items() if k != "coverage"},
                "remaining_unassigned_for_session": db_assignments.available_count(
                    db, db.get_session(session_id), queue
                ),
                "images": _format_queue_images(res["campaign_id"], queue),
            }
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


def _register_annotation_routes(
    router: APIRouter, cfg: Settings, db: Database, auth: Participants
) -> None:
    @router.post("/api/annotations")
    def save_annotation(req: AnnotationSaveRequest, request: Request) -> dict[str, Any]:
        auth.require(request, req.session_id)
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
                req.session_id,
                req.image_id,
                cleaned,
                req.client_request_id,
                req.base_revision,
            )
            result["saved"] = public_answer(
                result["saved"], req.image_id, result.pop("request_id")
            )
            return {"ok": True, "session_id": req.session_id, **result}
        except RequestIdConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except CampaignInactiveError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc


def build_labeler_router(cfg: Settings, db: Database) -> APIRouter:
    router = APIRouter()
    auth = Participants(db, cfg)
    _register_session_routes(router, cfg, db, auth)
    _register_login_routes(router, cfg, db, auth)
    _register_queue_routes(router, cfg, db, auth)
    _register_allocation_routes(router, cfg, db, auth)
    _register_annotation_routes(router, cfg, db, auth)
    register_media_routes(router, cfg, db, auth)
    return router
