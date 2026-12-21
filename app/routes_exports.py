"""Administrator downloads of research data, audit events and hot snapshots."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, StreamingResponse
from starlette.background import BackgroundTask

from app.config import Settings
from app.db import Database
from app.exports import (
    build_json_export_bytes,
    build_parquet_export_bytes,
    stream_events,
)
from app.routes_media import CAMPAIGN_ID_RE


def validate_optional_campaign_id(campaign_id: str | None) -> str | None:
    if not campaign_id:
        return None
    clean = campaign_id.strip()
    if not CAMPAIGN_ID_RE.match(clean):
        raise HTTPException(status_code=400, detail="Invalid campaign_id parameter.")
    return clean


def register_export_routes(
    router: APIRouter,
    cfg: Settings,
    db: Database,
    require_admin: Callable[[Request], None],
) -> None:
    @router.get("/api/admin/export/json", dependencies=[Depends(require_admin)])
    def admin_export_json(
        include_drafts: bool = False, campaign_id: str | None = Query(default=None)
    ) -> Response:
        cid = validate_optional_campaign_id(campaign_id)
        suffix = cid or "all_campaigns"
        return Response(
            content=build_json_export_bytes(
                db, campaign_id=cid, include_drafts=include_drafts
            ),
            media_type="application/json; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rural_labels_{suffix}.json"'
            },
        )

    @router.get("/api/admin/export/parquet", dependencies=[Depends(require_admin)])
    def admin_export_parquet(
        include_drafts: bool = False, campaign_id: str | None = Query(default=None)
    ) -> Response:
        cid = validate_optional_campaign_id(campaign_id)
        suffix = cid or "all_campaigns"
        return Response(
            content=build_parquet_export_bytes(
                db, campaign_id=cid, include_drafts=include_drafts
            ),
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
        cid = validate_optional_campaign_id(campaign_id)
        suffix = cid or "all_campaigns"
        return StreamingResponse(
            content=stream_events(db, campaign_id=cid),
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
