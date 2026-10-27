"""PayFast subscriptions: signed checkout, payment notifications (ITN), renewals, cancellation."""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app import payfast
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import PAYMENTS, SUBSCRIPTIONS, USERS, SqliteStore, db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(payfast, "source_ok", lambda ip: True)
    monkeypatch.setattr(payfast, "server_confirms", lambda pairs: True)
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def user(c: TestClient, uid: str, email: str | None = None) -> dict:
    h = {"Authorization": f"Bearer test:{uid}:{email or uid + '@example.com'}"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    return h


def admin(c: TestClient) -> dict:
    return user(c, "boss", settings.admin_emails[0])


def itn(c: TestClient, sub_id: str, amount: str, status: str = "COMPLETE", pf_id: str = "1089250",
        passphrase: str | None = None, **extra) -> int:
    """Post a notification shaped like PayFast's, signed the way PayFast signs it."""
    pairs = [("m_payment_id", sub_id), ("pf_payment_id", pf_id), ("payment_status", status),
             ("item_name", "SEKT Creator (monthly)"), ("item_description", ""), ("amount_gross", amount),
             ("amount_fee", "-9.50"), ("amount_net", str(round(float(amount) - 9.5, 2))),
             ("custom_str1", "boss"), ("name_first", "Pieter"), ("email_address", settings.admin_emails[0]),
             ("merchant_id", extra.get("merchant_id", settings.payfast_merchant_id)),
             ("token", "dc0521d3-55fe-269b-fa00-b647310d760f"), ("billing_date", "2026-10-27")]
    s = "&".join(f"{k}={payfast.enc(v)}" for k, v in pairs)
    pp = settings.payfast_passphrase if passphrase is None else passphrase
    sig = hashlib.md5((s + "&passphrase=" + payfast.enc(pp)).encode()).hexdigest()
    body = urlencode(pairs + [("signature", sig)])
    return c.post("/api/billing/payfast/itn", content=body,
                  headers={"Content-Type": "application/x-www-form-urlencoded"}).status_code


def test_php_style_urlencoding():
    assert payfast.enc("a b&c=d~é/") == "a+b%26c%3Dd%7E%C3%A9%2F"


def test_only_admins_can_check_out_before_launch(client):
    assert client.post("/api/billing/checkout", headers=user(client, "amy"), json={"plan": "creator"}).status_code == 503
    r = client.post("/api/billing/checkout", headers=admin(client), json={"plan": "creator", "period": "month"})
    assert r.status_code == 200
    f = r.json()["fields"]
    assert r.json()["url"] == "https://sandbox.payfast.co.za/eng/process"
    assert f["amount"] == f["recurring_amount"] == "279.00" and f["frequency"] == "3" and f["cycles"] == "0"
    assert f["subscription_type"] == "1" and f["notify_url"].endswith("/api/billing/payfast/itn")
    unsigned = {k: v for k, v in f.items() if k != "signature"}
    assert list(unsigned) == [k for k in payfast.CHECKOUT_FIELDS if k in unsigned]  # PayFast's field order
    assert f["signature"] == payfast.checkout_signature(unsigned, settings.payfast_passphrase)
    yearly = client.post("/api/billing/checkout", headers=admin(client), json={"plan": "pro", "period": "year"})
    assert yearly.json()["fields"]["amount"] == "5269.00" and yearly.json()["fields"]["frequency"] == "6"


def test_payment_notification_activates_and_renews_the_plan(client):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    assert client.get("/api/me", headers=h).json()["user"]["plan"] == "free"
    assert itn(client, sid, "279.00") == 200
    me = client.get("/api/me", headers=h).json()["user"]
    assert me["plan"] == "creator"
    until1 = db().get(USERS, "boss")["plan_until"]
    assert until1 > datetime.now(timezone.utc).isoformat()
    assert itn(client, sid, "279.00") == 200  # PayFast retry: applied once
    assert len(db().query(PAYMENTS, uid="boss")) == 1
    assert itn(client, sid, "279.00", pf_id="1089999") == 200  # next month's renewal extends the plan
    assert db().get(USERS, "boss")["plan_until"] > until1
    b = client.get("/api/billing", headers=h).json()
    assert b["subscription"]["status"] == "active" and len(b["payments"]) == 2
    # a second subscription isn't allowed while one is active
    assert client.post("/api/billing/checkout", headers=h, json={"plan": "pro"}).status_code == 409


def test_forged_or_wrong_notifications_are_rejected(client, monkeypatch):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    assert itn(client, sid, "279.00", passphrase="wrong") == 400
    assert itn(client, sid, "1.00") == 400  # amount doesn't match
    assert itn(client, sid, "279.00", merchant_id="999") == 400
    assert itn(client, "nope", "279.00") == 400
    monkeypatch.setattr(payfast, "source_ok", lambda ip: False)
    assert itn(client, sid, "279.00") == 400
    monkeypatch.setattr(payfast, "source_ok", lambda ip: True)
    monkeypatch.setattr(payfast, "server_confirms", lambda pairs: False)
    assert itn(client, sid, "279.00") == 400
    assert client.get("/api/me", headers=h).json()["user"]["plan"] == "free"


def test_cancel_stops_billing_but_keeps_the_paid_period(client, monkeypatch):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "pro"}).json()["fields"]["m_payment_id"]
    itn(client, sid, "549.00")
    calls = []
    monkeypatch.setattr(payfast, "cancel_subscription", lambda token: calls.append(token) or {})
    r = client.post("/api/billing/cancel", headers=h)
    assert r.status_code == 200 and r.json()["subscription"]["status"] == "cancelled"
    assert calls == ["dc0521d3-55fe-269b-fa00-b647310d760f"]
    assert client.get("/api/me", headers=h).json()["user"]["plan"] == "pro"  # paid until the period ends
    db().update(USERS, "boss", {"plan_until": "2020-01-01T00:00:00+00:00"})
    assert client.get("/api/me", headers=h).json()["user"]["plan"] == "free"


def test_account_deletion_cancels_the_subscription(client, monkeypatch):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    itn(client, sid, "279.00")
    calls = []
    monkeypatch.setattr(payfast, "cancel_subscription", lambda token: calls.append(token) or {})
    assert client.post("/api/account/delete", headers=h, json={"confirm": "DELETE"}).status_code == 200
    assert calls and db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled"
    assert db().query(PAYMENTS, uid="boss")  # payment records are kept (tax law)


def test_billing_testers_can_check_out_before_launch(client):
    h = user(client, "piet", settings.billing_testers[0])
    assert client.get("/api/me", headers=h).json()["user"]["can_checkout"] is True
    assert client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).status_code == 200
    other = user(client, "olga")
    assert client.get("/api/me", headers=other).json()["user"]["can_checkout"] is False
