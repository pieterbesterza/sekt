"""PayFast: subscription checkout fields, payment notification (ITN) checks and the subscriptions API.

Follows PayFast's own SDK (github.com/PayFast/payfast-php-sdk): MD5 signatures over PHP-style urlencoded fields in
their documented order, plus the passphrase; ITNs are trusted only if the signature, source address and amount match
and PayFast's server confirms them.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import socket
from datetime import datetime, timezone
from urllib.parse import quote_plus

import httpx

from .config import settings

log = logging.getLogger(__name__)

# Field order PayFast signs checkout forms in (Auth::generateSignature)
CHECKOUT_FIELDS = [
    "merchant_id", "merchant_key", "return_url", "cancel_url", "notify_url", "notify_method", "name_first",
    "name_last", "email_address", "cell_number", "m_payment_id", "amount", "item_name", "item_description",
    "custom_int1", "custom_int2", "custom_int3", "custom_int4", "custom_int5", "custom_str1", "custom_str2",
    "custom_str3", "custom_str4", "custom_str5", "email_confirmation", "confirmation_address", "currency",
    "payment_method", "subscription_type", "passphrase", "billing_date", "recurring_amount", "frequency", "cycles",
    "subscription_notify_email", "subscription_notify_webhook", "subscription_notify_buyer",
]
MONTHLY, ANNUAL = 3, 6  # PayFast frequency codes
VALID_HOSTS = ["www.payfast.co.za", "sandbox.payfast.co.za", "w1w.payfast.co.za", "w2w.payfast.co.za"]
VALID_RANGES = [ipaddress.ip_network(n) for n in (
    "197.97.145.144/28", "41.74.179.192/27", "102.216.36.0/28", "102.216.36.128/28", "144.126.193.139/32")]


class PayFastError(Exception):
    pass


def base_url() -> str:
    return "https://sandbox.payfast.co.za" if settings.payfast_mode == "sandbox" else "https://www.payfast.co.za"


def process_url() -> str:
    return base_url() + "/eng/process"


def enc(value: str) -> str:
    """PHP urlencode(): spaces as '+', everything but [A-Za-z0-9_.-] percent-encoded with uppercase hex."""
    return quote_plus(str(value), safe="").replace("~", "%7E")


def checkout_signature(data: dict[str, str], passphrase: str) -> str:
    parts = [f"{k}={enc(str(data[k]).strip())}" for k in data if k in CHECKOUT_FIELDS and str(data[k]).strip()]
    if passphrase:
        parts.append(f"passphrase={enc(passphrase.strip())}")
    return hashlib.md5("&".join(parts).encode()).hexdigest()


def checkout_fields(*, m_payment_id: str, amount: float, item_name: str, email: str, name: str, return_url: str,
                    cancel_url: str, notify_url: str, custom: dict[str, str], frequency: int | None) -> dict[str, str]:
    """Hidden form fields for a checkout: a subscription (first payment today, then every month or year) or, with
    frequency=None, a one-off payment."""
    amt = f"{amount:.2f}"
    data: dict[str, str] = {
        "merchant_id": settings.payfast_merchant_id, "merchant_key": settings.payfast_merchant_key,
        "return_url": return_url, "cancel_url": cancel_url, "notify_url": notify_url,
        "name_first": (name or "").strip()[:100], "email_address": email, "m_payment_id": m_payment_id,
        "amount": amt, "item_name": item_name[:100],
    }
    data.update({k: v for k, v in custom.items() if k.startswith("custom_str")})
    if frequency is not None:
        data.update({"subscription_type": "1", "billing_date": datetime.now(timezone.utc).date().isoformat(),
                     "recurring_amount": amt, "frequency": str(frequency), "cycles": "0"})
    data = {k: data[k] for k in CHECKOUT_FIELDS if data.get(k)}  # documented order, no empty fields
    data["signature"] = checkout_signature(data, settings.payfast_passphrase)
    return data


def itn_param_string(pairs: list[tuple[str, str]]) -> str:
    """The posted fields, in the order received, up to the signature (Notification::dataToString)."""
    out = []
    for k, v in pairs:
        if k == "signature":
            break
        out.append(f"{k}={enc(v)}")
    return "&".join(out)


def itn_signature_ok(pairs: list[tuple[str, str]]) -> bool:
    got = dict(pairs).get("signature", "")
    s = itn_param_string(pairs)
    if settings.payfast_passphrase:
        s += "&passphrase=" + enc(settings.payfast_passphrase)
    return bool(got) and hmac.compare_digest(hashlib.md5(s.encode()).hexdigest().encode(), got.encode("utf-8", "replace"))


def source_ok(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if any(addr in net for net in VALID_RANGES):
        return True
    for host in VALID_HOSTS:
        try:
            if ip in socket.gethostbyname_ex(host)[2]:
                return True
        except OSError:
            continue
    return False


def server_confirms(pairs: list[tuple[str, str]]) -> bool:
    try:
        r = httpx.post(base_url() + "/eng/query/validate", content=itn_param_string(pairs),
                       headers={"Content-Type": "application/x-www-form-urlencoded"}, timeout=20)
    except httpx.HTTPError:
        log.exception("payfast validate failed")
        return False
    return r.text.strip() == "VALID"


def api_signature(fields: dict[str, str]) -> str:
    """Subscriptions API: every header and body field plus the passphrase, sorted by name (Auth::generateApiSignature)."""
    data = dict(fields)
    if settings.payfast_passphrase:
        data["passphrase"] = settings.payfast_passphrase
    return hashlib.md5("&".join(f"{k}={enc(data[k])}" for k in sorted(data) if k != "signature").encode()).hexdigest()


def api(method: str, path: str) -> dict:
    headers = {"merchant-id": settings.payfast_merchant_id, "version": "v1",
               "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S+0000")}
    headers["signature"] = api_signature(headers)
    params = {"testing": "true"} if settings.payfast_mode == "sandbox" else {}
    try:
        r = httpx.request(method, f"https://api.payfast.co.za/{path}", headers=headers, params=params, timeout=30)
    except httpx.HTTPError as e:
        raise PayFastError("Couldn't reach PayFast. Try again in a minute.") from e
    if r.status_code >= 400:
        log.error("payfast api %s %s -> %s %s", method, path, r.status_code, r.text[:300])
        raise PayFastError("PayFast didn't accept that request.")
    return r.json() if r.content else {}


def cancel_subscription(token: str) -> dict:
    return api("PUT", f"subscriptions/{token}/cancel")
