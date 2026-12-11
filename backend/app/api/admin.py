"""Admin: takedown notices, abuse reports, users (strikes, suspensions). Only for SEKT_ADMIN_EMAILS (verified)."""
from __future__ import annotations

import html
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import credits, lifecycle, mailer, samples
from ..config import settings
from ..plans import PLANS, plan_for
from ..security import admin_user, audit, client_ip
from ..store import (AUDIT, PAYMENTS, PAYOUTS, PROJECTS, REFERRAL_EARNINGS, REPORTS, SIGNUP_GRANTS, SUBSCRIPTIONS,
                     SUPPORT, TAKEDOWNS, USAGE, USERS, db, newest, now_iso)
from . import creators, referrals
from .account import delete_project_data

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/overview")
def overview(_: dict = Depends(admin_user)) -> dict:
    from .billing import retry_pending_cancellations
    retry_pending_cancellations()
    users = db().query(USERS)
    return {
        "takedowns": newest(db().query(TAKEDOWNS), limit=100),
        "reports": newest(db().query(REPORTS), limit=100),
        "support": _support_rows(),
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
                            | {"email": (db().get(USERS, p["uid"]) or {}).get("email")}
                            for p in db().query(PAYMENTS, refund_due=True)]},
    }


def _usd(amount: float, doc: dict, rate: float) -> float:
    """Dodo (and earlier Paddle) payments are in dollars; the old PayFast records (sandbox only) were in rand."""
    currency = doc.get("currency") or ("USD" if doc.get("provider") in ("dodo", "paddle") else "ZAR")
    return amount / rate if currency == "ZAR" else amount


def _monthly_usd(sub: dict | None, plan_id: str, rate: float) -> tuple[float, bool]:
    """What one subscription is worth a month in dollars, before fees, and whether that's the list price
    (Google Play doesn't tell us the amount, so it's valued at the plan's list price)."""
    plan = PLANS.get(plan_id) or PLANS["free"]
    yearly = (sub or {}).get("period") == "year"
    if sub and sub.get("provider") != "play" and float(sub.get("amount") or 0) > 0:
        return _usd(float(sub["amount"]), sub, rate) / (12 if yearly else 1), False
    return (plan.price_year / 12 if yearly else plan.price_month), True


@router.get("/metrics")
def metrics(days: int = 30, _: dict = Depends(admin_user)) -> dict:
    """Sign-ups, free-to-paid conversion, revenue, and what each paying user brings in against their AI cost.
    Every number says which period it covers. Sandbox (test) payments are left out on the live site."""
    days = max(7, min(days, 90))
    today = datetime.now(timezone.utc).date()
    span = [(today - timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    start = span[0]
    rate = settings.zar_per_usd or 18.5
    live = settings.pay_mode == "live"

    users = db().query(USERS)
    by_day = dict.fromkeys(span, 0)
    for u in users:
        d = (u.get("created_at") or "")[:10]
        if d in by_day:
            by_day[d] += 1
    def test_plan(u: dict) -> bool:  # on a paid plan from a sandbox checkout: no real money, so not "paying"
        sub = db().get(SUBSCRIPTIONS, u["subscription_id"]) if u.get("subscription_id") else None
        return live and (sub or {}).get("mode") == "sandbox"
    on_plan = [u for u in users if plan_for(u).id != "free"]
    paying_now = [u for u in on_plan if not test_plan(u)]
    paying_ids = {u["id"] for u in paying_now}

    def real(p: dict) -> bool:
        return not p.get("refund_due") and not p.get("refunded") and not (live and p.get("mode") == "sandbox")
    pays = [p for p in db().query(PAYMENTS) if real(p)]
    ever_paid = {p["uid"] for p in pays if p.get("subscription_id")}
    cohort = [u for u in users if (u.get("created_at") or "")[:10] >= start]
    cohort_paid = [u for u in cohort if u["id"] in ever_paid]

    # cash in during the period, after Dodo's fee and sales tax; Google Play doesn't report amounts, so those
    # are counted
    revenue: dict[str, float] = {}
    subs_usd = packs_usd = 0.0
    n_card = n_play = 0
    for p in pays:
        if (p.get("created_at") or "")[:10] < start:
            continue
        if p.get("provider") == "play":
            n_play += 1
            continue
        net = _usd(float(p.get("amount_net") or p.get("amount_gross") or 0), p, rate)
        n_card += 1
        revenue[p["uid"]] = revenue.get(p["uid"], 0) + net
        if p.get("kind") == "topup":
            packs_usd += net
        else:
            subs_usd += net

    # recurring: each paying user's current subscription, as a monthly amount (yearly / 12)
    mrr = 0.0
    monthly = yearly = list_priced = 0
    for u in paying_now:
        sub = db().get(SUBSCRIPTIONS, u["subscription_id"]) if u.get("subscription_id") else None
        usd, listed = _monthly_usd(sub, plan_for(u).id, rate)
        mrr += usd
        list_priced += listed
        if (sub or {}).get("period") == "year":
            yearly += 1
        else:
            monthly += 1

    cost: dict[str, float] = {}
    cost_by_day = dict.fromkeys(span, 0.0)
    for d in span:
        for r in db().query(USAGE, day=d):
            c = float(r.get("cost_usd") or 0)
            cost[r.get("uid", "")] = cost.get(r.get("uid", ""), 0) + c
            cost_by_day[d] += c
    cost_paying = sum(cost.get(k, 0) for k in paying_ids)
    cost_free = sum(v for k, v in cost.items() if k not in paying_ids)
    free_ai_users = sum(1 for k, v in cost.items() if k not in paying_ids and v > 0)
    to_month = 30 / days  # the period's AI cost as a monthly rate, to sit next to the monthly subscription price
    n_paying = len(paying_ids)
    per_paying_in = mrr / n_paying if n_paying else 0.0
    per_paying_ai = cost_paying * to_month / n_paying if n_paying else 0.0

    emails = {u["id"]: u.get("email") for u in users}
    rows = sorted(set(cost) | set(revenue), key=lambda k: -(cost.get(k, 0)))[:25]
    owed = db().query(PAYMENTS, refund_due=True)

    return {
        "days": days, "zar_per_usd": rate, "live": live,
        "signups": {"total": len(users), "in_period": len(cohort),
                    "verified_in_period": sum(1 for u in cohort if u.get("email_verified")),
                    "by_day": [{"day": d, "n": by_day[d]} for d in span]},
        "conversion": {"paying_now": n_paying, "ever_paid": len(ever_paid),
                       "rate_all": round(len(ever_paid) / len(users), 4) if users else 0.0,
                       "cohort": len(cohort), "cohort_paid": len(cohort_paid),
                       "rate_cohort": round(len(cohort_paid) / len(cohort), 4) if cohort else 0.0},
        "money": {"revenue_usd": round(subs_usd + packs_usd, 2),
                  "subs_usd": round(subs_usd, 2), "packs_usd": round(packs_usd, 2),
                  "card_payments": n_card, "play_payments": n_play,
                  "ai_cost_usd": round(sum(cost.values()), 2),
                  "ai_cost_paying_usd": round(cost_paying, 2), "ai_cost_free_usd": round(cost_free, 2),
                  "free_ai_users": free_ai_users, "free_users": len(users) - n_paying,
                  "ai_cost_per_free_ai_user_usd": round(cost_free / free_ai_users, 4) if free_ai_users else 0.0,
                  "cost_by_day": [{"day": d, "usd": round(cost_by_day[d], 4)} for d in span]},
        "recurring": {"paying_now": n_paying, "test_plans": len(on_plan) - n_paying, "monthly": monthly, "yearly": yearly, "list_priced": list_priced,
                      "mrr_usd": round(mrr, 2),
                      "per_user_in_usd": round(per_paying_in, 2),
                      "per_user_ai_usd": round(per_paying_ai, 2),
                      "per_user_left_usd": round(per_paying_in - per_paying_ai, 2)},
        "top_users": [{"uid": k, "email": emails.get(k), "paying": k in paying_ids,
                       "ai_cost_usd": round(cost.get(k, 0), 4),
                       "revenue_usd": round(revenue.get(k, 0), 2)} for k in rows],
        "refunds_owed": {"count": len(owed),
                         "total_usd": round(sum(_usd(float(p.get("amount_gross") or 0), p, rate) for p in owed), 2)},
    }


class RefundIn(BaseModel):
    note: str = Field("", max_length=500)


@router.get("/samples")
def samples_status(_: dict = Depends(admin_user)) -> dict:
    """The sample project template (samples.py): clips found in storage, analysed, missing."""
    return samples.status()


@router.post("/samples/build")
def samples_build(a: dict = Depends(admin_user)) -> dict:
    """(Re)build the sample template from the CC0 clips in samples/raw/. Analysis runs once, here; every
    "Try with sample footage" afterwards is a copy."""
    out = samples.build_template()
    audit(a["id"], "admin.samples_build", out)
    return out


@router.post("/lifecycle/sweep")
def lifecycle_sweep(a: dict = Depends(admin_user)) -> dict:
    """Run the lifecycle email sweep now (Cloud Scheduler does it every few hours)."""
    return lifecycle.sweep()


@router.post("/payments/{pid}/refunded")
def mark_refunded(pid: str, body: RefundIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    """After the refund went through in the Dodo dashboard: take the payment off the refunds-owed list."""
    p = db().get(PAYMENTS, pid)
    if not p or not p.get("refund_due"):
        raise HTTPException(404, "No refund is owed on that payment")
    db().update(PAYMENTS, pid, {"refund_due": False, "refunded": True, "refunded_at": now_iso(),
                                "refunded_by": admin["email"], "refund_note": body.note})
    audit(admin["id"], "admin.payment.refunded", {"payment": pid, "note": body.note}, client_ip(request))
    referrals.void_for_payment(pid)
    return {"ok": True}


SUPPORT_DONE = ("closed", "rejected", "actioned")  # older tickets closed before the archive existed


def _is_archived(t: dict) -> bool:
    return bool(t.get("archived_at")) or t.get("status") in SUPPORT_DONE


def _support_rows() -> list[dict]:
    """Every open ticket (so none get lost behind the cap) plus the newest 200 archived ones."""
    rows = db().query(SUPPORT)
    return (newest([t for t in rows if not _is_archived(t)])
            + newest([t for t in rows if _is_archived(t)], limit=200))


class TicketUpdate(BaseModel):
    status: str | None = Field(None, pattern="^(received|in_progress|waiting|closed)$")
    kind: str | None = Field(None, pattern="^(support|suggestion|bug|billing)$")
    note: str = Field("", max_length=1000)


@router.post("/support/{ref}/triage")
def triage_ticket(ref: str, body: TicketUpdate, request: Request, admin: dict = Depends(admin_user)) -> dict:
    """Support tickets: set a status (closing archives it, any other status reopens it), move it to another
    category, or add a note."""
    t = db().get(SUPPORT, ref)
    if not t:
        raise HTTPException(404, "Not found")
    fields: dict = {}
    if body.kind and body.kind != t.get("kind"):
        fields["kind"] = body.kind
    if body.status:
        fields["status"] = body.status
        if body.status == "closed":
            if not t.get("archived_at"):
                fields |= {"archived_at": now_iso(), "archived_by": admin["email"]}
        else:
            fields |= {"archived_at": None, "archived_by": None}
    if body.note.strip():
        fields["notes"] = list(t.get("notes") or []) + [{"at": now_iso(), "by": admin["email"], "text": body.note.strip()}]
    if fields:
        fields["updated_at"] = now_iso()
        db().update(SUPPORT, ref, fields)
        audit(admin["id"], "admin.support.triage", {"ref": ref, **body.model_dump(exclude_none=True)}, client_ip(request))
    return {"ok": True, "ticket": db().get(SUPPORT, ref)}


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


# ---- referral payouts (paid by hand; api/referrals.py has the rules) ---------------------------------------------

def _signup_ip(uid: str) -> str | None:
    g = next(iter(db().query(SIGNUP_GRANTS, uid=uid)), None)
    return (g or {}).get("ip") or None


@router.get("/payouts")
def payouts(admin: dict = Depends(admin_user)) -> dict:
    """Open payout requests first, with what each one covers and anything that looks like self-referral."""
    rows = newest(db().query(PAYOUTS), key="requested_at", limit=100)
    rows.sort(key=lambda p: p.get("status") != "requested")
    out = []
    for p in rows:
        inviter_ip = _signup_ip(p["uid"])
        items = []
        for eid in p.get("earnings") or []:
            e = db().get(REFERRAL_EARNINGS, eid) or {}
            f = db().get(USERS, eid) or {}
            sub = db().get(SUBSCRIPTIONS, e.get("subscription_id") or "") or {}
            pay = db().get(PAYMENTS, e.get("payment_id") or "") or {}
            flags = []
            if inviter_ip and _signup_ip(eid) == inviter_ip:
                flags.append("same sign-up IP as the inviter")
            if (f.get("email") or "").split("@")[-1] == (p.get("email") or "").split("@")[-1] and \
                    (f.get("email") or "").split("@")[-1] not in credits.GMAIL | {"outlook.com", "hotmail.com", "yahoo.com", "icloud.com"}:
                flags.append("same email domain as the inviter")
            if pay.get("refunded") or pay.get("refund_due"):
                flags.append("payment refunded")
            if sub.get("status") in ("cancelled", "cancel_pending", "refunded"):
                flags.append(f"subscription {sub.get('status')}")
            items.append({"friend": eid, "email": f.get("email"), "status": e.get("status"), "plan": e.get("plan"),
                          "provider": e.get("provider"), "payment_id": e.get("payment_id"),
                          "paid_at": e.get("created_at"), "amount_usd": e.get("amount_usd"), "flags": flags})
        live = round(sum(i["amount_usd"] or 0 for i in items if i["status"] != "void"), 2)
        out.append({**{k: p.get(k) for k in ("id", "uid", "email", "amount_usd", "method", "destination", "legal_name",
                                             "country", "status", "requested_at", "paid_at", "reference", "note")},
                    "amount_due_usd": live, "earnings": items})
    return {"payouts": out, "open": sum(1 for p in out if p["status"] == "requested")}


class PayoutPaidIn(BaseModel):
    reference: str = Field(min_length=1, max_length=200)


@router.post("/payouts/{pid}/paid")
def payout_paid(pid: str, body: PayoutPaidIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    """After sending the money: the earnings it covers are paid, the user is told by email."""
    p = db().get(PAYOUTS, pid)
    if not p or p.get("status") != "requested":
        raise HTTPException(404, "No open payout with that id")
    paid = 0.0
    for eid in p.get("earnings") or []:
        def go(d: dict | None) -> dict | None:
            return {**d, "status": "paid", "paid_at": now_iso()} if d and d.get("status") == "available" \
                and d.get("payout_id") == pid else None
        got = db().transact_update(REFERRAL_EARNINGS, eid, go)
        if got is not None:
            paid += got["amount_usd"]
    paid = round(paid, 2)
    db().update(PAYOUTS, pid, {"status": "paid", "paid_at": now_iso(), "reference": body.reference,
                               "amount_usd": paid, "paid_by": admin["email"]})
    db().update(USERS, p["uid"], {"payout_open": None})
    audit(admin["id"], "admin.payout.paid", {"payout": pid, "amount_usd": paid, "reference": body.reference},
          client_ip(request))
    if p.get("email"):
        method = referrals.PAYOUT_METHODS.get(p.get("method", ""), p.get("method", ""))
        text = (f"Hi,\n\nYour SEKT referral payout of ${paid:.2f} is on its way to your {method} account "
                f"({p.get('destination')}). Reference: {body.reference}.\n\nThanks for sharing SEKT.\n")
        page = (f"<p>Hi,</p><p>Your SEKT referral payout of <b>${paid:.2f}</b> is on its way to your "
                f"{html.escape(method)} account ({html.escape(p.get('destination') or '')}). Reference: "
                f"{html.escape(body.reference)}.</p><p>Thanks for sharing SEKT.</p>")
        try:
            mailer.send(p["email"], f"Your ${paid:.2f} SEKT payout is on its way", text, page)
        except Exception:  # noqa: BLE001 - the payout is recorded either way
            log.exception("payout email failed payout=%s", pid)
    return {"ok": True, "amount_usd": paid}


class PayoutRejectIn(BaseModel):
    note: str = Field(min_length=1, max_length=500)
    fraud: bool = False  # True: the earnings are cancelled; False: they go back to the user's balance


@router.post("/payouts/{pid}/rejected")
def payout_rejected(pid: str, body: PayoutRejectIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    p = db().get(PAYOUTS, pid)
    if not p or p.get("status") != "requested":
        raise HTTPException(404, "No open payout with that id")
    for eid in p.get("earnings") or []:
        def go(d: dict | None) -> dict | None:
            if not d or d.get("payout_id") != pid or d.get("status") == "paid":
                return None
            if body.fraud and d.get("status") != "void":
                return {**d, "payout_id": None, "status": "void", "void_reason": "admin", "voided_at": now_iso()}
            return {**d, "payout_id": None}
        db().transact_update(REFERRAL_EARNINGS, eid, go)
    db().update(PAYOUTS, pid, {"status": "rejected", "note": body.note, "rejected_at": now_iso(),
                               "rejected_by": admin["email"]})
    db().update(USERS, p["uid"], {"payout_open": None})
    audit(admin["id"], "admin.payout.rejected", {"payout": pid, "fraud": body.fraud, "note": body.note},
          client_ip(request))
    return {"ok": True}


@router.post("/referral-earnings/{friend}/void")
def void_earning(friend: str, body: RefundIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    """For a refund made by hand in the Dodo dashboard (the 7-day refund) or an abusive referral."""
    e = db().get(REFERRAL_EARNINGS, friend)
    if not e:
        raise HTTPException(404, "No referral earning for that user")
    if not referrals._void(e, "admin"):  # noqa: SLF001
        raise HTTPException(409, "That earning is already paid out or cancelled")
    audit(admin["id"], "admin.referral.voided", {"friend": friend, "note": body.note}, client_ip(request))
    return {"ok": True}
