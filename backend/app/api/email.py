"""Lifecycle email endpoints (lifecycle.py): one-click unsubscribe (no sign-in; the link is HMAC-signed) and the
sweep Cloud Scheduler calls every few hours."""
from __future__ import annotations

from html import escape

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from .. import lifecycle, mailer
from ..config import settings
from ..security import limiter, client_ip
from .internal import _check_oidc

router = APIRouter(tags=["email"])


class UnsubIn(BaseModel):
    u: str
    k: str
    s: str


def _label(kind: str) -> str:
    return "all SEKT emails like this" if kind == "all" else f"“{lifecycle.KINDS.get(kind, ('these',))[0]}” emails"


@router.get("/api/email/unsubscribe/check")
def check(u: str = Query(...), k: str = Query(...), s: str = Query(...)) -> dict:
    """For the /unsubscribe page: is the link good, and what does it stop?"""
    from ..crypto import verify  # noqa: PLC0415

    ok = (k in lifecycle.KINDS or k == "all") and verify(s, "unsubscribe", u, k)
    return {"ok": ok, "kind": k, "label": lifecycle.KINDS[k][0] if k in lifecycle.KINDS else "All lifecycle emails"}


@router.post("/api/email/unsubscribe")
async def unsubscribe(request: Request, u: str = Query(""), k: str = Query(""), s: str = Query("")) -> dict:
    """RFC 8058 one-click (mail clients POST the List-Unsubscribe URL) and the /unsubscribe page (JSON body)."""
    limiter.hit(f"unsub:{client_ip(request)}", 60, 3600)
    if not (u and k and s) and request.headers.get("content-type", "").startswith("application/json"):
        body = UnsubIn.model_validate(await request.json())
        u, k, s = body.u, body.k, body.s
    if not lifecycle.unsubscribe(u, k, s):
        raise HTTPException(400, "This unsubscribe link isn't valid. Change your emails in Settings instead.")
    return {"ok": True, "kind": k}


@router.get("/api/email/unsubscribe", response_class=HTMLResponse)
def unsubscribe_page(u: str = Query(""), k: str = Query(""), s: str = Query("")) -> HTMLResponse:
    """Someone opened the List-Unsubscribe URL in a browser: confirm with one button (a GET never changes anything,
    so link scanners can't unsubscribe people)."""
    q = lifecycle.unsubscribe_query(u, k) if u and k else ""
    form = (f'<tr><td style="padding:4px 28px 26px"><form method="post" action="/api/email/unsubscribe?{escape(q)}">'
            f'<input type="hidden" name="x" value="1"><button style="background:#f2f2f3;color:#0b0b0c;border:0;'
            f'border-radius:6px;padding:12px 20px;font-weight:700;font-size:14px;cursor:pointer">Unsubscribe</button>'
            f'</form></td></tr>') if q and s == lifecycle.unsubscribe_token(u, k) else ""
    html = mailer.layout(f"Stop {_label(k)}?" if form else "This link isn't valid",
                         ["You can switch each kind of email on or off in Settings any time."] if form else
                         ["Change your emails in SEKT's Settings instead."], extra=form,
                         footer=f'<a href="{settings.site_url}/settings" style="color:{mailer.ACCENT}">Email settings</a>')
    return HTMLResponse(html)


@router.post("/internal/lifecycle")
def sweep(request: Request) -> dict:
    """Cloud Scheduler, every few hours (OIDC token for the SEKT service account, audience = the API's URL)."""
    if settings.backend == "gcp":
        _check_oidc(request, audience=settings.public_api)
    return lifecycle.sweep()
