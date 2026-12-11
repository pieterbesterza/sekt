"""HMAC signatures for short-lived media links and verification codes, and encryption for tokens we must keep (the
publishing accounts' OAuth tokens). Both are keyed with the app secret."""
from __future__ import annotations

import hashlib
import base64
import hmac
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken

from .config import settings


def sign(*parts: str) -> str:
    msg = "|".join(parts).encode()
    return hmac.new(settings.app_secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def verify(sig: str, *parts: str) -> bool:
    # bytes: compare_digest raises on non-ASCII str, which turned a junk signature into a 500
    return hmac.compare_digest(sig.encode("utf-8", "replace"), sign(*parts).encode())


@lru_cache(maxsize=4)
def _fernet(secret: str) -> Fernet:
    key = hashlib.sha256(f"sekt-token-box|{secret}".encode()).digest()  # its own key, never the signing one
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt(text: str) -> str:
    """AES (Fernet: AES-128-CBC plus an HMAC) of a secret we have to store, such as an OAuth refresh token."""
    return _fernet(settings.app_secret).encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    """Raises ValueError for anything that wasn't sealed by encrypt() with this app secret."""
    try:
        return _fernet(settings.app_secret).decrypt(token.encode()).decode()
    except (InvalidToken, ValueError) as e:
        raise ValueError("token can't be opened") from e
