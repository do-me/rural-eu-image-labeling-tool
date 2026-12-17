"""Protected admin authentication, live dashboard analytics, campaign upload, and exports."""

from __future__ import annotations

import json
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

from app.analytics import get_admin_stats
from app.config import Settings
from app.db import Database
from app.exports import (
    build_events_ndjson_bytes,
    build_json_export_bytes,
    build_parquet_export_bytes,
)
from app.routes_labeler import CAMPAIGN_ID_RE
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


class CampaignStatusRequest(BaseModel):
    is_active: bool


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
) -> tuple[str, str, int, list[UploadFile], dict[str, Any]]:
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
    raw_batch = str(form.get("batch_size") or "200").strip()
    try:
        batch_size = int(raw_batch)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail="batch_size must be an integer."
        ) from exc
    if batch_size < 10 or batch_size > 5000:
        raise HTTPException(
            status_code=400, detail="batch_size must be between 10 and 5000."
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
    return clean_name, description, batch_size, files, taxonomy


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
            files,
            taxonomy,
        ) = await _parse_campaign_form(request, cfg)
        campaign_id = make_campaign_id(clean_name)
        try:
            image_records, skipped = await ingest_campaign_uploads(
                cfg, campaign_id, files, batch_size
            )
            created = await run_in_threadpool(
                db.create_campaign,
                campaign_id,
                clean_name,
                description,
                taxonomy,
                image_records,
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
    def admin_toggle_campaign(
        campaign_id: str, req: CampaignStatusRequest
    ) -> dict[str, Any]:
        cid = _validate_optional_campaign_id(campaign_id)
        if not cid or not db.set_campaign_active(cid, req.is_active):
            raise HTTPException(status_code=404, detail="Campaign not found.")
        return {"ok": True, "campaign_id": cid, "is_active": req.is_active}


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
    _register_export_routes(router, cfg, db, require_admin)
    return router
