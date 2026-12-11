"""Plans, subscriptions and credit packs, sold through Dodo Payments (merchant of record: it charges the customer,
handles sales tax and VAT, and pays SEKT out).

Checkout: the server creates a Dodo checkout session for the right product (metadata says who it's for and what it
buys) and the browser goes to Dodo's hosted checkout, then back to the wallet. Only signed webhooks
(/api/billing/dodo/webhook) change a plan or add credits: payment.succeeded is a payment (first, renewal or plan
change), subscription.* keeps the plan in step with Dodo (on hold, cancelled, plan switches), refund.succeeded and
dispute.* report refunds and chargebacks. Until SEKT_BILLING=1 only admins and testers can check out.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import credits, dodo
from . import referrals
from ..alerts import admin_alert
from ..config import settings
from ..plans import PLANS, plan_for, public_plans
from ..security import audit, client_ip, current_user, limiter
from ..store import CREDITS, ORDERS, PAYMENTS, SUBSCRIPTIONS, USERS, db, new_id, newest, now_iso

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["billing"])

GRACE = timedelta(days=3)  # a renewal can arrive a little late without the plan lapsing
LIVE_STATES = ("active", "past_due")  # subscriptions that will still try to charge
PROVIDER = "dodo"


def can_checkout(u: dict) -> bool:
    return settings.billing_enabled or bool(u.get("is_admin")) or (
        u.get("email_verified") and u.get("email", "").lower() in settings.billing_testers)


@router.get("/plans")
def plans() -> dict:
    return {"plans": public_plans(), "billing_enabled": settings.billing_enabled, "currency": "USD",
            "mode": settings.pay_mode,
            "packs": [{"id": k, **v} for k, v in credits.PACKS.items()], "signup_credits": settings.signup_credits,
            "model_credits": credits.MODEL_COST}


def _iso(ts: str | None) -> str | None:
    """Dodo's timestamps ("...Z", maybe microseconds) in the form the rest of SEKT compares as strings."""
    if not ts:
        return None
    return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).astimezone(timezone.utc).isoformat()


def _dodo_or_503() -> None:
    if not dodo.configured():
        raise HTTPException(503, "Payments aren't configured yet.")


def _customer_field() -> str:
    return f"dodo_customer_{settings.pay_mode}"  # one per mode: test-mode customers don't exist live


def _customer(u: dict) -> dict:
    """Who the checkout is for: the Dodo customer we already know, or the email (Dodo reuses a customer with it)."""
    if u.get(_customer_field()):
        return {"customer_id": u[_customer_field()]}
    return {"email": u["email"], **({"name": u["name"][:100]} if u.get("name") else {})}


def _site(request: Request) -> str:
    """Where to send the customer back to: the site they're on, if it's one of ours."""
    origin = (request.headers.get("origin") or "").rstrip("/")
    return origin if origin in settings.public_origins else settings.public_origins[0]


def _checkout_out(session: dict) -> dict:
    return {"checkout_url": session["checkout_url"], "mode": settings.pay_mode}


def _fail(e: dodo.DodoError) -> HTTPException:
    return HTTPException(502, str(e))


class CheckoutIn(BaseModel):
    plan: str
    period: str = "month"


@router.post("/billing/checkout")
def checkout(body: CheckoutIn, request: Request, u: dict = Depends(current_user)) -> dict:
    if body.plan not in PLANS or body.plan == "free" or body.period not in ("month", "year"):
        raise HTTPException(400, "Unknown plan")
    if not can_checkout(u):
        raise HTTPException(503, "Paid plans aren't available yet. They're coming soon.")
    _dodo_or_503()
    limiter.hit(f"checkout:{u['id']}", 10, 3600)
    active = [s for s in db().query(SUBSCRIPTIONS, uid=u["id"]) if s.get("status") in LIVE_STATES]
    if any(s["plan"] == body.plan and s["period"] == body.period for s in active):
        raise HTTPException(409, "You're already on this plan.")
    key = f"{body.plan}:{body.period}"
    try:
        pid = dodo.product_id(key)
        current = next((s for s in active if s.get("provider") == PROVIDER and s.get("dodo_id")), None)
        if current:  # switching plan or period: change the subscription Dodo already bills
            return _switch(u, current, key, pid, request)
        sid = new_subscription(u, body.plan, body.period, active)
        session = dodo.create_checkout(pid, _customer(u), {"uid": u["id"], "kind": "subscription", "sid": sid},
                                       f"{_site(request)}/wallet?billing=done")
    except dodo.DodoError as e:
        raise _fail(e) from e
    db().update(SUBSCRIPTIONS, sid, {"checkout_id": session["session_id"]})
    audit(u["id"], "billing.checkout", {"plan": body.plan, "period": body.period, "mode": settings.pay_mode},
          client_ip(request))
    return _checkout_out(session)


def _switch(u: dict, sub: dict, key: str, pid: str, request: Request) -> dict:
    """Upgrade, downgrade or change period straight away: Dodo credits the unused time and charges the new plan
    on the card it already has. If the charge fails nothing changes."""
    try:
        data = dodo.change_subscription(sub["dodo_id"], pid)
    except dodo.DodoError as e:
        if getattr(e, "status", 0) in (400, 402, 409, 422):
            raise HTTPException(402, "We couldn't charge the difference to your saved card. Update your payment "
                                     "details under Manage payments, then try again.") from e
        raise
    cur = _sync_subscription(sub, data, now_iso())
    audit(u["id"], "billing.switch", {"from": f"{sub['plan']}:{sub['period']}", "to": key}, client_ip(request))
    return {"changed": True, "plan": cur["plan"], "period": cur["period"], "mode": settings.pay_mode}


class TopupIn(BaseModel):
    pack: str


@router.post("/billing/topup")
def topup(body: TopupIn, request: Request, u: dict = Depends(current_user)) -> dict:
    """A one-off payment for a pack of AI credits."""
    if body.pack not in credits.PACKS:
        raise HTTPException(400, "Unknown pack")
    if not can_checkout(u):
        raise HTTPException(503, "Credit packs aren't available yet. They're coming soon.")
    _dodo_or_503()
    limiter.hit(f"checkout:{u['id']}", 10, 3600)
    try:
        pid = dodo.product_id(f"pack:{body.pack}")
        oid = new_order(u, body.pack)
        session = dodo.create_checkout(pid, _customer(u), {"uid": u["id"], "kind": "topup", "oid": oid},
                                       f"{_site(request)}/wallet?billing=topup")
    except dodo.DodoError as e:
        raise _fail(e) from e
    db().update(ORDERS, oid, {"checkout_id": session["session_id"]})
    audit(u["id"], "billing.topup_checkout", {"pack": body.pack, "mode": settings.pay_mode}, client_ip(request))
    return _checkout_out(session)


def new_subscription(u: dict, plan_id: str, period: str, active: list[dict]) -> str:
    """The pending subscription a checkout pays for."""
    plan = PLANS[plan_id]
    sid = new_id()
    db().put(SUBSCRIPTIONS, sid, {"uid": u["id"], "plan": plan.id, "period": period, "provider": PROVIDER,
                                  "amount": plan.price_month if period == "month" else plan.price_year,
                                  "currency": "USD", "status": "pending", "mode": settings.pay_mode,
                                  "dodo_id": None, "created_at": now_iso(),
                                  # bought on the website while another subscription (say Google Play) is
                                  # running: that one is stopped once this one is paid
                                  "replaces": [s["id"] for s in active]})
    return sid


def new_order(u: dict, pack_id: str) -> str:
    pack = credits.PACKS[pack_id]
    oid = new_id()
    db().put(ORDERS, oid, {"uid": u["id"], "kind": "topup", "pack": pack_id, "credits": pack["credits"],
                           "amount": pack["usd"], "currency": "USD", "status": "pending",
                           "mode": settings.pay_mode, "created_at": now_iso()})
    return oid


# ---------------------------------------------------------------- webhooks

@router.post("/billing/dodo/webhook", include_in_schema=False)
async def dodo_webhook(request: Request) -> dict:
    """Dodo's signed notifications. Anything that fails returns an error so Dodo retries it; every handler can
    safely run twice, and they don't depend on the order webhooks arrive in."""
    limiter.hit(f"dodo-hook:{client_ip(request)}", 300, 60)
    raw = await request.body()
    if not dodo.signature_ok({k: request.headers.get(k, "") for k in
                              ("webhook-id", "webhook-timestamp", "webhook-signature")}, raw):
        log.warning("rejected dodo webhook from %s: bad signature", client_ip(request))
        raise HTTPException(401, "Invalid signature")
    ev = json.loads(raw)
    kind, data, at = ev.get("type", ""), ev.get("data") or {}, ev.get("timestamp") or now_iso()
    log.info("dodo %s %s", kind, data.get("payment_id") or data.get("subscription_id") or data.get("refund_id")
             or data.get("dispute_id"))
    try:
        if kind == "payment.succeeded":
            _payment_succeeded(data)
        elif kind.startswith("subscription."):
            _subscription_event(data, _iso(at) or now_iso())
        elif kind == "refund.succeeded":
            _refunded(data.get("payment_id", ""), "refund", partial=bool(data.get("is_partial")),
                      ref=data.get("refund_id"))
        elif kind.startswith("dispute."):
            _dispute(kind, data)
    except dodo.DodoError as e:
        raise HTTPException(502, "Dodo couldn't be reached; retry later") from e
    retry_pending_cancellations()
    return {"ok": True}


def _cents(v) -> float:
    return round(int(v) / 100, 2) if v not in (None, "") else 0.0


def _payment_doc(p: dict, **fields) -> dict:
    gross, tax = _cents(p.get("total_amount")), _cents(p.get("tax"))
    if (p.get("settlement_currency") or "USD") == "USD" and p.get("settlement_amount") is not None:
        net = round(_cents(p["settlement_amount"]) - _cents(p.get("settlement_tax")), 2)
    else:
        net = round(gross - tax, 2)
    names = [PRODUCT_NAMES.get(dodo.key_for(i.get("product_id")), "") for i in p.get("product_cart") or []]
    if fields.get("plan") and fields.get("period"):  # subscription payments carry no cart
        names.insert(0, PRODUCT_NAMES.get(f"{fields['plan']}:{fields['period']}", ""))
    return {"provider": PROVIDER, "transaction_id": p["payment_id"], "currency": p.get("currency") or "USD",
            "amount_gross": gross, "amount_tax": tax, "amount_fee": max(round(gross - tax - net, 2), 0.0),
            "amount_net": net, "item_name": next((n for n in names if n), "SEKT"), "created_at": now_iso(), **fields}


PRODUCT_NAMES = {**{f"{p}:{per}": f"SEKT {PLANS[p].name} ({'monthly' if per == 'month' else 'yearly'})"
                    for p in ("creator", "pro") for per in ("month", "year")},
                 **{f"pack:{k}": f"SEKT {v['credits']} AI credits" for k, v in credits.PACKS.items()}}


def _record_payment(pid: str, doc: dict) -> None:
    """The receipt the customer sees. Written last and idempotently: it records a grant, it doesn't guard one."""
    if not db().get(PAYMENTS, pid):
        db().put(PAYMENTS, pid, doc)


def _remember_customer(uid: str, p: dict) -> None:
    cid = (p.get("customer") or {}).get("customer_id")
    u = db().get(USERS, uid) if cid else None
    if u and u.get(_customer_field()) != cid:
        db().update(USERS, uid, {_customer_field(): cid})


def _payment_succeeded(p: dict) -> None:
    md = p.get("metadata") or {}
    if db().get(PAYMENTS, p["payment_id"]):
        return  # the receipt is written last, so this payment was applied in full
    if p.get("is_update_payment_method"):
        return  # a card check, not a purchase
    sub_id = p.get("subscription_id") or next(iter(p.get("subscription_ids") or []), None)
    if md.get("kind") == "topup" and not sub_id:
        order = db().get(ORDERS, md.get("oid", ""))
        keys = [dodo.key_for(i.get("product_id")) for i in p.get("product_cart") or []]
        if not order or order["uid"] != md.get("uid") or f"pack:{order['pack']}" not in keys:
            log.error("dodo payment %s doesn't match order %s", p["payment_id"], md.get("oid"))
            return
        _apply_order(order, p)
    elif sub_id:
        _subscription_paid(p, sub_id)
    else:
        log.warning("dodo payment %s isn't for anything SEKT sells (metadata %s)", p["payment_id"], md)


def _apply_order(order: dict, p: dict) -> None:
    """A credit pack. The grant and its once-only check happen in one transaction on the user (credits.add), so
    a webhook that fails half-way is finished by Dodo's retry, and a duplicate can't add credits twice."""
    pid = p["payment_id"]
    fresh = order.get("status") != "paid"
    credits.add(order["uid"], order["credits"], "topup", "topup_purchase", once=f"dodo:{pid}",
                order_id=order["id"], transaction=pid)
    if fresh:
        db().update(ORDERS, order["id"], {"status": "paid", "paid_at": now_iso(), "transaction_id": pid})
    _remember_customer(order["uid"], p)
    _record_payment(pid, _payment_doc(p, uid=order["uid"], order_id=order["id"], kind="topup",
                                      credits=order["credits"], mode=order.get("mode")))
    if fresh:
        audit(order["uid"], "billing.topup_paid", {"credits": order["credits"], "transaction": pid})


def _find_subscription(dodo_id: str | None, sid: str | None = None, checkout: str | None = None) -> dict | None:
    if dodo_id:
        hit = next(iter(db().query(SUBSCRIPTIONS, dodo_id=dodo_id)), None)
        if hit:
            return hit
    if sid:
        hit = db().get(SUBSCRIPTIONS, sid)
        if hit:
            return hit
    if checkout:
        return next(iter(db().query(SUBSCRIPTIONS, checkout_id=checkout)), None)
    return None


def _plan_key(product: str | None) -> tuple[str, str] | None:
    plan, _, period = dodo.key_for(product).partition(":")
    if plan in PLANS and plan != "free" and period in ("month", "year"):
        return plan, period
    return None


def _subscription_paid(p: dict, sub_id: str) -> None:
    md = p.get("metadata") or {}
    sub = _find_subscription(sub_id, md.get("sid"), p.get("checkout_session_id"))
    if not sub:
        # the first payment always carries our id; anything else can only be a subscription made by hand in Dodo
        log.error("dodo payment %s for unknown subscription %s", p["payment_id"], sub_id)
        raise HTTPException(409, "Unknown subscription")  # Dodo retries
    if not sub.get("dodo_id"):
        db().update(SUBSCRIPTIONS, sub["id"], {"dodo_id": sub_id})
        sub = {**sub, "dodo_id": sub_id}
    if sub.get("status") in ("cancelled", "cancel_pending") and p.get("charge_type") == "renewal":
        _refund_due(sub, p)
        return
    live = dodo.subscription(sub_id)  # what the payment bought: the plan now and the end of the paid period
    key = _plan_key(live.get("product_id")) or (sub["plan"], sub["period"])
    period = next((x for x in p.get("service_periods") or [] if x.get("subscription_id") == sub_id), None)
    ends = _iso((period or {}).get("ends_at")) or _iso(live.get("next_billing_date"))

    def paid(s: dict | None) -> dict | None:
        if s is None:
            return None
        out = {**s, "plan": key[0], "period": key[1], "last_payment_at": now_iso()}
        if s.get("status") in ("pending", "past_due", "active"):
            out["status"] = "active"
        if ends and ends > (s.get("paid_until") or ""):
            out["paid_until"] = ends
        return out

    cur = db().transact_update(SUBSCRIPTIONS, sub["id"], paid) or sub
    if cur.get("status") != "active":  # cancelled between reading the subscription and applying the payment
        _refund_due(cur, p)
        return
    # Everything below is idempotent, so Dodo's retry finishes a webhook that failed part-way.
    _stop_replaced(cur)
    _sync_user(cur)
    _remember_customer(cur["uid"], p)
    _record_payment(p["payment_id"], _payment_doc(p, uid=cur["uid"], subscription_id=cur["id"], plan=cur["plan"],
                                                  period=cur["period"], mode=cur.get("mode"),
                                                  origin=p.get("charge_type")))
    audit(cur["uid"], "billing.payment", {"plan": cur["plan"], "transaction": p["payment_id"],
                                          "origin": p.get("charge_type")})
    if _cents(p.get("total_amount")) > 0:
        referrals.on_paid(cur["uid"], p["payment_id"], cur["id"], PROVIDER, cur["plan"])  # once per friend


def _subscription_event(d: dict, at: str) -> None:
    """subscription.active / renewed / updated / plan_changed / past_due / on_hold / paused / cancelled /
    failed / expired. Each carries the whole subscription, so we copy its current state."""
    md = d.get("metadata") or {}
    sub = _find_subscription(d.get("subscription_id"), md.get("sid"))
    if not sub:
        log.warning("dodo subscription %s isn't one of ours (metadata %s)", d.get("subscription_id"), md)
        return
    if (sub.get("dodo_event_at") or "") > at:
        return  # an older event arriving late
    _sync_subscription(sub, d, at)


def _sync_subscription(sub: dict, d: dict, at: str) -> dict:
    """Bring our copy in line with Dodo's subscription object (from a webhook or an API reply)."""
    status = d.get("status")
    key = _plan_key(d.get("product_id"))
    ends = _iso(d.get("next_billing_date"))
    cancel_scheduled = bool(d.get("cancel_at_next_billing_date"))

    def sync(s: dict | None) -> dict | None:
        if s is None or (s.get("dodo_event_at") or "") > at:
            return None
        out = {**s, "dodo_id": d.get("subscription_id") or s.get("dodo_id"), "dodo_status": status,
               "dodo_event_at": at}
        if key:
            out["plan"], out["period"] = key
        mine = s.get("status")
        if status == "active":
            if mine in ("pending", "past_due", "active"):
                out["status"] = "active"
                if ends and ends > (s.get("paid_until") or ""):
                    out["paid_until"] = ends  # active at Dodo means this period is paid
            if cancel_scheduled and out.get("status") == "active":  # cancelled in Dodo's portal or dashboard
                out.update(status="cancelled", cancelled_at=now_iso())
        elif status in ("past_due", "on_hold", "paused"):
            if mine in ("pending", "active"):
                out["status"] = "past_due"  # no extension: the plan runs out after the paid period and the grace
        elif status == "failed":
            if mine == "pending":
                out["status"] = "failed"  # the first payment never went through
        elif status in ("cancelled", "expired"):
            gone = _iso(d.get("cancelled_at")) or now_iso()
            if mine not in ("refunded", "failed", "pending"):
                out["status"] = "cancelled"
                out["cancelled_at"] = s.get("cancelled_at") or gone
            early = (status == "cancelled" and not cancel_scheduled and s.get("paid_until")
                     and datetime.fromisoformat(gone) < datetime.fromisoformat(s["paid_until"]) - timedelta(hours=12))
            if early:
                out["paid_until"] = gone  # cancelled straight away (from the dashboard), not at the period's end
                out["ended_early"] = True
        return out

    cur = db().transact_update(SUBSCRIPTIONS, sub["id"], sync) or db().get(SUBSCRIPTIONS, sub["id"]) or sub
    if cur.get("status") == "cancel_pending" and (status in ("cancelled", "expired") or cancel_scheduled):
        db().update(SUBSCRIPTIONS, sub["id"], {"status": "cancelled", "cancelled_at": now_iso()})
    if cur.get("paid_until"):
        _sync_user(cur)
    return cur


def _sync_user(sub: dict) -> None:
    """The user's plan follows the subscription that's paying for it."""
    if not sub.get("paid_until"):
        return
    until = sub["paid_until"] if sub.get("ended_early") else (
        datetime.fromisoformat(sub["paid_until"]) + GRACE).isoformat()
    u = db().get(USERS, sub["uid"])
    if not u:
        return
    owns = u.get("subscription_id") in (None, sub["id"], *(sub.get("replaces") or []))
    if not owns and (u.get("plan_until") or "") >= until:
        return  # another subscription (say Google Play) already covers longer
    if (u.get("plan"), u.get("plan_until"), u.get("subscription_id")) != (sub["plan"], until, sub["id"]):
        db().update(USERS, sub["uid"], {"plan": sub["plan"], "plan_until": until, "subscription_id": sub["id"]})


def _stop_replaced(sub: dict) -> None:
    for old_id in sub.get("replaces") or []:
        old = db().get(SUBSCRIPTIONS, old_id)
        if old and old.get("status") in LIVE_STATES and old["id"] != sub["id"]:
            stop_renewals(old)


def _refund_due(sub: dict, p: dict) -> None:
    """Charged after the customer cancelled (only possible if telling Dodo failed): refund it, add nothing."""
    pid, uid = p["payment_id"], sub["uid"]
    if not db().get(PAYMENTS, pid):
        try:
            dodo.refund(pid, "Charged after the customer cancelled")
            asked = True
        except dodo.DodoError:
            asked = False
        db().put(PAYMENTS, pid, _payment_doc(p, uid=uid, subscription_id=sub["id"], plan=sub["plan"],
                                             mode=sub.get("mode"), refund_due=True, refund_requested=asked))
        log.error("billing_charged_after_cancel subscription=%s uid=%s transaction=%s refund_requested=%s",
                  sub["id"], uid, pid, asked)
        audit(uid, "billing.charged_after_cancel", {"transaction": pid, "refund_requested": asked})
        u = db().get(USERS, uid) or {}
        admin_alert("A payment needs refunding",
                    [f"Dodo charged a renewal of {sub['plan']} after the customer cancelled.",
                     f"Customer: {u.get('email') or uid}", f"Dodo payment: {pid}",
                     f"Subscription: {sub['id']} (Dodo {sub.get('dodo_id')})",
                     "SEKT asked Dodo for a full refund. Check it went through in the Dodo dashboard."
                     if asked else "SEKT couldn't ask Dodo for the refund. Refund it in the Dodo dashboard.",
                     "Then mark it refunded on the SEKT admin page."])
    stop_renewals(sub)


def _dispute(kind: str, d: dict) -> None:
    """Chargebacks. Opening one alerts the admins; losing (or accepting) one takes back what the payment bought."""
    txn = d.get("payment_id", "")
    pay = db().get(PAYMENTS, txn) or {}
    if kind == "dispute.opened":
        u = db().get(USERS, pay.get("uid", "")) or {}
        admin_alert("A chargeback was opened", [f"Dodo payment: {txn}", f"Dispute: {d.get('dispute_id')}",
                                                f"Customer: {u.get('email') or pay.get('uid')}",
                                                "Send evidence in the Dodo dashboard within 10 days. If the "
                                                "dispute is lost SEKT takes back what it bought."])
    elif kind in ("dispute.lost", "dispute.accepted", "dispute.expired"):
        _refunded(txn, "chargeback", partial=False, ref=d.get("dispute_id"))


def _refunded(txn: str, action: str, partial: bool, ref: str | None) -> None:
    """A refund or lost chargeback. A full one takes back what the payment bought."""
    pay = db().get(PAYMENTS, txn)
    if not pay or pay.get("refunded"):
        return
    if partial:  # a partial refund keeps the purchase; just note it
        db().update(PAYMENTS, txn, {"partial_refund": True, "refund_ref": ref})
        return
    fields = {"refunded": True, "refund_due": False, "refunded_at": now_iso(), "refund_action": action,
              "refund_type": "full", "refund_ref": ref}
    was_owed = pay.get("refund_due")
    if pay.get("kind") == "topup":
        credits.add(pay["uid"], -int(pay.get("credits") or 0), "topup", "refund", once=f"dodo-refund:{txn}",
                    transaction=txn)
    elif pay.get("subscription_id") and not was_owed:  # refunding a paid period ends it
        sub = db().get(SUBSCRIPTIONS, pay["subscription_id"])
        if sub:
            if sub.get("status") in LIVE_STATES:
                stop_renewals(sub)
            db().update(SUBSCRIPTIONS, sub["id"], {"status": "refunded", "paid_until": now_iso(), "ended_early": True})
            u = db().get(USERS, sub["uid"])
            if u and u.get("subscription_id") == sub["id"]:
                db().update(USERS, sub["uid"], {"plan_until": now_iso()})
            referrals.void_for_subscription(sub["id"], "chargeback" if action == "chargeback" else "refunded")
    db().update(PAYMENTS, txn, fields)
    referrals.void_for_payment(txn, "chargeback" if action == "chargeback" else "refunded")
    audit(pay["uid"], "billing.refunded", {"transaction": txn, "action": action})


# ---------------------------------------------------------------- the customer's billing page

def subscription_out(s: dict) -> dict:
    out = {k: s.get(k) for k in ("id", "plan", "period", "amount", "currency", "status", "mode", "created_at",
                                 "last_payment_at", "paid_until", "cancelled_at", "provider")}
    if s.get("status") == "cancel_pending":  # for the customer it is cancelled; we're still telling Dodo
        out["status"], out["cancelled_at"] = "cancelled", s.get("cancel_requested_at")
    return out


@router.get("/billing")
def billing(u: dict = Depends(current_user)) -> dict:
    retry_pending_cancellations(u["id"])
    subs = [s for s in newest(db().query(SUBSCRIPTIONS, uid=u["id"])) if s.get("status") != "pending"]
    pays = [p for p in newest(db().query(PAYMENTS, uid=u["id"]), limit=50) if not p.get("refund_due") and not p.get("refunded")]
    return {"plan": plan_for(u).id, "plan_until": u.get("plan_until") if plan_for(u).id != "free" else None,
            "subscription": subscription_out(subs[0]) if subs else None,
            "payments": [{k: p.get(k) for k in ("id", "plan", "period", "amount_gross", "currency", "mode",
                                                 "item_name", "created_at")} for p in pays],
            "can_checkout": can_checkout(u), "mode": settings.pay_mode,
            "portal": bool(u.get(_customer_field()))}


@router.post("/billing/portal")
def portal(request: Request, u: dict = Depends(current_user)) -> dict:
    """A link to Dodo's customer portal: change card, download invoices."""
    cid = u.get(_customer_field())
    if not cid:
        raise HTTPException(404, "You haven't paid for anything yet.")
    limiter.hit(f"portal:{u['id']}", 20, 3600)
    try:
        return {"url": dodo.portal_url(cid, f"{_site(request)}/wallet")}
    except dodo.DodoError as e:
        raise _fail(e) from e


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
    """Cancelling always succeeds on our side, straight away. Dodo is told to stop renewing; if it can't be
    reached the cancellation is kept as pending, retried, and the owner is alerted. Never an error for the user."""
    active = [s for s in db().query(SUBSCRIPTIONS, uid=u["id"]) if s.get("status") in (*LIVE_STATES, "cancel_pending")]
    if not active:
        raise HTTPException(404, "You don't have an active subscription.")
    for s in active:
        stop_renewals(s)
        audit(u["id"], "billing.cancelled", {"plan": s["plan"], "by": "user"}, client_ip(request))
    out = billing(u)
    out["cancelled"] = True
    return out


def stop_renewals(s: dict) -> bool:
    """Stop future charges. The plan stays until the end of the period already paid for. Returns True once the
    provider has confirmed (or there was nothing to cancel there)."""
    if s.get("provider") == "play":  # bought in the Android app: Google stops the renewals
        from .play import cancel_subscription
        cancel_subscription(s)
        return True
    first = s.get("status") != "cancel_pending"
    fields: dict = {"cancel_requested_at": s.get("cancel_requested_at") or now_iso()}
    if s.get("provider") == PROVIDER and s.get("dodo_id"):
        try:
            dodo.cancel_subscription(s["dodo_id"])
        except dodo.DodoError:
            log.error("billing_cancel_failed subscription=%s uid=%s", s["id"], s.get("uid"))  # alerts the owner
            db().update(SUBSCRIPTIONS, s["id"], fields | {"status": "cancel_pending",
                                                          "cancel_attempts": s.get("cancel_attempts", 0) + 1})
            return False
    db().update(SUBSCRIPTIONS, s["id"], fields | {"status": "cancelled",
                                                  "cancelled_at": s.get("cancelled_at") or now_iso()})
    if not first:
        log.info("billing_cancel_retry_succeeded subscription=%s", s["id"])
    return True


def retry_pending_cancellations(uid: str | None = None) -> None:
    """Try Dodo again for cancellations it didn't confirm (called on billing visits, webhooks and admin views)."""
    pending = db().query(SUBSCRIPTIONS, status="cancel_pending")
    for s in pending if uid is None else [p for p in pending if p.get("uid") == uid]:
        stop_renewals(s)
