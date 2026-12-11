"""Dodo Payments: SEKT's merchant of record (it sells to the customer and handles sales tax and VAT everywhere).

The catalog lives in Dodo. Each SEKT product carries metadata {"sekt": "<key>"} ("creator:month", "pro:year",
"pack:m", ...), so the code never hard-codes Dodo ids and test mode and live mode work the same way.
Checkout: the server creates a checkout session (product and who it's for decided here, never by the browser) and
the browser goes to Dodo's hosted checkout. Webhooks (Standard Webhooks, signed with the endpoint's secret) tell us
what was paid.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone

import httpx
from standardwebhooks.webhooks import Webhook, WebhookVerificationError

from .config import settings

log = logging.getLogger(__name__)


class DodoError(Exception):
    pass


def api_base() -> str:
    return "https://live.dodopayments.com" if settings.pay_mode == "live" else "https://test.dodopayments.com"


def configured() -> bool:
    return bool(settings.dodo_api_key)


def api(method: str, path: str, body: dict | None = None, params: dict | None = None) -> dict:
    if not configured():
        raise DodoError("Payments aren't configured yet.")
    try:
        r = httpx.request(method, api_base() + path, json=body, params=params, timeout=30,
                          headers={"Authorization": f"Bearer {settings.dodo_api_key}"})
    except httpx.HTTPError as e:
        raise DodoError("Couldn't reach the payment provider. Try again in a minute.") from e
    if r.status_code >= 400:
        err = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        err = err if isinstance(err, dict) else {}
        # expected refusals (card declined, already cancelled) are warnings; broken keys and outages are errors
        bad = r.status_code >= 500 or r.status_code in (401, 403)
        (log.error if bad else log.warning)("dodo api %s %s -> %s %s %s", method, path, r.status_code,
                                            err.get("code"), err.get("message", r.text[:300]))
        e = DodoError("The payment provider didn't accept that request.")
        e.code, e.detail, e.status = err.get("code", ""), err.get("message", ""), r.status_code  # type: ignore[attr-defined]
        raise e
    return r.json() if r.content else {}


# ---- webhooks (Standard Webhooks: webhook-id, webhook-timestamp, webhook-signature; 5 minutes' tolerance)

def signature_ok(headers: dict[str, str], raw: bytes) -> bool:
    secret = settings.dodo_webhook_secret
    if not secret:
        return False
    try:
        Webhook(secret).verify(raw, {k: headers.get(k, "") for k in
                                     ("webhook-id", "webhook-timestamp", "webhook-signature")})
        return True
    except (WebhookVerificationError, ValueError):
        return False


def sign(raw: bytes, msg_id: str = "msg_1", ts: int | None = None, secret: str | None = None) -> dict[str, str]:
    """The headers Dodo would send with a body (tests and local replays)."""
    ts = int(time.time()) if ts is None else ts
    sig = Webhook(secret or settings.dodo_webhook_secret).sign(msg_id, datetime.fromtimestamp(ts, tz=timezone.utc), raw)
    return {"webhook-id": msg_id, "webhook-timestamp": str(ts), "webhook-signature": sig}


# ---- catalog

_products: dict = {"at": 0.0, "by_key": {}, "by_id": {}}
_products_lock = threading.Lock()


def list_products() -> list[dict]:
    out, page = [], 0
    while True:
        r = api("GET", "/products", params={"page_size": 100, "page_number": page, "archived": "false"})
        items = r.get("items") or []
        out += items
        if len(items) < 100:
            return out
        page += 1


def products(refresh: bool = False) -> dict[str, dict]:
    """SEKT key -> Dodo product, for every active product tagged with metadata.sekt (cached for 10 minutes)."""
    with _products_lock:
        if refresh or time.time() - _products["at"] > 600 or not _products["by_key"]:
            by_key = {p["metadata"]["sekt"]: p for p in list_products() if (p.get("metadata") or {}).get("sekt")}
            _products.update(at=time.time(), by_key=by_key, by_id={p["product_id"]: k for k, p in by_key.items()})
        return dict(_products["by_key"])


def product_id(key: str) -> str:
    p = products().get(key)
    if not p:
        raise DodoError(f"No Dodo product is set up for {key}.")
    return p["product_id"]


def key_for(pid: str | None) -> str:
    """The SEKT key of a Dodo product id ("" if it isn't one of ours)."""
    if not pid:
        return ""
    products()
    if pid not in _products["by_id"]:
        products(refresh=True)  # made since the cache was filled
    return _products["by_id"].get(pid, "")


# ---- checkout, subscriptions, customers, refunds

def create_checkout(pid: str, customer: dict, metadata: dict, return_url: str) -> dict:
    """A hosted checkout for one product. customer is {"customer_id": ...} or {"email": ..., "name": ...}.
    Returns {"session_id", "checkout_url"}. The amount comes from the product in Dodo."""
    return api("POST", "/checkouts", {"product_cart": [{"product_id": pid, "quantity": 1}], "customer": customer,
                                      "metadata": {k: str(v) for k, v in metadata.items()},
                                      "return_url": return_url, "customization": {"theme": "dark"},
                                      "feature_flags": {"allow_discount_code": False}})


def subscription(sub_id: str) -> dict:
    return api("GET", f"/subscriptions/{sub_id}")


def cancel_subscription(sub_id: str) -> dict:
    """Stop renewals. The customer keeps what they've paid for until the end of the current period."""
    try:
        return api("PATCH", f"/subscriptions/{sub_id}", {"cancel_at_next_billing_date": True})
    except DodoError as e:
        if getattr(e, "status", 0) in (400, 409, 422):
            try:
                if subscription(sub_id).get("status") in ("cancelled", "expired", "failed"):
                    return {}  # already over at Dodo
            except DodoError:
                pass
        raise


def change_subscription(sub_id: str, pid: str) -> dict:
    """Switch plan or period on the existing subscription straight away: the unused time on the old plan is
    credited and the new plan charged on the saved card. Nothing changes if the charge fails. Returns the
    subscription as it is afterwards."""
    api("POST", f"/subscriptions/{sub_id}/change-plan", {"product_id": pid, "quantity": 1,
                                                         "proration_billing_mode": "prorated_immediately",
                                                         "on_payment_failure": "prevent_change"})
    return subscription(sub_id)


def portal_url(customer_id: str, return_url: str = "") -> str:
    """Dodo's customer portal: card details, invoices, receipts."""
    r = api("POST", f"/customers/{customer_id}/customer-portal/session", params={"return_url": return_url} if return_url else None)
    return r["link"]


def refund(payment_id: str, reason: str) -> dict:
    """A full refund of a payment (refund.succeeded reports back)."""
    return api("POST", "/refunds", {"payment_id": payment_id, "reason": reason})
