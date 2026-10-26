"""Email verification by 6-digit code (instead of Firebase's link). The user can't use the app until it's verified.

Codes are stored as an HMAC, expire after 15 minutes and allow 5 wrong tries. On success the Firebase account is marked
verified too, so the next ID token carries email_verified=true.
"""
from __future__ import annotations

import logging
import secrets
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import mailer
from ..config import settings
from ..crypto import sign, verify
from ..security import audit, client_ip, limiter, signed_in
from ..store import EMAIL_CODES, USERS, db, now_iso
from .account import user_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/verify", tags=["verify"])

CODE_TTL = 15 * 60
RESEND_AFTER = 45
MAX_TRIES = 5


def _hash(uid: str, email: str, code: str) -> str:
    return sign("email-code", uid, email, code)


class SendIn(BaseModel):
    resend: bool = False


@router.post("/send")
def send_code(body: SendIn, request: Request, u: dict = Depends(signed_in)) -> dict:
    if u.get("email_verified"):
        return {"sent": False, "verified": True}
    if settings.verify_mode != "code":
        raise HTTPException(409, "Verification codes aren't switched on; use the link we emailed you.")
    uid, now = u["id"], time.time()
    rec = db().get(EMAIL_CODES, uid)
    live = rec and rec.get("email") == u["email"] and rec.get("expires_at", 0) > now
    if live and not body.resend:  # page reloads don't send another email
        return {"sent": False, "email": u["email"], "retry_in": max(0, int(rec["sent_at"] + RESEND_AFTER - now))}
    if live and now - rec.get("sent_at", 0) < RESEND_AFTER:
        wait = int(rec["sent_at"] + RESEND_AFTER - now) + 1
        raise HTTPException(429, f"Please wait {wait}s before asking for another code.", headers={"Retry-After": str(wait)})
    limiter.hit(f"verify-send:{uid}", 6, 3600)
    code = f"{secrets.randbelow(10**6):06d}"
    db().put(EMAIL_CODES, uid, {"email": u["email"], "hash": _hash(uid, u["email"], code), "sent_at": now,
                                "expires_at": now + CODE_TTL, "tries": 0})
    try:
        mailer.send(u["email"], *mailer.verification_email(code))
    except mailer.MailError as e:
        db().delete(EMAIL_CODES, uid)
        raise HTTPException(503, str(e)) from e
    audit(uid, "verify.code_sent", {}, client_ip(request))
    return {"sent": True, "email": u["email"], "retry_in": RESEND_AFTER}


class CheckIn(BaseModel):
    code: str = Field(min_length=1, max_length=20)


@router.post("/check")
def check_code(body: CheckIn, request: Request, u: dict = Depends(signed_in)) -> dict:
    if u.get("email_verified"):
        return {"user": user_out(u)}
    uid = u["id"]
    limiter.hit(f"verify-check:{uid}", 10, 600)
    code = "".join(ch for ch in body.code if ch.isdigit())
    rec = db().get(EMAIL_CODES, uid)
    if not rec or rec.get("email") != u["email"] or rec.get("expires_at", 0) < time.time():
        raise HTTPException(400, "That code has expired. Send a new one.")
    if rec.get("tries", 0) >= MAX_TRIES:
        raise HTTPException(400, "Too many wrong tries. Send a new code.")
    if len(code) != 6 or not verify(rec["hash"], "email-code", uid, u["email"], code):
        def bump(d: dict | None) -> dict | None:
            return d and {**d, "tries": d.get("tries", 0) + 1}
        rec = db().transact_update(EMAIL_CODES, uid, bump) or rec
        left = MAX_TRIES - rec.get("tries", 0)
        raise HTTPException(400, f"That code isn't right. {left} {'try' if left == 1 else 'tries'} left."
                            if left > 0 else "Too many wrong tries. Send a new code.")
    db().delete(EMAIL_CODES, uid)
    if settings.auth_mode == "firebase":
        try:
            from firebase_admin import auth as fb_auth
            fb_auth.update_user(uid, email_verified=True)
        except Exception:  # noqa: BLE001 - our own record below still counts as verified
            log.exception("could not mark firebase user %s verified", uid)
    db().update(USERS, uid, {"email_verified": True, "code_verified_email": u["email"],
                             "email_verified_at": now_iso()})
    audit(uid, "verify.email_verified", {"method": "code"}, client_ip(request))
    u.update(email_verified=True, code_verified_email=u["email"])
    return {"user": user_out(u)}
