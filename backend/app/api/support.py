"""The in-app support form: help requests and suggestions. Stored for the admin page; the team is emailed when
mail is set up."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from .. import mailer
from ..config import settings
from ..security import client_ip, limiter, signed_in
from ..store import SUPPORT, db, new_id, now_iso

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["support"])

TOPICS = {"support": "Help request", "suggestion": "Suggestion", "bug": "Bug report", "billing": "Billing"}


class SupportIn(BaseModel):
    kind: str = Field(pattern="^(support|suggestion|bug|billing)$")
    subject: str = Field(min_length=3, max_length=120)
    message: str = Field(min_length=10, max_length=4000)
    page: str = Field("", max_length=300)


@router.post("/support")
def submit(body: SupportIn, request: Request, u: dict = Depends(signed_in)) -> dict:
    ip = client_ip(request)
    limiter.hit(f"support:{u['id']}", 10, 3600)
    ref = new_id()[:8].upper()
    db().put(SUPPORT, ref, {"uid": u["id"], "email": u.get("email", ""), "name": u.get("name", ""),
                            "plan": u.get("plan", "free"), **body.model_dump(), "status": "received",
                            "ip": ip, "created_at": now_iso(), "notes": []})
    if settings.mail == "smtp" and settings.admin_emails:
        label = TOPICS[body.kind]
        text = f"{label} #{ref} from {u.get('email')} ({u.get('plan', 'free')})\n\n{body.subject}\n\n{body.message}"
        try:
            mailer.send(settings.admin_emails[0], f"[SEKT {label}] {body.subject}", text,
                        "<pre style='font:14px/1.5 sans-serif;white-space:pre-wrap'>" +
                        text.replace("&", "&amp;").replace("<", "&lt;") + "</pre>")
        except mailer.MailError:
            log.warning("support mail for %s not sent; it's in the admin page", ref)
    return {"ok": True, "reference": ref}


@router.get("/support")
def mine(u: dict = Depends(signed_in)) -> list[dict]:
    rows = sorted(db().query(SUPPORT, uid=u["id"]), key=lambda r: r["created_at"], reverse=True)[:20]
    return [{k: r.get(k) for k in ("id", "kind", "subject", "status", "created_at")} for r in rows]
