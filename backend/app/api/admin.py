"""Admin: takedown notices, abuse reports, users (strikes, suspensions). Only for SEKT_ADMIN_EMAILS (verified)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import credits
from ..config import settings
from ..security import admin_user, audit, client_ip
from ..store import AUDIT, PAYMENTS, PROJECTS, REPORTS, SUBSCRIPTIONS, SUPPORT, TAKEDOWNS, USERS, db, newest, now_iso
from . import creators
from .account import delete_project_data

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/overview")
def overview(_: dict = Depends(admin_user)) -> dict:
    from .billing import retry_pending_cancellations
    retry_pending_cancellations()
    users = db().query(USERS)
    return {
        "takedowns": newest(db().query(TAKEDOWNS), limit=100),
        "reports": newest(db().query(REPORTS), limit=100),
        "support": newest(db().query(SUPPORT), limit=200),
        "users": [{k: u.get(k) for k in ("id", "email", "name", "created_at", "strikes", "suspended",
                                         "email_verified")} | {"plan": u.get("plan", "free")}
                  for u in newest(users, limit=300)],
        "audit": newest(db().query(AUDIT), limit=100),
        "creators": creators.overview(),
        "ai": {"free_grants_today": credits.grants_today(), "free_grants_cap": settings.signup_grants_per_day,
               "free_spend_today": credits.pool_spend_today("free"), "free_budget": settings.free_ai_daily_budget_usd,
               "paid_spend_today": credits.pool_spend_today("paid"), "paid_budget": settings.ai_daily_budget_usd,
               "paid_key_separate": bool(settings.anthropic_paid_key)},
        "billing_attention": {
            "cancel_pending": [{k: s.get(k) for k in ("id", "uid", "plan", "cancel_requested_at", "cancel_attempts")}
                               for s in db().query(SUBSCRIPTIONS, status="cancel_pending")],
            "refunds_due": [{k: p.get(k) for k in ("id", "uid", "amount_gross", "item_name", "created_at")}
                            for p in db().query(PAYMENTS, refund_due=True)]},
    }


class CaseUpdate(BaseModel):
    status: str = Field(pattern="^(received|reviewing|actioned|rejected|closed)$")
    note: str = Field("", max_length=1000)
    remove_project_id: str | None = None
    strike_uid: str | None = None


@router.post("/{kind}/{ref}")
def update_case(kind: str, ref: str, body: CaseUpdate, request: Request, admin: dict = Depends(admin_user)) -> dict:
    coll = {"takedowns": TAKEDOWNS, "reports": REPORTS, "support": SUPPORT}.get(kind)
    case = db().get(coll, ref) if coll else None
    if not case:
        raise HTTPException(404, "Not found")
    notes = list(case.get("notes") or []) + ([{"at": now_iso(), "by": admin["email"], "text": body.note}]
                                             if body.note else [])
    db().update(coll, ref, {"status": body.status, "notes": notes})
    if body.remove_project_id:
        p = db().get(PROJECTS, body.remove_project_id)
        if p:
            delete_project_data(p["uid"], p["id"])
    if body.strike_uid:
        add_strike(body.strike_uid, f"{kind}:{ref}")
    audit(admin["id"], f"admin.{kind}.update", {"ref": ref, **body.model_dump()}, client_ip(request))
    return {"ok": True}


def add_strike(uid: str, reason: str) -> None:
    """Repeat-infringer policy: N upheld strikes suspend the account."""
    u = db().get(USERS, uid)
    if not u:
        return
    strikes = int(u.get("strikes", 0)) + 1
    fields = {"strikes": strikes, "strike_log": list(u.get("strike_log") or []) + [{"at": now_iso(),
                                                                                    "reason": reason}]}
    if strikes >= settings.strikes_to_suspend:
        fields["suspended"] = True
    db().update(USERS, uid, fields)


class SuspendIn(BaseModel):
    suspended: bool


@router.post("/users/{uid}/suspend")
def suspend(uid: str, body: SuspendIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    if not db().get(USERS, uid):
        raise HTTPException(404, "Not found")
    db().update(USERS, uid, {"suspended": body.suspended})
    audit(admin["id"], "admin.user.suspend", {"uid": uid, "suspended": body.suspended}, client_ip(request))
    return {"ok": True}
