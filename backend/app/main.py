"""FastAPI app: API + the built frontend, bound to 127.0.0.1 by default."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import services  # noqa: F401 - registers job handlers
from .api import auth, editor, projects
from .config import ROOT, settings
from .db import init_db
from .jobs import start_workers, stop_workers

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("m007")
FRONTEND = ROOT / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if app.state.workers:
        start_workers()
    yield
    stop_workers()


def create_app(workers: bool = True) -> FastAPI:
    app = FastAPI(title="mission-007", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.state.workers = workers
    app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="m007_session",
                       max_age=14 * 24 * 3600, same_site="lax", https_only=settings.secure_cookies)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline' "
            "https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; script-src 'self'; "
            "connect-src 'self'; frame-ancestors 'none'")
        return resp

    app.include_router(auth.router)
    app.include_router(projects.router)
    app.include_router(editor.router)

    @app.get("/api/health")
    def health() -> dict:
        from .media.ffmpeg import available
        return {"ok": True, "ffmpeg": available()}

    @app.exception_handler(404)
    async def not_found(request: Request, exc):  # noqa: ANN001
        if request.url.path.startswith("/api/"):
            detail = getattr(exc, "detail", "Not found")
            return JSONResponse({"detail": detail}, status_code=404)
        index = FRONTEND / "index.html"
        if index.exists():  # SPA routing: unknown paths load the app
            return FileResponse(index)
        return JSONResponse({"detail": "Frontend not built. Run ./run"}, status_code=404)

    if (FRONTEND / "assets").exists():
        app.mount("/assets", StaticFiles(directory=FRONTEND / "assets"), name="assets")

    @app.get("/")
    def root():
        index = FRONTEND / "index.html"
        if index.exists():
            return FileResponse(index)
        return JSONResponse({"detail": "Frontend not built. Run ./run"})

    for name in ("favicon.svg", "logo.svg"):
        path = FRONTEND / name
        if path.exists():
            app.add_api_route(f"/{name}", lambda p=path: FileResponse(p), include_in_schema=False)
    return app


app = create_app()
