"""Encryption for secrets users give us (their Anthropic API keys).

AES-256-GCM with a 32-byte master key (Secret Manager in production, .private/master_key locally). The user's id is
bound in as associated data, so a ciphertext copied onto another account won't decrypt.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings

VERSION = b"v1"


def encrypt(plaintext: str, uid: str) -> str:
    nonce = os.urandom(12)
    ct = AESGCM(settings.master_key).encrypt(nonce, plaintext.encode(), VERSION + uid.encode())
    return (VERSION + b"." + base64.urlsafe_b64encode(nonce + ct)).decode()


def decrypt(token: str, uid: str) -> str:
    version, _, body = token.encode().partition(b".")
    if version != VERSION:
        raise ValueError("unknown key format")
    raw = base64.urlsafe_b64decode(body)
    return AESGCM(settings.master_key).decrypt(raw[:12], raw[12:], VERSION + uid.encode()).decode()


def sign(*parts: str) -> str:
    msg = "|".join(parts).encode()
    return hmac.new(settings.app_secret.encode(), msg, hashlib.sha256).hexdigest()[:32]


def verify(sig: str, *parts: str) -> bool:
    return hmac.compare_digest(sig, sign(*parts))
