"""Protected admin authentication, live dashboard analytics, campaign upload, and exports."""

from __future__ import annotations

import json
import math
import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile as StarletteUploadFile

from app import db_campaigns, db_leases
from app.analytics import get_admin_stats
from app.config import Settings
from app.db import Database
from app.exports import (
    build_events_ndjson_bytes,
    build_json_export_bytes,
    build_parquet_export_bytes,
)
from app.routes_labeler import CAMPAIGN_ID_RE, SESSION_ID_RE
from app.security import (
    LoginRateLimiter,
    authenticate_admin_request,
    clear_admin_cookie,
    enforce_same_origin_for_cookie_mutation,
    get_client_ip,
    set_admin_cookie,
    verify_admin_token,
)
from app.taxonomy import load_default_taxonomy, validate_taxonomy_structure
from app.uploads import ingest_campaign_uploads, make_campaign_id


class AdminLoginRequest(BaseModel):
    token: str = Field(..., min_length=1, max_length=256)


class CampaignUpdateRequest(BaseModel):
    is_active: bool | None = None
    lease_ttl_hours: int | None = Field(default=None, ge=1, le=720)
    default_batch_size: int | None = Field(default=None, ge=1, le=10_000)


class LabelerReleaseRequest(BaseModel):
    labeler_key: str = Field(..., min_length=1, max_length=64)
    campaign_id: str | None = Field(default=None, max_length=64)


class ImagePrioritiesRequest(BaseModel):
    priorities: dict[str, float] = Field(..., min_length=1)


def _parse_int_field(raw: Any, default: int, name: str, lo: int, hi: int) -> int:
    text = str(raw if raw is not None else default).strip() or str(default)
    try:
        val = int(text)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"{name} must be an integer."
        ) from exc
    if val < lo or val > hi:
        raise HTTPException(
            status_code=400, detail=f"{name} must be between {lo} and {hi}."
        )
    return val


def _validate_optional_campaign_id(campaign_id: str | None) -> str | None:
    if not campaign_id:
        return None
    clean = campaign_id.strip()
    if not CAMPAIGN_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid campaign_id parameter.")
    return clean


def _register_auth_routes(
    router: APIRouter, cfg: Settings, rate_limiter: LoginRateLimiter
) -> None:
    @router.get("/api/admin/me")
    def admin_me(request: Request) -> dict[str, Any]:
        authenticated, _ = authenticate_admin_request(
            request,
            cfg.admin_token,
            cfg.session_secret,
            rate_limiter,
            cfg.trusted_proxies,
        )
        return {"authenticated": authenticated}

    @router.post("/api/admin/login")
    def admin_login(
        req: AdminLoginRequest, request: Request, response: Response
    ) -> dict[str, Any]:
        enforce_same_origin_for_cookie_mutation(
            request, cfg.trusted_proxies, cfg.secure_cookies
        )
        client_ip = get_client_ip(request, cfg.trusted_proxies)
        rate_limiter.check_allowed(client_ip)
        if not verify_admin_token(req.token.strip(), cfg.admin_token):
            rate_limiter.record_failure(client_ip)
            raise HTTPException(status_code=401, detail="Invalid admin token.")
        rate_limiter.clear(client_ip)
        set_admin_cookie(response, cfg.session_secret, secure=cfg.secure_cookies)
        return {"ok": True}

    @router.post("/api/admin/logout")
    def admin_logout(request: Request, response: Response) -> dict[str, Any]:
        enforce_same_origin_for_cookie_mutation(
            request, cfg.trusted_proxies, cfg.secure_cookies
        )
        clear_admin_cookie(response, secure=cfg.secure_cookies)
        return {"ok": True}


async def _parse_campaign_form(
    request: Request, cfg: Settings
) -> tuple[str, str, int, int, int, list[UploadFile], dict[str, Any]]:
    form = await request.form(
        max_files=cfg.max_upload_files + 2,
        max_fields=cfg.max_upload_files + 10,
    )
    raw_name = form.get("name")
    clean_name = " ".join(str(raw_name or "").strip().split())
    if not clean_name or len(clean_name) > 120:
        raise HTTPException(
            status_code=400, detail="Campaign name must be 1 to 120 characters."
        )
    description = str(form.get("description") or "").strip()[:600]
    batch_size = _parse_int_field(
        form.get("batch_size"), 50, "batch_size", 1, min(10_000, cfg.max_upload_files)
    )
    irr_count = _parse_int_field(
        form.get("irr_count"), 0, "irr_count", 0, cfg.max_upload_files
    )
    lease_ttl_hours = _parse_int_field(
        form.get("lease_ttl_hours"), 72, "lease_ttl_hours", 1, 720
    )

    files = [
        item
        for item in form.getlist("files")
        if isinstance(item, (UploadFile, StarletteUploadFile))
    ]
    tax_item = form.get("taxonomy_file")
    if isinstance(tax_item, (UploadFile, StarletteUploadFile)) and tax_item.filename:
        raw_tax = await tax_item.read(2 * 1024 * 1024)
        await tax_item.close()
        try:
            taxonomy = validate_taxonomy_structure(json.loads(raw_tax.decode("utf-8")))
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail=f"Invalid taxonomy JSON: {exc}"
            ) from exc
    else:
        taxonomy = load_default_taxonomy()
    return (
        clean_name,
        description,
        batch_size,
        irr_count,
        lease_ttl_hours,
        files,
        taxonomy,
    )


def _register_campaign_routes(
    router: APIRouter,
    cfg: Settings,
    db: Database,
    require_admin: Callable[[Request], None],
) -> None:
    @router.get("/api/admin/stats", dependencies=[Depends(require_admin)])
    def admin_stats(campaign_id: str | None = Query(default=None)) -> dict[str, Any]:
        return get_admin_stats(
            db, campaign_id=_validate_optional_campaign_id(campaign_id)
        )

    @router.post("/api/admin/campaigns", dependencies=[Depends(require_admin)])
    async def admin_create_campaign(request: Request) -> JSONResponse:
        (
            clean_name,
            description,
            batch_size,
            irr_count,
            lease_ttl_hours,
            files,
            taxonomy,
        ) = await _parse_campaign_form(request, cfg)
        campaign_id = make_campaign_id(clean_name)
        try:
            image_records, skipped = await ingest_campaign_uploads(
                cfg, campaign_id, files, batch_size=batch_size, irr_count=irr_count
            )
            created = await run_in_threadpool(
                db.create_campaign,
                campaign_id,
                clean_name,
                description,
                taxonomy,
                image_records,
                batch_size,
                lease_ttl_hours,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception:
            shutil.rmtree(cfg.campaigns_dir / campaign_id, ignore_errors=True)
            raise

        return JSONResponse(
            status_code=201,
            content={
                "ok": True,
                "campaign": created,
                "skipped": skipped[:50],
                "skipped_count": len(skipped),
            },
        )

    @router.patch(
        "/api/admin/campaigns/{campaign_id}", dependencies=[Depends(require_admin)]
    )
    def admin_update_campaign(
        campaign_id: str, req: CampaignUpdateRequest
    ) -> dict[str, Any]:
        cid = _validate_optional_campaign_id(campaign_id)
        if (
            req.is_active is None
            and req.lease_ttl_hours is None
            and req.default_batch_size is None
        ):
            raise HTTPException(
                status_code=400, detail="Provide at least one field to update."
            )
        if not cid or not db_campaigns.update_campaign_settings(
            db,
            cid,
            is_active=req.is_active,
            lease_ttl_hours=req.lease_ttl_hours,
            default_batch_size=req.default_batch_size,
        ):
            raise HTTPException(status_code=404, detail="Campaign not found.")
        camp = db.get_campaign(cid)
        return {
            "ok": True,
            "campaign_id": cid,
            "is_active": camp["is_active"] if camp else req.is_active,
            "lease_ttl_hours": camp["lease_ttl_hours"] if camp else req.lease_ttl_hours,
            "default_batch_size": camp["default_batch_size"]
            if camp
            else req.default_batch_size,
        }


def _register_lease_routes(
    router: APIRouter,
    db: Database,
    require_admin: Callable[[Request], None],
) -> None:
    @router.post(
        "/api/admin/campaigns/{campaign_id}/priorities",
        dependencies=[Depends(require_admin)],
    )
    def admin_update_priorities(
        campaign_id: str, req: ImagePrioritiesRequest
    ) -> dict[str, Any]:
        cid = _validate_optional_campaign_id(campaign_id)
        if not cid:
            raise HTTPException(status_code=400, detail="Invalid campaign_id.")
        if any(not math.isfinite(float(v)) for v in req.priorities.values()):
            raise HTTPException(
                status_code=400, detail="Priority values must be finite numbers."
            )
        try:
            res = db_campaigns.update_image_priorities(db, cid, req.priorities)
            return {"ok": True, "campaign_id": cid, **res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post(
        "/api/admin/campaigns/{campaign_id}/release-stale",
        dependencies=[Depends(require_admin)],
    )
    def admin_release_stale(campaign_id: str) -> dict[str, Any]:
        cid = _validate_optional_campaign_id(campaign_id)
        if not cid:
            raise HTTPException(status_code=400, detail="Invalid campaign_id.")
        try:
            res = db_leases.release_stale_campaign_leases(db, cid)
            return {"ok": True, **res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post(
        "/api/admin/sessions/{session_id}/release-unfinished",
        dependencies=[Depends(require_admin)],
    )
    def admin_release_session(session_id: str) -> dict[str, Any]:
        if not SESSION_ID_RE.match(session_id):
            raise HTTPException(status_code=400, detail="Invalid session id.")
        try:
            res = db_leases.release_session_unfinished(
                db, session_id, require_active=False
            )
            return {"ok": True, **res}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @router.post(
        "/api/admin/labelers/release-unfinished",
        dependencies=[Depends(require_admin)],
    )
    def admin_release_labeler(req: LabelerReleaseRequest) -> dict[str, Any]:
        cid = _validate_optional_campaign_id(req.campaign_id)
        res = db_leases.release_labeler_unfinished(db, req.labeler_key, campaign_id=cid)
        return {"ok": True, **res}


def _register_export_routes(
    router: APIRouter,
    cfg: Settings,
    db: Database,
    require_admin: Callable[[Request], None],
) -> None:
    @router.get("/api/admin/export/json", dependencies=[Depends(require_admin)])
    def admin_export_json(campaign_id: str | None = Query(default=None)) -> Response:
        cid = _validate_optional_campaign_id(campaign_id)
        suffix = cid or "all_campaigns"
        return Response(
            content=build_json_export_bytes(db, campaign_id=cid),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rural_labels_{suffix}.json"'
            },
        )

    @router.get("/api/admin/export/parquet", dependencies=[Depends(require_admin)])
    def admin_export_parquet(campaign_id: str | None = Query(default=None)) -> Response:
        cid = _validate_optional_campaign_id(campaign_id)
        suffix = cid or "all_campaigns"
        return Response(
            content=build_parquet_export_bytes(db, campaign_id=cid),
            media_type="application/vnd.apache.parquet",
            headers={
                "Content-Disposition": f'attachment; filename="rural_labels_{suffix}.parquet"'
            },
        )

    @router.get(
        "/api/admin/export/events.ndjson", dependencies=[Depends(require_admin)]
    )
    def admin_export_events(
        campaign_id: str | None = Query(default=None),
    ) -> Response:
        cid = _validate_optional_campaign_id(campaign_id)
        suffix = cid or "all_campaigns"
        return Response(
            content=build_events_ndjson_bytes(db, campaign_id=cid),
            media_type="application/x-ndjson; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rural_events_{suffix}.ndjson"'
            },
        )

    @router.get("/api/admin/backup/sqlite", dependencies=[Depends(require_admin)])
    def admin_download_backup() -> FileResponse:
        cfg.tmp_dir.mkdir(parents=True, exist_ok=True)
        tmp_dir = Path(tempfile.mkdtemp(prefix="rural_backup_", dir=cfg.tmp_dir))
        snap_path = tmp_dir / "annotations_snapshot.sqlite"
        try:
            db.create_hot_backup(target_path=snap_path)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise
        return FileResponse(
            path=snap_path,
            media_type="application/vnd.sqlite3",
            filename="rural_labeler_snapshot.sqlite",
            background=BackgroundTask(shutil.rmtree, tmp_dir, True),
        )


def build_admin_router(
    cfg: Settings, db: Database, rate_limiter: LoginRateLimiter
) -> APIRouter:
    router = APIRouter()

    def require_admin(request: Request) -> None:
        authenticated, used_cookie = authenticate_admin_request(
            request,
            cfg.admin_token,
            cfg.session_secret,
            rate_limiter,
            cfg.trusted_proxies,
        )
        if not authenticated:
            raise HTTPException(
                status_code=401, detail="Admin authentication required."
            )
        if used_cookie and request.method in ("POST", "PUT", "PATCH", "DELETE"):
            enforce_same_origin_for_cookie_mutation(
                request, cfg.trusted_proxies, cfg.secure_cookies
            )

    _register_auth_routes(router, cfg, rate_limiter)
    _register_campaign_routes(router, cfg, db, require_admin)
    _register_lease_routes(router, db, require_admin)
    _register_export_routes(router, cfg, db, require_admin)
    return router
