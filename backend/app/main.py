"""FastAPI app. One image, two roles on Google Cloud:
  SEKT_ROLE=api     public API (sign-in required for everything except legal forms and health)
  SEKT_ROLE=worker  private job runner called by Cloud Tasks
  SEKT_ROLE=all     local development: API + in-process worker threads + the built frontend
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import growth, publishing, services  # noqa: F401 - registers job handlers
from .api import account, admin, advent, billing, creators, editor, email, internal, legal, media, play, projects, publish, referrals, showcase, studio, support, tools, verify
from .config import ROOT, settings
from .jobs import start_local_workers, stop_workers
from .store import init_store

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("sekt")
FRONTEND = ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_store(app.state.store)
    if app.state.workers and settings.backend == "local":
        start_local_workers()
    yield
    stop_workers()


def create_app(workers: bool = True, store=None) -> FastAPI:  # noqa: ANN001
    app = FastAPI(title="SEKT", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.workers = workers
    app.state.store = store
    app.add_middleware(CORSMiddleware, allow_origins=settings.public_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type"], max_age=3600)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        if settings.backend == "gcp":
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        if request.url.path.startswith("/api/") and "cache-control" not in resp.headers:
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/api/health")
    def health() -> JSONResponse:
        """Also checks the files the app ships with, so a deploy that left one out fails loudly (deploy.sh)."""
        from . import credits
        from .media.ffmpeg import available
        from .music import MANIFEST
        missing = [p.name for p in (credits.DISPOSABLE_LIST, MANIFEST, services.BADGE) if not p.exists()]
        ok = not missing
        return JSONResponse({"ok": ok, "ffmpeg": available(), "role": settings.role, "backend": settings.backend,
                             "missing_files": missing}, status_code=200 if ok else 500)

    if settings.role in ("api", "all"):
        for r in (account.router, verify.router, billing.router, play.router, projects.router, editor.router, studio.router, support.router, referrals.router, creators.router, advent.router,
                  media.router, legal.router, showcase.router, admin.router, email.router, tools.router, publish.router, studio.card_router):
            app.include_router(r)
    if settings.role in ("worker", "all"):
        app.include_router(internal.router)

    if settings.role == "all":  # local development serves the built frontend too
        @app.exception_handler(404)
        async def not_found(request: Request, exc):  # noqa: ANN001
            if request.url.path.startswith("/api/"):
                return JSONResponse({"detail": getattr(exc, "detail", "Not found")}, status_code=404)
            index = FRONTEND / "index.html"
            if index.exists():  # SPA routing
                return FileResponse(index)
            return JSONResponse({"detail": "Frontend not built. Run ./run"}, status_code=404)

        # every folder the build ships (assets, landing media, ...), like Firebase Hosting serves them in production
        for folder in (sorted(FRONTEND.iterdir()) if FRONTEND.exists() else []):
            if folder.is_dir():
                app.mount(f"/{folder.name}", StaticFiles(directory=folder), name=f"static-{folder.name}")

        @app.get("/")
        def root():
            index = FRONTEND / "index.html"
            return FileResponse(index) if index.exists() else JSONResponse({"detail": "Frontend not built"})

        for path in FRONTEND.glob("*"):
            if path.is_file() and path.name != "index.html":
                app.add_api_route(f"/{path.name}", lambda p=path: FileResponse(p), include_in_schema=False)
    return app


app = create_app()
