"""Push notifications to the Android app (Firebase Cloud Messaging): "your video is ready" and friends.

The app registers its device token after the person allows notifications (POST /api/account/push-token); the
worker calls notify() when something they're waiting for finishes. Tokens live on the user record (at most 5
devices) and are dropped when FCM says they're gone. Locally (no Firebase) it only logs.
"""
from __future__ import annotations

import logging
import threading

from .config import settings
from .store import USERS, db

log = logging.getLogger(__name__)
MAX_DEVICES = 5
_lock = threading.Lock()


def save_token(uid: str, token: str) -> None:
    u = db().get(USERS, uid) or {}
    tokens = [t for t in (u.get("push_tokens") or []) if t != token]
    db().update(USERS, uid, {"push_tokens": (tokens + [token])[-MAX_DEVICES:]})


def _app():
    import firebase_admin

    with _lock:
        if not firebase_admin._apps:
            firebase_admin.initialize_app(options={"projectId": settings.gcp_project})


def notify(uid: str, title: str, body: str, project_id: str = "", kind: str = "") -> int:
    """Sends to every device of this person. Returns how many accepted it. Never raises: a missed notification
    must not fail the job that triggered it."""
    u = db().get(USERS, uid) or {}
    tokens = list(u.get("push_tokens") or [])
    if not tokens:
        return 0
    if settings.backend != "gcp":
        log.info("push (local, not sent) to %s: %s / %s", uid, title, body)
        return 0
    try:
        _app()
        from firebase_admin import messaging

        msg = messaging.MulticastMessage(
            tokens=tokens,
            notification=messaging.Notification(title=title, body=body),
            data={"project_id": project_id, "kind": kind},
            android=messaging.AndroidConfig(priority="high", notification=messaging.AndroidNotification(
                channel_id="renders", icon="ic_stat_sekt", color="#88C5EC", tag=f"{kind}:{project_id}")),
        )
        res = messaging.send_each_for_multicast(msg)
        gone = [t for t, r in zip(tokens, res.responses)
                if not r.success and type(r.exception).__name__ in ("UnregisteredError", "SenderIdMismatchError")]
        if gone:
            db().update(USERS, uid, {"push_tokens": [t for t in tokens if t not in gone]})
        return res.success_count
    except Exception:  # noqa: BLE001
        log.exception("push failed for %s", uid)
        return 0
