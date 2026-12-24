"""FastAPI application factory."""

from __future__ import annotations

import logging
import os
import time
from contextlib import asynccontextmanager
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db as dbmod
from .api import (
    admin, auth_routes, compare as compare_api, coverage as coverage_api, daily as daily_api, dashboard, detections, documents, mfa_routes, montages, notifications,
    phrases, reports, search, studies, videos,
)
from .capacity import LimitRequests, at_once
from .config import get_settings
from .locations import load_locations
from .reporting import backfill_search_text
from . import catalog, quietlog
from .scanner import Scanner

log = logging.getLogger("openviewer")
access_log = logging.getLogger("openviewer.access")

CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)


def create_app(start_scanner: bool | None = None) -> FastAPI:
    settings = get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        dbmod.init_engine(settings.database_url, settings.db_connections)
        dbmod.ensure_schema(settings.auto_migrate)
        with dbmod.session_factory()() as db:
            n = backfill_search_text(db)  # reports written before search existed
            listed = catalog.backfill(db)  # studies saved before the list used these columns
        if n:
            log.info("search text added to %d report(s)", n)
        if listed:
            log.info("list columns added to %d stud%s", listed, "y" if listed == 1 else "ies")
        app.state.locations = load_locations(settings.locations_file)
        app.state.scanner = None
        run = settings.scanner_enabled if start_scanner is None else start_scanner
        if run:
            app.state.scanner = Scanner(dbmod.session_factory, app.state.locations, settings.scan_interval_seconds)
            app.state.scanner.start()
        log.info("started: %d location(s), auth=%s", len(app.state.locations),
                 "cognito" if settings.cognito_configured else ("dev" if settings.dev_auth_enabled else "none"))
        yield
        if app.state.scanner:
            app.state.scanner.stop()

    docs = settings.environment != "production"
    app = FastAPI(
        title="OpenViewer",
        lifespan=lifespan,
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if docs else None,
    )

    # Added first, so it runs inside the one below: the access log then includes the time a request waited.
    app.add_middleware(LimitRequests, limit=at_once(settings.db_connections))

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        t0 = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            log.exception("unhandled error on %s %s", request.method, quote(request.scope["path"]))
            response = JSONResponse({"detail": "internal error"}, status_code=500)
        h = response.headers
        h["Content-Security-Policy"] = CSP
        h["X-Content-Type-Options"] = "nosniff"
        h["X-Frame-Options"] = "DENY"
        h["Referrer-Policy"] = "no-referrer"
        h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        h["Cross-Origin-Opener-Policy"] = "same-origin"
        h["Cross-Origin-Resource-Policy"] = "same-origin"
        if settings.cookie_secure:
            h["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
        # The path as routed: request.url is rebuilt from the Host header, which the sender chooses.
        path = request.scope["path"]
        if path.startswith(("/api/", "/auth/")):
            h["Cache-Control"] = "no-store"  # PHI must not be cached by browsers or proxies
            h["Pragma"] = "no-cache"
        # Query strings are not logged: they can contain patient search terms.
        access_log.info("%s %s %d %.0fms", request.method, quote(path), response.status_code, (time.perf_counter() - t0) * 1000)
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request: Request, exc: RequestValidationError):
        # The rejected input is not echoed back. The sender already has it, and it
        # may not be valid JSON (an infinite number), which used to end in a 500.
        errors = [{"loc": list(e.get("loc", ())), "msg": str(e.get("msg", "")), "type": str(e.get("type", ""))} for e in exc.errors()]
        return JSONResponse({"detail": errors}, status_code=422)

    app.include_router(auth_routes.router)
    app.include_router(mfa_routes.router)
    app.include_router(studies.router)
    app.include_router(admin.router)
    app.include_router(montages.router)
    app.include_router(detections.router)
    app.include_router(reports.router)
    app.include_router(documents.router)
    app.include_router(dashboard.router)
    app.include_router(notifications.router)
    app.include_router(videos.router)
    app.include_router(search.router)
    app.include_router(compare_api.router)
    app.include_router(phrases.router)
    app.include_router(coverage_api.router)
    app.include_router(daily_api.router)

    @app.get("/healthz", include_in_schema=False)
    async def healthz():  # async: answered even when every worker thread is busy
        return {"ok": True}

    static = settings.static_dir
    if static and os.path.isdir(static):
        index = os.path.join(static, "index.html")
        if os.path.isdir(os.path.join(static, "assets")):
            app.mount("/assets", StaticFiles(directory=os.path.join(static, "assets")), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith(("api/", "auth/")):
                return JSONResponse({"detail": "not found"}, status_code=404)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


quietlog.install()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
app = create_app()
