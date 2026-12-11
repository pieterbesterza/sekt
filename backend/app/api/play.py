"""Google Play Billing for the Android app: plans and credit packs bought in the app.

Flow: the app buys with Google Play (the product ids below, the purchase tied to an obfuscated account id we hand
out), then sends the purchase token here. We ask Google (Play Developer API) what that token really is, apply it
once (plan until the period's end, or a credit pack), and only then acknowledge it (subscriptions) or consume it
(packs, so they can be bought again). Google refunds anything left unacknowledged for 3 days, so a purchase we never
verified never costs anyone money.

Renewals, cancellations, lapses and refunds arrive as Real-Time Developer Notifications (Pub/Sub push to
/api/billing/play/rtdn?key=...): each one makes us ask Google again and re-apply. Accounts are shared with the
website, so a plan bought in the app shows there too (and the other way round).

Product ids (create exactly these in Play Console):
  subscriptions: "creator" and "pro", each with base plans "monthly" and "yearly"
  one-time products (consumable): "credits_s", "credits_m", "credits_l" (credits.PACKS)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import threading
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import credits
from ..config import settings
from ..plans import PLANS
from ..security import audit, current_user, limiter
from ..store import PAYMENTS, SUBSCRIPTIONS, USERS, db, now_iso

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["play"])

SUB_PRODUCTS = ("creator", "pro")
BASE_PLANS = {"monthly": "month", "yearly": "year"}
PACK_PREFIX = "credits_"
GRACE = timedelta(days=3)
API = "https://androidpublisher.googleapis.com/androidpublisher/v3/applications"
ACTIVE = {"SUBSCRIPTION_STATE_ACTIVE", "SUBSCRIPTION_STATE_IN_GRACE_PERIOD"}


def account_id(uid: str) -> str:
    """The obfuscated account id a purchase is tied to (Google forbids anything personal in it). Stable per user, not
    reversible without our secret; saved on the user so notifications can find them."""
    return hmac.new(settings.app_secret.encode(), f"play:{uid}".encode(), hashlib.sha256).hexdigest()[:64]


def _doc_id(token: str) -> str:
    return "play_" + hashlib.sha256(token.encode()).hexdigest()[:40]


# ---------------------------------------------------------------- the Play Developer API

_creds = None
_creds_lock = threading.Lock()


def _token() -> str:
    global _creds
    import google.auth
    from google.auth.transport.requests import Request as GRequest

    with _creds_lock:
        if _creds is None:
            _creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/androidpublisher"])
        if not _creds.valid:
            _creds.refresh(GRequest())
        return _creds.token


def _call(method: str, path: str) -> dict:
    import httpx

    r = httpx.request(method, f"{API}/{settings.play_package}/{path}", timeout=20,
                      headers={"Authorization": f"Bearer {_token()}"})
    if r.status_code == 404 or r.status_code == 410:
        raise HTTPException(400, "Google Play doesn't know that purchase.")
    if r.status_code >= 400:
        log.error("play api %s %s -> %s %s", method, path.split("/tokens/")[0], r.status_code, r.text[:300])
        raise HTTPException(502, "Couldn't check the purchase with Google Play. It wasn't charged twice; try "
                                 "again in a minute.")
    return r.json() if r.content else {}


def _when(ts: str | None) -> datetime | None:
    if not ts:
        return None
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


# ---------------------------------------------------------------- applying purchases

def apply_subscription(token: str, uid: str | None = None) -> dict:
    """Ask Google about a subscription token and bring the user's plan in line with it. Idempotent."""
    s = _call("GET", f"purchases/subscriptionsv2/tokens/{token}")
    owner_acct = (s.get("externalAccountIdentifiers") or {}).get("obfuscatedExternalAccountId", "")
    owner = _owner(owner_acct)
    if not owner or (uid and owner["id"] != uid):
        raise HTTPException(403, "That purchase belongs to a different SEKT account.")
    item = (s.get("lineItems") or [{}])[0]
    product = item.get("productId", "")
    period = BASE_PLANS.get(((item.get("offerDetails") or {}).get("basePlanId")) or "", "month")
    if product not in SUB_PRODUCTS or product not in PLANS:
        raise HTTPException(400, "Unknown subscription.")
    state = s.get("subscriptionState", "")
    expires = _when(item.get("expiryTime"))
    sid = _doc_id(token)
    status = ("active" if state in ACTIVE else "cancelled" if state == "SUBSCRIPTION_STATE_CANCELED"
              else "expired" if state in ("SUBSCRIPTION_STATE_EXPIRED", "SUBSCRIPTION_STATE_ON_HOLD",
                                          "SUBSCRIPTION_STATE_PAUSED") else "pending")
    prev = db().get(SUBSCRIPTIONS, sid)
    doc = {"uid": owner["id"], "provider": "play", "token": token, "plan": product, "period": period, "status": status,
           "currency": "", "amount": 0, "mode": "live", "product_id": product,
           "paid_until": expires.isoformat() if expires else None, "play_state": state, "updated_at": now_iso()}
    if prev:
        db().update(SUBSCRIPTIONS, sid, doc)
    else:
        db().put(SUBSCRIPTIONS, sid, {**doc, "created_at": now_iso()})
    if s.get("linkedPurchaseToken"):  # an upgrade or downgrade replaced an older subscription
        old = db().get(SUBSCRIPTIONS, _doc_id(s["linkedPurchaseToken"]))
        if old and old.get("status") == "active":
            db().update(SUBSCRIPTIONS, old["id"], {"status": "replaced"})
    # renewals: one payment record per period (keyed by the latest order)
    order = s.get("latestOrderId")
    if order and status == "active" and not db().get(PAYMENTS, f"play_{order}"):
        db().put(PAYMENTS, f"play_{order}", {"uid": owner["id"], "subscription_id": sid, "plan": product,
                                             "period": period, "provider": "play", "currency": "",
                                             "amount_gross": 0, "item_name": f"SEKT {PLANS[product].name} "
                                             f"({'yearly' if period == 'year' else 'monthly'}, Google Play)",
                                             "created_at": now_iso()})
        audit(owner["id"], "billing.play_payment", {"plan": product, "order": order})
        from .referrals import on_paid
        on_paid(owner["id"], f"play_{order}", sid, "play", product)
    if status == "active" and expires:
        db().update(USERS, owner["id"], {"plan": product, "plan_until": (expires + GRACE).isoformat(),
                                         "subscription_id": sid})
    elif status in ("cancelled",) and expires:  # cancelled: they keep it until the paid period ends
        db().update(USERS, owner["id"], {"plan_until": (expires + GRACE).isoformat()})
    elif status == "expired" and (owner.get("subscription_id") == sid):
        db().update(USERS, owner["id"], {"plan_until": now_iso()})
    if status == "active" and s.get("acknowledgementState") == "ACKNOWLEDGEMENT_STATE_PENDING":
        _call("POST", f"purchases/subscriptions/{product}/tokens/{token}:acknowledge")
    return {"plan": product, "status": status, "until": expires.isoformat() if expires else None}


def cancel_subscription(sub: dict) -> None:
    """Stop renewing a Play subscription (the website's Cancel button; in the app people can also use Play)."""
    _call("POST", f"purchases/subscriptions/{sub['product_id']}/tokens/{sub['token']}:cancel")
    db().update(SUBSCRIPTIONS, sub["id"], {"status": "cancelled", "cancelled_at": now_iso()})


def apply_pack(product: str, token: str, uid: str | None = None) -> dict:
    """Ask Google about a credit pack purchase, add the credits once, then consume it so it can be bought again."""
    pack = product[len(PACK_PREFIX):] if product.startswith(PACK_PREFIX) else ""
    if pack not in credits.PACKS:
        raise HTTPException(400, "Unknown credit pack.")
    p = _call("GET", f"purchases/products/{product}/tokens/{token}")
    owner = _owner(p.get("obfuscatedExternalAccountId", ""))
    if not owner or (uid and owner["id"] != uid):
        raise HTTPException(403, "That purchase belongs to a different SEKT account.")
    if p.get("purchaseState") != 0:  # 1 cancelled, 2 pending (e.g. cash at a shop): credited when it completes
        return {"status": "pending" if p.get("purchaseState") == 2 else "cancelled"}
    pid = _doc_id(token)
    n = credits.PACKS[pack]["credits"]
    if not db().get(PAYMENTS, pid):  # credit once, however often the app or Google tells us
        db().put(PAYMENTS, pid, {"uid": owner["id"], "kind": "topup", "provider": "play", "product_id": product,
                                 "order_id": p.get("orderId", ""), "credits": n, "currency": "", "amount_gross": 0,
                                 "item_name": f"{n} AI credits (Google Play)", "created_at": now_iso()})
        credits.add(owner["id"], n, "topup", "topup_purchase", play_order=p.get("orderId", ""))
        audit(owner["id"], "billing.play_topup", {"credits": n, "order": p.get("orderId", "")})
    if p.get("consumptionState") == 0:
        _call("POST", f"purchases/products/{product}/tokens/{token}:consume")
    return {"status": "credited", "credits": n}


def _owner(acct: str) -> dict | None:
    if not acct:
        return None
    found = db().query(USERS, play_account=acct)
    return found[0] if found else None


# ---------------------------------------------------------------- endpoints

@router.get("/billing/play")
def play_info(u: dict = Depends(current_user)) -> dict:
    """What the app needs to sell: whether it's switched on, the product ids, and the account id to tie purchases to."""
    acct = account_id(u["id"])
    if u.get("play_account") != acct:
        db().update(USERS, u["id"], {"play_account": acct})
    enabled = settings.play_billing or bool(u.get("is_admin")) or u.get("email", "").lower() in settings.billing_testers
    return {"enabled": enabled, "account_id": acct,
            "subscriptions": [{"product_id": p, "plans": list(BASE_PLANS)} for p in SUB_PRODUCTS],
            "packs": [{"product_id": PACK_PREFIX + k, "credits": v["credits"]} for k, v in credits.PACKS.items()]}


class VerifyIn(BaseModel):
    product_id: str = Field(min_length=2, max_length=60)
    purchase_token: str = Field(min_length=10, max_length=2000)


@router.post("/billing/play/verify")
def verify(body: VerifyIn, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"playverify:{u['id']}", 30, 3600)
    if u.get("play_account") != account_id(u["id"]):
        db().update(USERS, u["id"], {"play_account": account_id(u["id"])})
    if body.product_id in SUB_PRODUCTS:
        return apply_subscription(body.purchase_token, u["id"])
    return apply_pack(body.product_id, body.purchase_token, u["id"])


@router.post("/billing/play/rtdn", include_in_schema=False)
async def rtdn(request: Request, key: str = "") -> dict:
    """Pub/Sub push of Google Play's Real-Time Developer Notifications."""
    if not settings.play_rtdn_key or not hmac.compare_digest(key, settings.play_rtdn_key):
        raise HTTPException(403, "Forbidden")
    body = await request.json()
    try:
        note = json.loads(base64.b64decode((body.get("message") or {}).get("data", "")) or b"{}")
    except ValueError:
        return {"ok": True}  # not ours / malformed: acknowledge so Pub/Sub stops retrying
    if note.get("packageName") and note["packageName"] != settings.play_package:
        return {"ok": True}
    try:
        if sub := note.get("subscriptionNotification"):
            apply_subscription(sub["purchaseToken"])
        elif one := note.get("oneTimeProductNotification"):
            if one.get("notificationType") == 1:  # ONE_TIME_PRODUCT_PURCHASED (e.g. a pending payment completed)
                apply_pack(one["sku"], one["purchaseToken"])
        elif voided := note.get("voidedPurchaseNotification"):
            _voided(voided)
    except HTTPException as e:
        if e.status_code >= 500:
            raise  # Google is down: let Pub/Sub retry later
        log.warning("rtdn ignored: %s", e.detail)
    return {"ok": True}


def _voided(v: dict) -> None:
    """A refund or chargeback: take back what it bought."""
    pid = _doc_id(v.get("purchaseToken", ""))
    pay = db().get(PAYMENTS, pid)
    if pay and pay.get("kind") == "topup" and not pay.get("refunded"):
        credits.add(pay["uid"], -int(pay.get("credits") or 0), "topup", "refund", play_order=v.get("orderId", ""))
        db().update(PAYMENTS, pid, {"refunded": True, "refunded_at": now_iso()})
        audit(pay["uid"], "billing.play_refund", {"credits": pay.get("credits")})
    sub = db().get(SUBSCRIPTIONS, pid)
    if sub and sub.get("status") != "refunded":
        db().update(SUBSCRIPTIONS, pid, {"status": "refunded"})
        u = db().get(USERS, sub["uid"])
        if u and u.get("subscription_id") == pid:
            db().update(USERS, sub["uid"], {"plan_until": now_iso()})
        audit(sub["uid"], "billing.play_refund", {"plan": sub.get("plan")})
        from .referrals import void_for_subscription
        void_for_subscription(pid)

