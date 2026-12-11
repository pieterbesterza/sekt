"""Sign-in (Firebase Auth ID tokens), email verification, the consent gate, suspensions, admin checks and rate limits.

Every API call carries `Authorization: Bearer <Firebase ID token>`. There are no session cookies, so there is no
CSRF surface. Tests use SEKT_AUTH=test with tokens of the form "test:<uid>:<email>[:unverified]".
"""
from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request

from . import store
from .config import PRIVACY_VERSION, TERMS_VERSION, settings
from .store import USERS, db, now_iso

_firebase_ready = False
_fb_lock = threading.Lock()


@dataclass
class Identity:
    uid: str
    email: str
    email_verified: bool
    name: str
    provider: str


def _verify_firebase(token: str) -> Identity:
    global _firebase_ready
    import firebase_admin
    from firebase_admin import auth as fb_auth

    with _fb_lock:
        if not _firebase_ready:
            if not firebase_admin._apps:
                firebase_admin.initialize_app(options={"projectId": settings.gcp_project})
            _firebase_ready = True
    try:
        claims = fb_auth.verify_id_token(token, check_revoked=False, clock_skew_seconds=10)
    except Exception as e:  # noqa: BLE001 - any verification failure is a 401
        raise HTTPException(401, "Your sign-in expired. Please sign in again.") from e
    return Identity(uid=claims["uid"], email=(claims.get("email") or "").lower(),
                    email_verified=bool(claims.get("email_verified")), name=claims.get("name") or "",
                    provider=(claims.get("firebase") or {}).get("sign_in_provider", ""))


def _verify_test(token: str) -> Identity:
    parts = token.split(":")
    if len(parts) < 3 or parts[0] != "test":
        raise HTTPException(401, "bad test token")
    return Identity(uid=parts[1], email=parts[2].lower(), email_verified=not (len(parts) > 3 and parts[3] ==
                                                                             "unverified"),
                    name=parts[1], provider="password")


def identity(request: Request) -> Identity:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(401, "Please sign in")
    token = header[7:].strip()
    return _verify_test(token) if settings.auth_mode == "test" else _verify_firebase(token)


def ensure_user(ident: Identity) -> dict:
    """Create the user record on first sign-in; keep email/verification in sync."""
    u = db().get(USERS, ident.uid)
    # verified by Firebase (Google sign-in, or the token caught up) or by our emailed code for this exact address
    verified = ident.email_verified or bool(u and ident.email and u.get("code_verified_email") == ident.email)
    if u is None:
        u = db().put(USERS, ident.uid, {
            "email": ident.email, "name": ident.name, "provider": ident.provider, "created_at": now_iso(),
            "email_verified": verified, "consent": None, "plan": "free", "settings": {"model": settings.default_model},
            "strikes": 0, "suspended": False, "signup_day": now_iso()[:10],
        })
        audit(ident.uid, "account.created", {"provider": ident.provider})
    elif u.get("email_verified") != verified or u.get("email") != ident.email:
        db().update(USERS, ident.uid, {"email_verified": verified, "email": ident.email})
        u.update(email_verified=verified, email=ident.email)
    u["is_admin"] = ident.email in settings.admin_emails and verified
    return u


def signed_in(request: Request) -> dict:
    """Any signed-in user, even before accepting terms (used by /me and the consent page)."""
    u = ensure_user(identity(request))
    request.state.uid = u["id"]
    from . import lifecycle  # noqa: PLC0415

    lifecycle.touch(u)  # last_seen_at / active_day for lifecycle emails (at most one write a minute)
    return u


def consent_ok(u: dict) -> bool:
    c = u.get("consent") or {}
    return c.get("terms_version") == TERMS_VERSION and c.get("privacy_version") == PRIVACY_VERSION


def current_user(u: dict = Depends(signed_in)) -> dict:
    """A signed-in user who may use the app: verified email, current terms accepted, not suspended."""
    if u.get("suspended"):
        raise HTTPException(403, "This account is suspended. Contact support@sektvideo.com.")
    if settings.require_verified_email and not u.get("email_verified"):
        raise HTTPException(403, "Please verify your email address first (check your inbox and spam folder).")
    if not consent_ok(u):
        raise HTTPException(428, "Please accept the current Terms of Use and Privacy Policy.")
    return u


def admin_user(u: dict = Depends(current_user)) -> dict:
    if not u.get("is_admin"):
        raise HTTPException(404, "Not found")
    return u


def audit(uid: str, action: str, data: dict | None = None, ip: str = "") -> None:
    db().put(store.AUDIT, store.new_id(), {"uid": uid, "action": action, "data": data or {}, "ip": ip,
                                          "created_at": now_iso()})


class RateLimiter:
    """In-memory sliding window per key (per instance; fine at 2 instances)."""

    def __init__(self) -> None:
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def hit(self, key: str, limit: int, window: float) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] > window:
                q.popleft()
            if len(q) >= limit:
                retry = int(window - (now - q[0])) + 1
                raise HTTPException(429, f"Too many requests. Try again in {retry}s.",
                                    headers={"Retry-After": str(retry)})
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd and settings.backend == "gcp":
        # Google's front end APPENDS the address it saw, so only the last entry is trustworthy. Everything before
        # it comes from the client and can be forged (it was used for per-IP limits on sign-up credits and forms).
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "?"
