"""FastAPI application factory and bare-metal entrypoint."""

from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import STATIC_DIR, Settings, env_int
from app.db import Database
from app.history import HistoryError
from app.routes_admin import build_admin_router
from app.routes_labeler import build_labeler_router
from app.security import LoginRateLimiter

logger = logging.getLogger(__name__)

CSP_HEADER = (
    "default-src 'self'; img-src 'self' data: blob:; style-src 'self'; "
    "script-src 'self'; object-src 'none'; form-action 'self'; "
    "frame-ancestors 'none'; base-uri 'self'"
)


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or Settings.from_env()
    roots = [cfg.tmp_dir, cfg.campaigns_dir, cfg.backups_dir, cfg.journal_path.parent]
    if any(p.is_symlink() or p.parent != cfg.data_dir for p in roots) or len(
        set(roots)
    ) != len(roots):
        raise RuntimeError(
            "Storage directories must be distinct direct children of the data root."
        )
    db = Database(
        db_path=cfg.db_path,
        journal_path=cfg.journal_path,
        backups_dir=cfg.backups_dir,
        backup_every_n_saves=cfg.backup_every_n_saves,
        max_backups=cfg.max_backups,
    )
    rate_limiter = LoginRateLimiter()

    @asynccontextmanager
    async def lifespan(app):
        stop = asyncio.Event()

        async def supervise():
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=60)
                except TimeoutError:
                    try:
                        await asyncio.to_thread(db.supervise)
                    except Exception:
                        logger.exception("Background supervision cycle failed")

        task = asyncio.create_task(supervise())
        try:
            yield
        finally:
            stop.set()
            await task

    app = FastAPI(
        lifespan=lifespan,
        title="Rural EU Image Labeling Tool",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = cfg
    app.state.db = db

    @app.exception_handler(HistoryError)
    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def unavailable(request, exc):
        logger.error("Storage failure", exc_info=exc)
        return JSONResponse(
            {"detail": "Storage unavailable. Retain edits and retry."}, status_code=503
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        messages = [".".join(map(str, e["loc"])) + " " + e["msg"] for e in exc.errors()]
        return JSONResponse({"detail": " | ".join(messages)}, status_code=422)

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", CSP_HEADER)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"}
        )

    @app.get("/favicon.ico", include_in_schema=False)
    def serve_favicon() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "favicon.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.get("/admin", include_in_schema=False)
    def serve_admin() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "admin.html", headers={"Cache-Control": "no-cache"}
        )

    app.include_router(build_labeler_router(cfg, db))
    app.include_router(build_admin_router(cfg, db, rate_limiter))
    return app


def run_server() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    cfg = Settings.from_env()
    if cfg.admin_token_generated:
        logger.info(
            "Generated initial admin token in %s (chmod 600).",
            cfg.data_dir / ".admin_token",
        )
    host = os.environ.get("LABELER_HOST", "").strip() or "127.0.0.1"
    port = env_int("LABELER_PORT", 8765, minimum=1)
    uvicorn.run(
        create_app(cfg),
        host=host,
        port=port,
        workers=1,
        proxy_headers=False,
        log_level="info",
    )


if __name__ == "__main__":
    run_server()
