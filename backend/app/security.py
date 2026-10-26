"""Passwords, sessions, CSRF and rate limits."""
from __future__ import annotations

import secrets
import threading
import time
from collections import defaultdict, deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from .db import User, get_session

_ph = PasswordHasher()
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def hash_password(pw: str) -> str:
    return _ph.hash(pw)


def verify_password(hashed: str, pw: str) -> bool:
    try:
        return _ph.verify(hashed, pw)
    except (VerificationError, InvalidHashError):
        return False


# A fixed dummy hash so login timing doesn't reveal whether an email exists.
_DUMMY = _ph.hash("not-a-real-password-" + secrets.token_hex(8))


def dummy_verify() -> None:
    verify_password(_DUMMY, "x")


def login_session(request: Request, user: User) -> None:
    request.session.clear()
    request.session["uid"] = user.id
    request.session["csrf"] = secrets.token_urlsafe(24)
    request.session["t"] = int(time.time())


def csrf_token(request: Request) -> str:
    tok = request.session.get("csrf")
    if not tok:
        tok = secrets.token_urlsafe(24)
        request.session["csrf"] = tok
    return tok


def check_csrf(request: Request) -> None:
    if request.method in SAFE_METHODS:
        return
    sent = request.headers.get("x-csrf-token", "")
    expected = request.session.get("csrf", "")
    if not expected or not secrets.compare_digest(sent, expected):
        raise HTTPException(403, "CSRF check failed. Reload the page and try again.")


def current_user(request: Request, s: Session = Depends(get_session)) -> User:
    uid = request.session.get("uid")
    if not uid:
        raise HTTPException(401, "Please log in")
    user = s.get(User, uid)
    if not user:
        request.session.clear()
        raise HTTPException(401, "Please log in")
    check_csrf(request)
    return user


class RateLimiter:
    """In-memory sliding window per key. (Swap for Redis/Memorystore when there's more than one server.)"""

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
                raise HTTPException(429, f"Too many attempts. Try again in {retry}s.",
                                    headers={"Retry-After": str(retry)})
            q.append(now)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


limiter = RateLimiter()


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"
