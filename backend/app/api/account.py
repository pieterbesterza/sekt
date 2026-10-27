"""Account: profile, consent gate, AI settings (bring-your-own Anthropic key), usage, data export, deletion."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import credits, crypto
from ..ai.anthropic_planner import MODELS, PlannerKeyError, validate_key
from ..config import PRIVACY_VERSION, TERMS_VERSION, settings
from ..jobs import request_cancel
from ..security import audit, client_ip, consent_ok, current_user, limiter, signed_in
from ..store import (ASSETS, CREDITS, EMAIL_CODES, EXPORTS, JOBS, MESSAGES, PAYMENTS, PROJECTS, SUBSCRIPTIONS, USAGE, USERS,
                     VERSIONS, db, newest, now_iso)
from ..storage import ORIGINAL_PREFIXES, storage
from ..plans import plan_for
from .common import export_out, spend_today, today, user_storage_bytes

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["account"])


def user_out(u: dict) -> dict:
    key = u.get("api_key") or {}
    s = u.get("settings") or {}
    return {
        "id": u["id"], "email": u["email"], "name": u.get("name") or u["email"].split("@")[0],
        "email_verified": u.get("email_verified", False), "is_admin": u.get("is_admin", False),
        "suspended": u.get("suspended", False), "consent_ok": consent_ok(u),
        "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION,
        "require_verified": settings.require_verified_email, "verify_mode": settings.verify_mode,
        "plan": plan_for(u).id, "can_checkout": settings.billing_enabled or u.get("is_admin", False) or (
            bool(u.get("email_verified")) and u.get("email", "").lower() in settings.billing_testers),
        "api_key": {"set": True, "last4": key.get("last4"), "added_at": key.get("added_at")} if key else {"set": False},
        "settings": {"model": s.get("model", settings.default_model), "effort": s.get("effort", "medium"),
                     "daily_cap_usd": s.get("daily_cap_usd", settings.default_daily_cap_usd)},
        "planner_available": (bool(key) and settings.byok_enabled) or settings.planner == "claude_cli",
        "byok_enabled": settings.byok_enabled,
    }


@router.get("/me")
def me(u: dict = Depends(signed_in)) -> dict:
    out = user_out(u)
    if settings.anthropic_key and not settings.byok_enabled:
        out["credits"] = credits.balance(u) if consent_ok(u) else None
        models = [{"id": k, "label": MODELS[k][0], "credits": c} for k, c in credits.MODEL_COST.items()]
    else:
        out["credits"] = None
        models = [{"id": k, "label": v[0], "price_in": v[1], "price_out": v[2]} for k, v in MODELS.items()]
    out["settings"]["model"] = credits.model_for(u) if out["credits"] is not None else out["settings"]["model"]
    return {"user": out, "models": models}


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
    c = {"terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION,
         "at": now_iso(), "ip": client_ip(request), "user_agent": request.headers.get("user-agent", "")[:200]}
    db().update(USERS, u["id"], {"consent": c})
    audit(u["id"], "consent.accepted", {"terms": TERMS_VERSION, "privacy": PRIVACY_VERSION}, client_ip(request))
    u["consent"] = c
    return {"user": user_out(u)}


class SettingsIn(BaseModel):
    model: str | None = None
    effort: str | None = Field(None, pattern="^(low|medium|high)$")
    daily_cap_usd: float | None = Field(None, ge=0.1, le=100)


@router.patch("/settings")
def update_settings(body: SettingsIn, u: dict = Depends(current_user)) -> dict:
    s = dict(u.get("settings") or {})
    if body.model is not None:
        if body.model not in MODELS or (not settings.byok_enabled and body.model not in credits.MODEL_COST):
            raise HTTPException(400, "Unknown model")
        s["model"], s["model_chosen"] = body.model, True
    if body.effort is not None:
        s["effort"] = body.effort
    if body.daily_cap_usd is not None:
        s["daily_cap_usd"] = round(body.daily_cap_usd, 2)
    db().update(USERS, u["id"], {"settings": s})
    u["settings"] = s
    return {"user": user_out(u)}


class KeyIn(BaseModel):
    api_key: str = Field(min_length=20, max_length=300)


@router.put("/settings/api-key")
def set_key(body: KeyIn, request: Request, u: dict = Depends(current_user)) -> dict:
    if not settings.byok_enabled:
        raise HTTPException(410, "Adding your own API key is switched off. AI editing is coming with SEKT credits.")
    limiter.hit(f"key:{u['id']}", 10, 3600)
    key = body.api_key.strip()
    if not key.startswith("sk-ant-"):
        raise HTTPException(400, "That doesn't look like an Anthropic API key (they start with sk-ant-).")
    try:
        validate_key(key)
    except PlannerKeyError as e:
        raise HTTPException(400, str(e)) from e
    record = {"enc": crypto.encrypt(key, u["id"]), "last4": key[-4:], "added_at": now_iso()}
    db().update(USERS, u["id"], {"api_key": record})
    audit(u["id"], "api_key.saved", {"last4": key[-4:]}, client_ip(request))
    u["api_key"] = record
    return {"user": user_out(u)}


@router.delete("/settings/api-key")
def delete_key(request: Request, u: dict = Depends(signed_in)) -> dict:
    db().update(USERS, u["id"], {"api_key": None})
    audit(u["id"], "api_key.deleted", {}, client_ip(request))
    u["api_key"] = None
    return {"user": user_out(u)}


@router.get("/usage")
def usage(u: dict = Depends(current_user)) -> dict:
    rows = newest(db().query(USAGE, uid=u["id"]), limit=200)
    by_day: dict[str, dict] = {}
    for r in rows:
        d = by_day.setdefault(r["day"], {"day": r["day"], "requests": 0, "cost_usd": 0.0, "input_tokens": 0,
                                         "output_tokens": 0})
        d["requests"] += 1
        d["cost_usd"] = round(d["cost_usd"] + r.get("cost_usd", 0), 4)
        d["input_tokens"] += r.get("input_tokens", 0) + r.get("cache_read_input_tokens", 0)
        d["output_tokens"] += r.get("output_tokens", 0)
    return {"today": today(), "spent_today": spend_today(u["id"]),
            "cap": (u.get("settings") or {}).get("daily_cap_usd", settings.default_daily_cap_usd),
            "days": sorted(by_day.values(), key=lambda d: d["day"], reverse=True)[:30],
            "storage_bytes": user_storage_bytes(u["id"]), "storage_limit": plan_for(u).limits.storage_bytes}


@router.get("/account/export")
def export_my_data(request: Request, u: dict = Depends(signed_in)) -> JSONResponse:
    """Everything we hold about you, as JSON (POPIA s23 / GDPR art. 15 & 20). Media come as 24-hour links."""
    limiter.hit(f"export-data:{u['id']}", 5, 3600)
    uid = u["id"]
    projects = db().query(PROJECTS, uid=uid)
    data = {
        "generated_at": now_iso(), "service": "SEKT (sektvideo.com)",
        "account": {k: v for k, v in u.items() if k not in ("api_key", "is_admin", "code_verified_email")} | {
            "api_key": "saved (encrypted; never exported)" if u.get("api_key") else None},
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
            if coll == ASSETS:
                storage.delete_prefix(f"users/{uid}/assets/{d['id']}")
                if d.get("original_key"):
                    storage.delete_prefix(d["original_key"])
            db().delete(coll, d["id"])
    storage.delete_prefix(f"users/{uid}/projects/{pid}")
    db().delete(PROJECTS, pid)


class DeleteIn(BaseModel):
    confirm: str


@router.post("/account/delete")
def delete_account(body: DeleteIn, request: Request, u: dict = Depends(signed_in)) -> dict:
    """Delete the account and everything in it (right to erasure). Keeps only a minimal audit record."""
    if body.confirm.strip().upper() != "DELETE":
        raise HTTPException(400, 'Type DELETE to confirm.')
    uid = u["id"]
    from .billing import cancel_at_payfast  # stop future charges first; payment records are kept for tax law
    for s in db().query(SUBSCRIPTIONS, uid=uid):
        if s.get("status") == "active":
            cancel_at_payfast(s)
    for p in db().query(PROJECTS, uid=uid):
        delete_project_data(uid, p["id"])
    for coll in (USAGE, JOBS, CREDITS):
        for d in db().query(coll, uid=uid):
            db().delete(coll, d["id"])
    storage.delete_prefix(f"users/{uid}")
    for prefix in ORIGINAL_PREFIXES:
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
