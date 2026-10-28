"""HMAC signatures for short-lived media links and verification codes (keyed with the app secret)."""
from __future__ import annotations

import hashlib
import hmac

from .config import settings


def sign(*parts: str) -> str:
    msg = "|".join(parts).encode()
    return hmac.new(settings.app_secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def verify(sig: str, *parts: str) -> bool:
    # bytes: compare_digest raises on non-ASCII str, which turned a junk signature into a 500
    return hmac.compare_digest(sig.encode("utf-8", "replace"), sign(*parts).encode())
