"""Emails to the SEKT admins when something needs a person (a payment to refund, a failed grant)."""
from __future__ import annotations

import html
import logging
import threading

from . import mailer
from .config import settings

log = logging.getLogger(__name__)


def admin_alert(subject: str, lines: list[str]) -> None:
    """Best effort and in the background: a mail problem must never fail the request that raised the alert."""
    to = [e for e in settings.admin_emails if e]
    if not to or settings.mail not in ("smtp", "log"):
        log.warning("admin alert not emailed (mail not set up): %s", subject)
        return
    text = "\n".join(lines) + "\n\nOpen the admin page: https://sektvideo.com/admin\n"
    body = "".join(f"<p style='margin:0 0 8px'>{html.escape(x)}</p>" for x in lines)
    page = (f"<!doctype html><html><body style='font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#1b1f33'>"
            f"<h2 style='margin:0 0 12px'>{html.escape(subject)}</h2>{body}"
            f"<p><a href='https://sektvideo.com/admin'>Open the admin page</a></p></body></html>")

    def go() -> None:
        for addr in to:
            try:
                mailer.send(addr, f"[SEKT admin] {subject}", text, page)
            except Exception:  # noqa: BLE001
                log.exception("admin alert to %s failed", addr)

    if settings.mail == "log":
        go()  # tests read the outbox straight away
    else:
        threading.Thread(target=go, daemon=True).start()
