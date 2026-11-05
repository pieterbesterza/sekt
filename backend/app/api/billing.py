"""Plans and PayFast subscriptions.

Checkout returns signed form fields; the browser posts them to PayFast. PayFast then calls /api/billing/payfast/itn
for the first payment, every renewal and cancellations; only those verified notifications change a user's plan.
Until SEKT_BILLING=1 only admins can check out (for testing in the PayFast sandbox).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from .. import credits, payfast
from ..config import settings
from ..plans import PLANS, plan_for, public_plans
from ..security import audit, client_ip, current_user, limiter
from ..store import CREDITS, ORDERS, PAYMENTS, SUBSCRIPTIONS, USERS, db, new_id, newest, now_iso

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["billing"])

GRACE = timedelta(days=3)  # a renewal can arrive a little late without the plan lapsing


def can_checkout(u: dict) -> bool:
    return settings.billing_enabled or bool(u.get("is_admin")) or (
        u.get("email_verified") and u.get("email", "").lower() in settings.billing_testers)


@router.get("/plans")
def plans() -> dict:
    return {"plans": public_plans(), "billing_enabled": settings.billing_enabled, "currency": "ZAR",
            "payfast_mode": settings.payfast_mode,
            "packs": [{"id": k, **v} for k, v in credits.PACKS.items()], "signup_credits": settings.signup_credits,
            "model_credits": credits.MODEL_COST}


class CheckoutIn(BaseModel):
    plan: str
    period: str = "month"


def _site_origin(request: Request) -> str:
    origin = request.headers.get("origin", "")
    if origin in settings.public_origins:
        return origin
    return next((o for o in settings.public_origins if o.startswith("https://")), settings.public_origins[0])


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, request: Request, u: dict = Depends(current_user)) -> dict:
    if body.plan not in PLANS or body.plan == "free" or body.period not in ("month", "year"):
        raise HTTPException(400, "Unknown plan")
    if not can_checkout(u):
        raise HTTPException(503, "Paid plans aren't available yet. They're coming soon.")
    if settings.payfast_mode == "live" and settings.payfast_merchant_id == "10000100":
        raise HTTPException(503, "Payments aren't configured yet.")  # never take live payments on sandbox details
    limiter.hit(f"checkout:{u['id']}", 10, 3600)
    active = [s for s in db().query(SUBSCRIPTIONS, uid=u["id"]) if s.get("status") == "active"]
    if any(s["plan"] == body.plan and s["period"] == body.period for s in active):
        raise HTTPException(409, "You're already on this plan.")
    plan = PLANS[body.plan]
    amount = plan.price_zar_month if body.period == "month" else plan.price_zar_year
    sid = new_id()
    db().put(SUBSCRIPTIONS, sid, {"uid": u["id"], "plan": plan.id, "period": body.period, "amount": amount,
                                  "currency": "ZAR", "status": "pending", "mode": settings.payfast_mode,
                                  "token": None, "created_at": now_iso(),
                                  # switching plans: the old subscription is cancelled once this one is paid
                                  "replaces": [s["id"] for s in active]})
    site = _site_origin(request)
    fields = payfast.checkout_fields(
        m_payment_id=sid, amount=amount, email=u["email"], name=u.get("name") or "",
        item_name=f"SEKT {plan.name} ({'monthly' if body.period == 'month' else 'yearly'})",
        return_url=f"{site}/wallet?billing=done", cancel_url=f"{site}/pricing?billing=cancelled",
        notify_url=f"{settings.public_api}/api/billing/payfast/itn",
        custom={"custom_str1": u["id"], "custom_str2": plan.id, "custom_str3": body.period},
        frequency=payfast.MONTHLY if body.period == "month" else payfast.ANNUAL)
    audit(u["id"], "billing.checkout", {"plan": plan.id, "period": body.period, "mode": settings.payfast_mode},
          client_ip(request))
    return {"url": payfast.process_url(), "fields": fields, "mode": settings.payfast_mode}


class TopupIn(BaseModel):
    pack: str


@router.post("/billing/topup")
def topup(body: TopupIn, request: Request, u: dict = Depends(current_user)) -> dict:
    """A one-off PayFast payment for a pack of AI credits."""
    pack = credits.PACKS.get(body.pack)
    if not pack:
        raise HTTPException(400, "Unknown pack")
    if not can_checkout(u):
        raise HTTPException(503, "Credit packs aren't available yet. They're coming soon.")
    if settings.payfast_mode == "live" and settings.payfast_merchant_id == "10000100":
        raise HTTPException(503, "Payments aren't configured yet.")
    limiter.hit(f"checkout:{u['id']}", 10, 3600)
    oid = new_id()
    db().put(ORDERS, oid, {"uid": u["id"], "kind": "topup", "pack": body.pack, "credits": pack["credits"],
                           "amount": pack["zar"], "currency": "ZAR", "status": "pending",
                           "mode": settings.payfast_mode, "created_at": now_iso()})
    site = _site_origin(request)
    fields = payfast.checkout_fields(
        m_payment_id=oid, amount=pack["zar"], email=u["email"], name=u.get("name") or "",
        item_name=f"SEKT {pack['credits']} AI credits", return_url=f"{site}/wallet?billing=topup",
        cancel_url=f"{site}/pricing?billing=cancelled", notify_url=f"{settings.public_api}/api/billing/payfast/itn",
        custom={"custom_str1": u["id"], "custom_str2": f"topup-{body.pack}"}, frequency=None)
    audit(u["id"], "billing.topup_checkout", {"pack": body.pack, "mode": settings.payfast_mode}, client_ip(request))
    return {"url": payfast.process_url(), "fields": fields, "mode": settings.payfast_mode}


@router.post("/billing/payfast/itn", include_in_schema=False)
async def payfast_itn(request: Request) -> PlainTextResponse:
    """PayFast's server-to-server payment notification. Never trusted until every check passes."""
    ip = client_ip(request)
    limiter.hit(f"itn:{ip}", 120, 60)
    pairs = parse_qsl((await request.body()).decode("utf-8", "replace"), keep_blank_values=True)
    data = dict(pairs)
    sub = db().get(SUBSCRIPTIONS, data.get("m_payment_id", "")) if data.get("m_payment_id") else None
    if not sub and data.get("token"):  # renewals are matched by the subscription token as a fallback
        sub = next(iter(db().query(SUBSCRIPTIONS, token=data["token"])), None)
    order = db().get(ORDERS, data["m_payment_id"]) if not sub and data.get("m_payment_id") else None
    target = sub or order
    problems = []
    if not payfast.itn_signature_ok(pairs):
        problems.append("signature")
    if not payfast.source_ok(ip):
        problems.append(f"source {ip}")
    if data.get("merchant_id") != settings.payfast_merchant_id:
        problems.append("merchant")
    if not target:
        problems.append("unknown subscription or order")
    elif data.get("payment_status") == "COMPLETE" and abs(float(data.get("amount_gross") or 0) - target["amount"]) > 0.01:
        problems.append("amount")
    if not problems and not payfast.server_confirms(pairs):
        problems.append("server confirmation")
    if problems:
        log.warning("rejected payfast itn %s: %s", data.get("m_payment_id"), ", ".join(problems))
        raise HTTPException(400, "Invalid notification")
    if sub:
        _apply(sub, data)
    else:
        _apply_order(order, data)
    return PlainTextResponse("OK")


def _apply_order(order: dict, data: dict) -> None:
    if data.get("payment_status") != "COMPLETE":
        if data.get("payment_status") in ("CANCELLED", "FAILED"):
            db().update(ORDERS, order["id"], {"status": data["payment_status"].lower()})
        return
    pid = data.get("pf_payment_id") or new_id()
    if order.get("status") == "paid" or db().get(PAYMENTS, pid):
        return  # applied already (PayFast retries notifications)
    db().put(PAYMENTS, pid, {"uid": order["uid"], "order_id": order["id"], "kind": "topup",
                             "amount_gross": float(data.get("amount_gross") or 0),
                             "amount_fee": float(data.get("amount_fee") or 0),
                             "amount_net": float(data.get("amount_net") or 0), "currency": "ZAR",
                             "mode": order.get("mode"), "item_name": data.get("item_name", ""),
                             "created_at": now_iso()})
    db().update(ORDERS, order["id"], {"status": "paid", "paid_at": now_iso(), "pf_payment_id": pid})
    credits.add(order["uid"], order["credits"], "topup", "topup_purchase", order_id=order["id"], pf=pid)
    audit(order["uid"], "billing.topup_paid", {"credits": order["credits"], "amount": data.get("amount_gross")})


def _apply(sub: dict, data: dict) -> None:
    status, uid, now = data.get("payment_status"), sub["uid"], datetime.now(timezone.utc)
    if status == "COMPLETE" and sub.get("status") in ("cancelled", "cancel_pending"):
        # charged after the customer cancelled: record it for a refund, stop the subscription again, add nothing
        pid = data.get("pf_payment_id") or new_id()
        if not db().get(PAYMENTS, pid):
            db().put(PAYMENTS, pid, {"uid": uid, "subscription_id": sub["id"], "plan": sub["plan"],
                                     "amount_gross": float(data.get("amount_gross") or 0), "currency": "ZAR",
                                     "mode": sub.get("mode"), "item_name": data.get("item_name", ""),
                                     "refund_due": True, "created_at": now_iso()})
            log.error("billing_charged_after_cancel subscription=%s uid=%s pf=%s - REFUND THIS PAYMENT",
                      sub["id"], uid, pid)
            audit(uid, "billing.charged_after_cancel", {"pf": pid, "amount": data.get("amount_gross")})
        cancel_at_payfast(sub)
        return
    if status == "COMPLETE":
        pid = data.get("pf_payment_id") or new_id()
        if db().get(PAYMENTS, pid):
            return  # PayFast retries notifications; apply each payment once
        db().put(PAYMENTS, pid, {"uid": uid, "subscription_id": sub["id"], "plan": sub["plan"],
                                 "period": sub["period"], "amount_gross": float(data.get("amount_gross") or 0),
                                 "amount_fee": float(data.get("amount_fee") or 0),
                                 "amount_net": float(data.get("amount_net") or 0), "currency": "ZAR",
                                 "mode": sub.get("mode"), "item_name": data.get("item_name", ""),
                                 "created_at": now_iso()})
        # each payment buys one period, counted from the end of the period already paid (never from the grace)
        paid_to = datetime.fromisoformat(sub["paid_until"]) if sub.get("paid_until") else now
        period_end = add_period(max(now, paid_to), sub["period"])
        until = period_end + GRACE
        first = sub.get("status") != "active"
        db().update(SUBSCRIPTIONS, sub["id"], {"status": "active", "token": data.get("token") or sub.get("token"),
                                               "last_payment_at": now_iso(), "paid_until": period_end.isoformat()})
        if first:
            for old_id in sub.get("replaces") or []:  # plan switch: stop billing the old plan
                old = db().get(SUBSCRIPTIONS, old_id)
                if old and old.get("status") == "active":
                    cancel_at_payfast(old)  # retried later if PayFast can't be reached
        if db().get(USERS, uid):
            db().update(USERS, uid, {"plan": sub["plan"], "plan_until": until.isoformat(),
                                     "subscription_id": sub["id"]})
        audit(uid, "billing.payment", {"plan": sub["plan"], "amount": data.get("amount_gross"), "pf": pid})
    elif status == "CANCELLED":
        db().update(SUBSCRIPTIONS, sub["id"], {"status": "cancelled", "cancelled_at": now_iso()})
        audit(uid, "billing.cancelled", {"plan": sub["plan"], "by": "payfast"})
    else:
        log.warning("payfast itn for %s with status %s (no change)", sub["id"], status)


def add_period(start: datetime, period: str) -> datetime:
    """One calendar month (clamped to the month's last day) or one year later."""
    if period == "year":
        try:
            return start.replace(year=start.year + 1)
        except ValueError:  # 29 February
            return start.replace(year=start.year + 1, day=28)
    y, m = (start.year + 1, 1) if start.month == 12 else (start.year, start.month + 1)
    for day in (start.day, 30, 29, 28):
        try:
            return start.replace(year=y, month=m, day=day)
        except ValueError:
            continue
    raise ValueError("unreachable")


def subscription_out(s: dict) -> dict:
    out = {k: s.get(k) for k in ("id", "plan", "period", "amount", "currency", "status", "mode", "created_at",
                                 "last_payment_at", "paid_until", "cancelled_at", "provider")}
    if s.get("status") == "cancel_pending":  # for the customer it is cancelled; we're still telling PayFast
        out["status"], out["cancelled_at"] = "cancelled", s.get("cancel_requested_at")
    return out


@router.get("/billing")
def billing(u: dict = Depends(current_user)) -> dict:
    retry_pending_cancellations(u["id"])
    subs = [s for s in newest(db().query(SUBSCRIPTIONS, uid=u["id"])) if s.get("status") != "pending"]
    pays = [p for p in newest(db().query(PAYMENTS, uid=u["id"]), limit=50) if not p.get("refund_due")]
    return {"plan": plan_for(u).id, "plan_until": u.get("plan_until") if plan_for(u).id != "free" else None,
            "subscription": subscription_out(subs[0]) if subs else None,
            "payments": [{k: p.get(k) for k in ("id", "plan", "period", "amount_gross", "currency", "mode",
                                                 "item_name", "created_at")} for p in pays],
            "can_checkout": can_checkout(u), "mode": settings.payfast_mode}


@router.get("/wallet")
def wallet(request: Request, u: dict = Depends(current_user)) -> dict:
    """Credits, what they were spent on, the packs for sale and the subscription, in one place."""
    bal = credits.balance(u, client_ip(request))
    history = newest(db().query(CREDITS, uid=u["id"]), limit=60)
    return {"credits": bal,
            "history": [{k: h.get(k) for k in ("id", "delta", "reason", "bucket", "balance_after", "model",
                                                "created_at")} for h in history],
            "packs": [{"id": k, **v} for k, v in credits.PACKS.items()], "model_credits": credits.MODEL_COST,
            "can_checkout": can_checkout(u)}


@router.post("/billing/cancel")
def cancel(request: Request, u: dict = Depends(current_user)) -> dict:
    """Cancelling always succeeds on our side, straight away. PayFast is told to stop charging; if it can't be
    reached the cancellation is kept as pending, retried, and the owner is alerted. Never an error for the user."""
    active = [s for s in db().query(SUBSCRIPTIONS, uid=u["id"]) if s.get("status") in ("active", "cancel_pending")]
    if not active:
        raise HTTPException(404, "You don't have an active subscription.")
    for s in active:
        if s.get("provider") == "play":  # bought in the Android app: Google stops the renewals
            from .play import cancel_subscription
            cancel_subscription(s)
        else:
            cancel_at_payfast(s)
        audit(u["id"], "billing.cancelled", {"plan": s["plan"], "by": "user"}, client_ip(request))
    out = billing(u)
    out["cancelled"] = True
    return out


def cancel_at_payfast(s: dict) -> bool:
    """Stop future charges. The plan stays until the end of the period already paid for. Returns True once PayFast
    has confirmed (or there was nothing to cancel there)."""
    first = s.get("status") == "active"
    fields: dict = {"cancel_requested_at": s.get("cancel_requested_at") or now_iso()}
    if s.get("token"):
        try:
            payfast.cancel_subscription(s["token"])
        except payfast.PayFastError:
            log.error("billing_cancel_failed subscription=%s uid=%s", s["id"], s.get("uid"))  # alerts the owner
            db().update(SUBSCRIPTIONS, s["id"], fields | {"status": "cancel_pending",
                                                          "cancel_attempts": s.get("cancel_attempts", 0) + 1})
            return False
    db().update(SUBSCRIPTIONS, s["id"], fields | {"status": "cancelled", "cancelled_at": now_iso()})
    if not first:
        log.info("billing_cancel_retry_succeeded subscription=%s", s["id"])
    return True


def retry_pending_cancellations(uid: str | None = None) -> None:
    """Try PayFast again for cancellations it didn't confirm (called on billing visits, ITNs and admin views)."""
    pending = db().query(SUBSCRIPTIONS, status="cancel_pending")
    for s in pending if uid is None else [p for p in pending if p.get("uid") == uid]:
        cancel_at_payfast(s)
