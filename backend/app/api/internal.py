"""Worker entry point for Cloud Tasks. The worker service is private: Cloud Run IAM only lets the SEKT service
account invoke it, and we additionally verify the OIDC token's audience and email."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request

from .. import jobs
from ..config import settings
from ..store import JOBS, db

log = logging.getLogger(__name__)
router = APIRouter(tags=["internal"], include_in_schema=False)


def _check_oidc(request: Request, audience: str | None = None) -> None:
    from google.auth.transport import requests as g_requests
    from google.oauth2 import id_token

    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "missing token")
    try:
        claims = id_token.verify_oauth2_token(header[7:], g_requests.Request(), audience=audience or settings.worker_url)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(401, "bad token") from e
    if claims.get("email") != settings.service_account:
        raise HTTPException(403, "wrong caller")


@router.post("/internal/run/{job_id}")
def run_job(job_id: str, request: Request) -> dict:
    if settings.role not in ("worker", "all"):
        raise HTTPException(404, "Not found")
    if settings.backend == "gcp":
        _check_oidc(request)
    job = jobs.claim(job_id)
    if job is None:  # already running/finished (duplicate delivery) or canceled: acknowledge
        cur = db().get(JOBS, job_id) or {}
        return {"skipped": True, "status": cur.get("status")}
    jobs.run_one(job)
    return {"ok": True}
