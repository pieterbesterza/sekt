"""Referrals: every user has an invite code. A friend who signs up with it gets free AI edits straight away; the
person who invited them earns CASH_REWARD_USD once the friend pays for a paid plan, and can ask for a payout.

Abuse limits on the invite: the friend must be a new account (REFERRAL_WINDOW_DAYS) whose own sign-up credits were
granted, which already means a verified, non-disposable, not-yet-used inbox inside the per-IP and daily limits
(credits.py). Each account can be referred once, never by itself.

The cash: one earning per friend (REFERRAL_EARNINGS is keyed by the friend), only for the friend's first paid
subscription after the invite, at most REFERRER_MONTHLY_CAP a month per inviter, never for a suspended inviter. It is
held for HOLD_DAYS so the refund window and most chargebacks pass first; a refund in that time voids it. Payouts are
requested from the dashboard (at least MIN_PAYOUT_USD) and paid by hand from the admin page.

Billing calls on_paid() for every subscription payment and void_for_payment()/void_for_subscription() for refunds;
it doesn't need to know any of these rules.
"""
from __future__ import annotations

import logging
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import credits
from ..alerts import admin_alert
from ..security import audit, client_ip, current_user, limiter
from ..store import PAYMENTS, PAYOUTS, REFERRAL_EARNINGS, REFERRALS, USERS, db, new_id, newest, now_iso

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/referrals", tags=["referrals"])

REWARD = 5  # AI edits for the invited friend (the welcome bonus)
CASH_REWARD_USD = 5.0  # for the inviter, when the friend first pays for a plan
HOLD_DAYS = 30  # covers the 7-day refund window and most chargebacks
MIN_PAYOUT_USD = 20.0
REFERRAL_WINDOW_DAYS = 14
REFERRER_MONTHLY_CAP = 20
PAYOUT_METHODS = {"paypal": "PayPal", "wise": "Wise"}
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I: codes get read out loud and typed
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def code_for(uid: str) -> str:
    """The user's invite code, created on first use."""
    u = db().get(USERS, uid) or {}
    if u.get("ref_code"):
        return u["ref_code"]
    for _ in range(8):
        code = "".join(secrets.choice(ALPHABET) for _ in range(7))
        claimed = db().transact_update(REFERRALS, code, lambda d: None if d else {"uid": uid, "created_at": now_iso()})
        if claimed is not None:
            def keep_first(d: dict | None) -> dict | None:  # two tabs at once: the first code wins
                return None if d is None or d.get("ref_code") else {**d, "ref_code": code}
            db().transact_update(USERS, uid, keep_first)
            return (db().get(USERS, uid) or {}).get("ref_code") or code
    raise HTTPException(503, "Couldn't create an invite code. Try again.")


# ---- earning ----------------------------------------------------------------------------------------------------

def _month_earnings(inviter: str) -> int:
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    return sum(1 for e in db().query(REFERRAL_EARNINGS, inviter=inviter)
               if e.get("status") != "void" and (e.get("created_at") or "").startswith(month))


def on_paid(uid: str, payment_id: str, subscription_id: str, provider: str, plan: str) -> None:
    """A subscription payment went through. If it is the referred friend's first, the inviter earns the reward.
    Safe to call for every payment and renewal: there is only ever one earning per friend."""
    try:
        _on_paid(uid, payment_id, subscription_id, provider, plan)
    except Exception:  # noqa: BLE001 - a referral problem must never fail a payment notification
        log.exception("referral on_paid failed uid=%s payment=%s", uid, payment_id)


def _on_paid(uid: str, payment_id: str, subscription_id: str, provider: str, plan: str) -> None:
    u = db().get(USERS, uid) or {}
    inviter_id = u.get("referred_by")
    if not inviter_id or db().get(REFERRAL_EARNINGS, uid):
        return
    inviter = db().get(USERS, inviter_id)
    void = None
    if not inviter:
        void = "inviter_gone"
    elif inviter.get("suspended"):
        void = "inviter_suspended"
    elif any(p.get("subscription_id") and p["id"] != payment_id and (p.get("created_at") or "") < (u.get("referred_at") or "")
             for p in db().query(PAYMENTS, uid=uid)):
        void = "paid_before_invite"  # already a customer when they used the code
    elif _month_earnings(inviter_id) >= REFERRER_MONTHLY_CAP:
        void = "monthly_cap"
    now = datetime.now(timezone.utc)
    doc = {"inviter": inviter_id, "friend": uid, "amount_usd": CASH_REWARD_USD, "payment_id": payment_id,
           "subscription_id": subscription_id, "provider": provider, "plan": plan,
           "status": "void" if void else "pending", "void_reason": void, "payout_id": None,
           "created_at": now.isoformat(timespec="milliseconds"),
           "available_at": (now + timedelta(days=HOLD_DAYS)).isoformat(timespec="milliseconds")}
    made = db().transact_update(REFERRAL_EARNINGS, uid, lambda d: None if d else doc)  # one per friend, even racing
    if made is not None:
        audit(inviter_id, "referral.earned", {"friend": uid, "status": doc["status"], "void_reason": void,
                                              "payment": payment_id})


def _void(e: dict, reason: str) -> bool:
    """Cancel an earning that hasn't been paid out. Returns True if it changed."""
    def go(d: dict | None) -> dict | None:
        if d is None or d.get("status") in ("void", "paid"):
            return None
        return {**d, "status": "void", "void_reason": reason, "voided_at": now_iso()}
    if db().transact_update(REFERRAL_EARNINGS, e["id"], go) is None:
        if e.get("status") == "paid":
            log.warning("referral earning %s refunded after it was paid out (%s)", e["id"], reason)
            audit(e["inviter"], "referral.refund_after_payout", {"friend": e["friend"], "reason": reason})
        return False
    audit(e["inviter"], "referral.voided", {"friend": e["friend"], "reason": reason})
    return True


def void_for_payment(payment_id: str, reason: str = "refunded") -> None:
    for e in db().query(REFERRAL_EARNINGS, payment_id=payment_id):
        _void(e, reason)


def void_for_subscription(subscription_id: str, reason: str = "refunded") -> None:
    for e in db().query(REFERRAL_EARNINGS, subscription_id=subscription_id):
        _void(e, reason)


def _mature(earnings: list[dict]) -> list[dict]:
    """Pending earnings whose hold has passed become available. Done when read, so no scheduler is needed."""
    now = now_iso()
    out = []
    for e in earnings:
        if e.get("status") == "pending" and (e.get("available_at") or "") <= now:
            def go(d: dict | None) -> dict | None:
                return {**d, "status": "available"} if d and d.get("status") == "pending" else None
            e = db().transact_update(REFERRAL_EARNINGS, e["id"], go) or db().get(REFERRAL_EARNINGS, e["id"]) or e
        out.append(e)
    return out


def earnings_of(inviter: str) -> list[dict]:
    return _mature(db().query(REFERRAL_EARNINGS, inviter=inviter))


# ---- the dashboard ----------------------------------------------------------------------------------------------

def mask_email(email: str) -> str:
    """Enough for the inviter to recognise a friend, not enough to harvest addresses."""
    local, _, domain = (email or "").partition("@")
    if not local or not domain:
        return "A friend"
    return f"{local[0]}•••@{domain}"


def _friend_status(f: dict, e: dict | None) -> str:
    if not e:
        return "joined"
    if e["status"] == "void":
        return "cancelled" if e.get("void_reason") in ("refunded", "chargeback", "admin") else "not_counted"
    return e["status"]  # pending | available | paid


def _payout_out(p: dict) -> dict:
    return {k: p.get(k) for k in ("id", "amount_usd", "method", "status", "requested_at", "paid_at", "reference",
                                  "note")} | {"destination": p.get("destination")}


@router.get("")
def mine(u: dict = Depends(current_user)) -> dict:
    friends = newest(db().query(USERS, referred_by=u["id"]), key="referred_at")
    earned = {e["friend"]: e for e in earnings_of(u["id"])}
    total = lambda *s: round(sum(e["amount_usd"] for e in earned.values() if e["status"] in s), 2)  # noqa: E731
    payouts = newest(db().query(PAYOUTS, uid=u["id"]), key="requested_at")
    open_payout = next((p for p in payouts if p.get("status") == "requested"), None)
    available = _unclaimed(earned.values())
    return {
        "code": code_for(u["id"]), "reward": REWARD, "cash_reward_usd": CASH_REWARD_USD, "hold_days": HOLD_DAYS,
        "min_payout_usd": MIN_PAYOUT_USD, "monthly_cap": REFERRER_MONTHLY_CAP,
        "joined": len(friends), "paying": sum(1 for e in earned.values() if e["status"] != "void"),
        "pending_usd": total("pending"), "available_usd": available, "requested_usd": round(sum(
            e["amount_usd"] for e in earned.values() if e["status"] == "available" and e.get("payout_id")), 2),
        "paid_usd": total("paid"),
        "can_request": open_payout is None and available >= MIN_PAYOUT_USD,
        "friends": [{"name": mask_email(f.get("email", "")), "joined_at": f.get("referred_at"),
                     "status": _friend_status(f, earned.get(f["id"])),
                     "available_at": (earned.get(f["id"]) or {}).get("available_at")} for f in friends[:200]],
        "payouts": [_payout_out(p) for p in payouts[:50]],
        "open_payout": _payout_out(open_payout) if open_payout else None,
        "methods": [{"id": k, "name": v} for k, v in PAYOUT_METHODS.items()],
    }


def _unclaimed(earnings) -> float:  # noqa: ANN001
    return round(sum(e["amount_usd"] for e in earnings if e["status"] == "available" and not e.get("payout_id")), 2)


class ClaimIn(BaseModel):
    code: str = Field(min_length=4, max_length=16)


@router.post("/claim")
def claim(body: ClaimIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"ref-claim:{u['id']}", 10, 3600)
    code = body.code.strip().upper()
    ref = db().get(REFERRALS, code)
    if not ref:
        raise HTTPException(404, "That invite link isn't valid.")
    inviter = db().get(USERS, ref["uid"])
    if not inviter or inviter["id"] == u["id"]:
        raise HTTPException(400, "You can't use your own invite link.")
    if u.get("referred_by"):
        raise HTTPException(409, "This account already joined through an invite.")
    created = datetime.fromisoformat(u.get("created_at") or now_iso())
    if datetime.now(timezone.utc) - created > timedelta(days=REFERRAL_WINDOW_DAYS):
        raise HTTPException(409, "Invite links are for new accounts.")
    # the friend's own sign-up credits must have been granted: verified, real, unused inbox within the IP limits
    ip = client_ip(request)
    c = credits.balance(u, ip)
    if not (c.get("signup") == "granted" or (u.get("credits") or {}).get("signup_granted")):
        raise HTTPException(409, "This account can't use an invite.")

    def mark(d: dict | None) -> dict | None:  # once per account, even with two requests racing
        return None if d is None or d.get("referred_by") else {**d, "referred_by": inviter["id"], "referred_at": now_iso()}
    if db().transact_update(USERS, u["id"], mark) is None:
        raise HTTPException(409, "This account already joined through an invite.")
    credits.add(u["id"], REWARD, "free", "referral_joined", inviter=inviter["id"])
    audit(u["id"], "referral.claimed", {"inviter": inviter["id"]}, ip)
    return {"ok": True, "credits": REWARD}


# ---- payouts ----------------------------------------------------------------------------------------------------

class PayoutIn(BaseModel):
    method: str
    destination: str = Field(min_length=3, max_length=200)
    legal_name: str = Field(min_length=2, max_length=120)
    country: str = Field(min_length=2, max_length=60)
    accept_terms: bool


@router.post("/payouts")
def request_payout(body: PayoutIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"ref-payout:{u['id']}", 5, 3600)
    if body.method not in PAYOUT_METHODS:
        raise HTTPException(400, "Choose PayPal or Wise.")
    dest = body.destination.strip()
    if not EMAIL_RE.match(dest):
        raise HTTPException(400, f"Enter the email address of your {PAYOUT_METHODS[body.method]} account.")
    if not body.accept_terms:
        raise HTTPException(400, "Please accept the referral terms.")
    if not _unclaimed(earnings_of(u["id"])) >= MIN_PAYOUT_USD:
        raise HTTPException(409, f"You can request a payout once you have ${MIN_PAYOUT_USD:.0f} ready.")
    pid = new_id()

    def lock(d: dict | None) -> dict | None:  # one open payout per user, even with two requests racing
        return None if d is None or d.get("payout_open") else {**d, "payout_open": pid}
    if db().transact_update(USERS, u["id"], lock) is None:
        raise HTTPException(409, "You already have a payout on its way.")
    claimed: list[dict] = []
    for e in earnings_of(u["id"]):
        def take(d: dict | None) -> dict | None:
            return {**d, "payout_id": pid} if d and d.get("status") == "available" and not d.get("payout_id") else None
        got = db().transact_update(REFERRAL_EARNINGS, e["id"], take)
        if got is not None:
            claimed.append(got)
    amount = round(sum(e["amount_usd"] for e in claimed), 2)
    if amount < MIN_PAYOUT_USD:  # something else changed in between: give it all back
        for e in claimed:
            db().update(REFERRAL_EARNINGS, e["id"], {"payout_id": None})
        db().update(USERS, u["id"], {"payout_open": None})
        raise HTTPException(409, f"You can request a payout once you have ${MIN_PAYOUT_USD:.0f} ready.")
    doc = {"uid": u["id"], "email": u.get("email"), "amount_usd": amount, "method": body.method,
           "destination": dest, "legal_name": body.legal_name.strip(), "country": body.country.strip(),
           "earnings": [e["id"] for e in claimed], "status": "requested", "requested_at": now_iso(),
           "paid_at": None, "reference": None, "note": None}
    db().put(PAYOUTS, pid, doc)
    audit(u["id"], "referral.payout_requested", {"payout": pid, "amount_usd": amount, "method": body.method},
          client_ip(request))
    admin_alert("A referral payout was requested",
                [f"{u.get('email') or u['id']} asked for ${amount:.2f} by {PAYOUT_METHODS[body.method]}.",
                 f"Send it to: {dest} ({doc['legal_name']}, {doc['country']})",
                 f"It covers {len(claimed)} paying friend(s). Payout id: {pid}",
                 "Pay it, then mark it paid on the SEKT admin page."])
    return {"ok": True, "payout": _payout_out({**doc, "id": pid})}


# ---- link visits and the insights dashboard -------------------------------------------------------------------

VISIT_DAYS_KEPT = 400  # a little over a year of daily visit counts per code
CODE_RE = re.compile(r"^[A-HJ-NP-Z2-9]{6,12}$")


class VisitIn(BaseModel):
    code: str = Field(min_length=4, max_length=16)


@router.post("/visit")
def visit(body: VisitIn, request: Request) -> dict:
    """Someone opened an invite link. Counted once per browser (the page only calls this for a new code), and capped
    per IP so a refresh loop can't inflate anyone's numbers. Nothing about the visitor is stored."""
    code = body.code.strip().upper()
    if not CODE_RE.match(code):
        return {"ok": True}
    ip = client_ip(request)
    limiter.hit(f"ref-visit:{ip}", 30, 3600)
    limiter.hit(f"ref-visit:{ip}:{code}", 3, 86400)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=VISIT_DAYS_KEPT)).strftime("%Y-%m-%d")

    def bump(d: dict | None) -> dict | None:
        if d is None:
            return None  # unknown code: don't create anything
        visits = {k: v for k, v in (d.get("visits") or {}).items() if k >= cutoff}
        visits[day] = int(visits.get(day, 0)) + 1
        return {**d, "visits": visits, "visits_since": d.get("visits_since") or day}
    db().transact_update(REFERRALS, code, bump)
    return {"ok": True}


def _day(iso: str | None) -> str:
    return (iso or "")[:10]


@router.get("/insights")
def insights(u: dict = Depends(current_user)) -> dict:
    """Day-by-day numbers for the referral dashboard: link visits, sign-ups, subscriptions and money, plus what
    unlocks next. Built from the same records as GET /api/referrals, so the two always agree."""
    code = code_for(u["id"])
    ref = db().get(REFERRALS, code) or {}
    friends = db().query(USERS, referred_by=u["id"])
    earnings = earnings_of(u["id"])
    counted = [e for e in earnings if e.get("status") != "void"]
    visits: dict[str, int] = {k: int(v) for k, v in (ref.get("visits") or {}).items()}

    joins: dict[str, int] = {}
    for f in friends:
        d = _day(f.get("referred_at"))
        if d:
            joins[d] = joins.get(d, 0) + 1
    subs: dict[str, int] = {}
    money: dict[str, float] = {}
    for e in counted:
        d = _day(e.get("created_at"))
        subs[d] = subs.get(d, 0) + 1
        money[d] = round(money.get(d, 0) + e["amount_usd"], 2)

    first = min([*visits, *joins, *subs] or [_day(now_iso())])
    start = datetime.fromisoformat(first).date()
    today = datetime.now(timezone.utc).date()
    start = min(start, today - timedelta(days=89))  # always at least 90 days, so the charts have a shape
    days = []
    d = start
    while d <= today:
        k = d.isoformat()
        days.append({"d": k, "visits": visits.get(k, 0), "joins": joins.get(k, 0), "subs": subs.get(k, 0),
                     "usd": money.get(k, 0)})
        d += timedelta(days=1)

    by_status: dict[str, int] = {}
    earned_by = {e["friend"]: e for e in earnings}
    for f in friends:
        s = _friend_status(f, earned_by.get(f["id"]))
        by_status[s] = by_status.get(s, 0) + 1
    plans: dict[str, int] = {}
    for e in counted:
        plans[e.get("plan") or "other"] = plans.get(e.get("plan") or "other", 0) + 1

    lag = []  # days from sign-up to first payment
    joined_at = {f["id"]: f.get("referred_at") for f in friends}
    for e in counted:
        j = joined_at.get(e["friend"])
        if j and e.get("created_at"):
            lag.append((datetime.fromisoformat(e["created_at"]) - datetime.fromisoformat(j)).total_seconds() / 86400)

    unlocks = sorted(({"at": e["available_at"], "usd": e["amount_usd"]} for e in counted if e["status"] == "pending"),
                     key=lambda x: x["at"])
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    return {
        "code": code, "today": today.isoformat(), "visits_since": ref.get("visits_since"),
        "days": days,
        "totals": {"visits": sum(visits.values()), "joins": len(friends), "subs": len(counted),
                   "earned_usd": round(sum(e["amount_usd"] for e in counted), 2),
                   "voided": sum(1 for e in earnings if e.get("status") == "void")},
        "by_status": by_status, "plans": plans,
        "avg_days_to_pay": round(sum(lag) / len(lag), 1) if lag else None,
        "month_count": sum(1 for e in counted if (e.get("created_at") or "").startswith(month)),
        "monthly_cap": REFERRER_MONTHLY_CAP, "cash_reward_usd": CASH_REWARD_USD,
        "unlocks": unlocks[:20],
    }
