"""Account: profile, consent gate, AI model choice, storage usage, data export, deletion."""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import credits, lifecycle, push, samples, taste
from ..ai.anthropic_planner import MODELS
from ..config import PRIVACY_VERSION, TERMS_VERSION, settings
from ..jobs import request_cancel
from ..security import audit, client_ip, consent_ok, current_user, limiter, signed_in
from ..store import (ASSETS, CREDITS, EMAIL_CODES, EMAIL_LOG, EXPORTS, JOBS, MESSAGES, PAYMENTS, PROJECTS, PUBLISH_ACCOUNTS, PUBLISH_POSTS, SHARES, SHOWCASE, SUBSCRIPTIONS, SUPPORT, USAGE, USERS,
                     VERSIONS, db, now_iso)
from ..storage import CACHE_PREFIX, ORIGINAL_PREFIXES, chunk_prefix, storage
from ..plans import plan_for
from .common import export_out, user_storage_bytes

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["account"])


def user_out(u: dict) -> dict:
    return {
        "id": u["id"], "email": u["email"], "name": u.get("name") or u["email"].split("@")[0],
        "email_verified": u.get("email_verified", False), "is_admin": u.get("is_admin", False),
        "suspended": u.get("suspended", False), "consent_ok": consent_ok(u),
        "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION,
        "require_verified": settings.require_verified_email, "verify_mode": settings.verify_mode,
        "plan": plan_for(u).id, "can_checkout": settings.billing_enabled or u.get("is_admin", False) or (
            bool(u.get("email_verified")) and u.get("email", "").lower() in settings.billing_testers),
        "settings": {"model": credits.model_for(u), "tutorial": (u.get("settings") or {}).get("tutorial"),
                     "taste": _taste_out(u), "taste_limit": taste.rule_cap(u), "emails": lifecycle.prefs_out(u)},
        "sample_edit": bool(settings.anthropic_key) and samples.free_edit_open(u),  # first AI edit on the sample: free
        "ai_available": bool(settings.anthropic_key) or settings.planner == "claude_cli",
        "voice": _voice(u),
    }


def _voice(u: dict) -> dict:
    from .. import tts  # noqa: PLC0415
    return {**tts.allowance(u), "voices": [{"id": k, "name": v[1], "about": v[2]} for k, v in tts.VOICES.items()]}


def safe_balance(u: dict, ip: str) -> dict | None:
    """Credits for the account response. A credits problem must never stop someone signing in."""
    if not settings.anthropic_key:
        return None
    try:
        return credits.balance(u, ip)
    except Exception:  # noqa: BLE001
        log.exception("credits balance failed for %s", u.get("id"))
        return None


@router.get("/me")
def me(request: Request, u: dict = Depends(signed_in)) -> dict:
    out = user_out(u)
    out["credits"] = safe_balance(u, client_ip(request)) if consent_ok(u) else None
    return {"user": out, "models": [{"id": k, "label": MODELS[k][0], "credits": c}
                                    for k, c in credits.MODEL_COST.items()]}


class ConsentIn(BaseModel):
    accept_terms: bool
    accept_privacy: bool
    terms_version: str
    privacy_version: str


@router.post("/consent")
def consent(body: ConsentIn, request: Request, u: dict = Depends(signed_in)) -> dict:
    if not (body.accept_terms and body.accept_privacy):
        raise HTTPException(400, "You need to accept both documents to continue.")
    if body.terms_version != TERMS_VERSION or body.privacy_version != PRIVACY_VERSION:
        raise HTTPException(409, "The documents changed while you were reading. Reload and try again.")
    first = not u.get("consent") and not u.get("first_consent_at")  # a brand-new account, not a re-acceptance
    c = {"terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION,
         "at": now_iso(), "ip": client_ip(request), "user_agent": request.headers.get("user-agent", "")[:200]}
    db().update(USERS, u["id"], {"consent": c, **({"first_consent_at": c["at"]} if first else {})})
    audit(u["id"], "consent.accepted", {"terms": TERMS_VERSION, "privacy": PRIVACY_VERSION}, client_ip(request))
    u["consent"] = c
    out = user_out(u)
    out["credits"] = safe_balance(u, client_ip(request))
    return {"user": out, "new_account": first}  # the page reports a sign-up to Google Ads (with cookie consent)


def _taste_out(u: dict) -> list[dict]:
    """Saved preferences; on Free, ones past the limit (kept from a lapsed plan) are marked as not in use."""
    cap = taste.rule_cap(u)
    return [{"id": r.get("id"), "text": r.get("text", ""), "kind": r.get("kind"),
             "active": cap is None or i < cap} for i, r in enumerate(taste.rules(u))]


class TasteIn(BaseModel):
    text: str = Field(min_length=1, max_length=400)
    kind: str | None = Field(None, max_length=20)
    message_id: str | None = Field(None, max_length=64)  # the "Remember this?" card it came from


class TasteDismissIn(BaseModel):
    kind: str = Field(max_length=20)
    message_id: str | None = Field(None, max_length=64)


def _close_offer(u: dict, mid: str | None, saved: bool) -> None:
    """The card is answered: it doesn't come back when the chat reloads."""
    m = db().get(MESSAGES, mid) if mid else None
    if m and m.get("uid") == u["id"] and (m.get("data") or {}).get("remember"):
        db().update(MESSAGES, mid, {"data": {**m["data"], "remember": {**m["data"]["remember"],
                                                                        "done": "saved" if saved else "dismissed"}}})


@router.get("/taste")
def list_taste(u: dict = Depends(current_user)) -> dict:
    return {"rules": _taste_out(u), "limit": taste.rule_cap(u)}


@router.post("/taste")
def add_taste(body: TasteIn, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"taste:{u['id']}", 30, 600)
    try:
        rule = taste.add(u, body.text, body.kind)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    except taste.TasteLimit as e:
        raise HTTPException(403, str(e)) from e
    _close_offer(u, body.message_id, True)
    return {"rule": rule, "rules": _taste_out(u), "limit": taste.rule_cap(u)}


class TasteEditIn(BaseModel):
    text: str = Field(min_length=1, max_length=400)


@router.patch("/taste/{rid}")
def edit_taste(rid: str, body: TasteEditIn, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"taste:{u['id']}", 30, 600)
    try:
        taste.edit(u, rid, body.text)
    except KeyError as e:
        raise HTTPException(404, "No such preference") from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return {"rules": _taste_out(u), "limit": taste.rule_cap(u)}


@router.delete("/taste/{rid}")
def delete_taste(rid: str, u: dict = Depends(current_user)) -> dict:
    try:
        taste.remove(u, rid)
    except KeyError as e:
        raise HTTPException(404, "No such preference") from e
    return {"rules": _taste_out(u), "limit": taste.rule_cap(u)}


@router.post("/taste/dismiss")
def dismiss_taste(body: TasteDismissIn, u: dict = Depends(current_user)) -> dict:
    taste.dismiss(u, body.kind)
    _close_offer(u, body.message_id, False)
    return {"ok": True}


class SettingsIn(BaseModel):
    model: str | None = None
    name: str | None = Field(None, max_length=200)  # the display name ("Good morning, <name>")
    tutorial: Literal["active", "done", "skipped"] | None = None  # the first-video guide
    emails: dict[str, bool] | None = None  # lifecycle email kinds on/off (lifecycle.KINDS)


NAME_MAX = 60


def clean_name(raw: str) -> str:
    """One line of printable text, single spaces, at most NAME_MAX characters."""
    name = " ".join("".join(ch for ch in raw if ch.isprintable()).split())
    if not name:
        raise HTTPException(400, "Enter a name.")
    if len(name) > NAME_MAX:
        raise HTTPException(400, f"Names can be up to {NAME_MAX} characters.")
    return name


@router.patch("/settings")
def update_settings(body: SettingsIn, request: Request, u: dict = Depends(current_user)) -> dict:
    if body.name is not None:
        u["name"] = clean_name(body.name)
        db().update(USERS, u["id"], {"name": u["name"]})
    s = dict(u.get("settings") or {})
    if body.model is not None:
        if body.model not in credits.MODEL_COST:
            raise HTTPException(400, "Unknown model")
        s["model"], s["model_chosen"] = body.model, True
    if body.tutorial is not None:
        s["tutorial"] = body.tutorial
    if body.emails:
        u["email_off"] = lifecycle.set_prefs(u["id"], body.emails)
    db().update(USERS, u["id"], {"settings": s})
    u["settings"] = s
    out = user_out(u)
    out["credits"] = safe_balance(u, client_ip(request))  # the page swaps in this user; without credits AI editing vanished
    return {"user": out}


@router.get("/usage")
def usage(u: dict = Depends(current_user)) -> dict:
    return {"storage_bytes": user_storage_bytes(u["id"]), "storage_limit": plan_for(u).limits.storage_bytes}


@router.get("/account/export")
def export_my_data(request: Request, u: dict = Depends(signed_in)) -> JSONResponse:
    """Everything we hold about you, as JSON (POPIA s23 / GDPR art. 15 & 20). Media come as 24-hour links."""
    limiter.hit(f"export-data:{u['id']}", 5, 3600)
    uid = u["id"]
    projects = db().query(PROJECTS, uid=uid)
    data = {
        "generated_at": now_iso(), "service": "SEKT (sektvideo.com)",
        "account": {k: v for k, v in u.items() if k not in ("api_key", "is_admin", "code_verified_email")},
        "projects": [], "ai_usage": db().query(USAGE, uid=uid),
        "subscriptions": [{k: v for k, v in s.items() if k != "token"} for s in db().query(SUBSCRIPTIONS, uid=uid)],
        "payments": db().query(PAYMENTS, uid=uid),
        "credit_history": db().query(CREDITS, uid=uid),
    }
    for p in projects:
        data["projects"].append({
            "project": p,
            "clips": [{k: a.get(k) for k in ("id", "filename", "kind", "duration", "width", "height", "created_at",
                                              "rights")} for a in db().query(ASSETS, project_id=p["id"])],
            "versions": db().query(VERSIONS, project_id=p["id"]),
            "messages": db().query(MESSAGES, project_id=p["id"]),
            "exports": [export_out(e, p["name"]) for e in db().query(EXPORTS, project_id=p["id"])],
        })
    audit(uid, "account.data_exported", {}, client_ip(request))
    return JSONResponse(data, headers={"Content-Disposition": 'attachment; filename="sekt-my-data.json"'})


def delete_project_data(uid: str, pid: str) -> None:
    for j in db().query(JOBS, project_id=pid, active=True):
        request_cancel(j)
    for coll in (ASSETS, VERSIONS, MESSAGES, EXPORTS):
        for d in db().query(coll, project_id=pid):
            if coll == EXPORTS:  # its share link and any showcase offer go with it
                if d.get("share_token"):
                    db().update(SHARES, d["share_token"], {"revoked": True})
                if db().get(SHOWCASE, d["id"]):
                    db().delete(SHOWCASE, d["id"])
            if coll == ASSETS:
                storage.delete_prefix(f"users/{uid}/assets/{d['id']}")
                if d.get("original_key"):
                    storage.delete_prefix(d["original_key"])
            db().delete(coll, d["id"])
    storage.delete_prefix(f"users/{uid}/projects/{pid}")
    storage.delete_prefix(chunk_prefix(uid, pid))
    db().delete(PROJECTS, pid)


class DeleteIn(BaseModel):
    confirm: str


class PushTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=4096)


@router.post("/account/push-token")
def push_token(body: PushTokenIn, u: dict = Depends(current_user)) -> dict:
    """The Android app's notification address (Firebase Cloud Messaging), for "your video is ready"."""
    limiter.hit(f"push:{u['id']}", 30, 3600)
    push.save_token(u["id"], body.token)
    return {"ok": True}


@router.post("/account/delete")
def delete_account(body: DeleteIn, request: Request, u: dict = Depends(signed_in)) -> dict:
    """Delete the account and everything in it (right to erasure). Keeps only a minimal audit record."""
    if body.confirm.strip().upper() != "DELETE":
        raise HTTPException(400, 'Type DELETE to confirm.')
    uid = u["id"]
    from .billing import LIVE_STATES, stop_renewals  # stop future charges first; payment records are kept for tax law
    for s in db().query(SUBSCRIPTIONS, uid=uid):
        if s.get("status") in LIVE_STATES:
            stop_renewals(s)
    for p in db().query(PROJECTS, uid=uid):
        delete_project_data(uid, p["id"])
    for coll in (USAGE, JOBS, CREDITS, SUPPORT, EMAIL_LOG, PUBLISH_ACCOUNTS, PUBLISH_POSTS):
        for d in db().query(coll, uid=uid):
            db().delete(coll, d["id"])
    storage.delete_prefix(f"users/{uid}")
    for prefix in (*ORIGINAL_PREFIXES, CACHE_PREFIX):
        storage.delete_prefix(f"{prefix}/{uid}")
    db().delete(EMAIL_CODES, uid)
    db().delete(USERS, uid)
    audit(uid, "account.deleted", {}, client_ip(request))
    if settings.auth_mode == "firebase":
        try:
            from firebase_admin import auth as fb_auth
            fb_auth.delete_user(uid)
        except Exception:  # noqa: BLE001 - data is gone either way; the login can be removed by an admin
            log.exception("could not delete firebase user %s", uid)
    return {"ok": True}
