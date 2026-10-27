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
        passphrase: str | None = None, token: str = "dc0521d3-55fe-269b-fa00-b647310d760f", **extra) -> int:
    """Post a notification shaped like PayFast's, signed the way PayFast signs it."""
    pairs = [("m_payment_id", sub_id), ("pf_payment_id", pf_id), ("payment_status", status),
             ("item_name", "SEKT Creator (monthly)"), ("item_description", ""), ("amount_gross", amount),
             ("amount_fee", "-9.50"), ("amount_net", str(round(float(amount) - 9.5, 2))),
             ("custom_str1", "boss"), ("name_first", "Pieter"), ("email_address", settings.admin_emails[0]),
             ("merchant_id", extra.get("merchant_id", settings.payfast_merchant_id)),
             ("token", token), ("billing_date", "2026-10-27")]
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
    # buying the same plan twice isn't allowed
    assert client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).status_code == 409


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


def test_renewals_add_exactly_one_period_each(client):
    from app.api.billing import add_period
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    itn(client, sid, "279.00", pf_id="p1")
    first = datetime.fromisoformat(db().get(SUBSCRIPTIONS, sid)["paid_until"])
    itn(client, sid, "279.00", pf_id="p2")  # renewal arrives early
    itn(client, sid, "279.00", pf_id="p3")
    third = datetime.fromisoformat(db().get(SUBSCRIPTIONS, sid)["paid_until"])
    assert third == add_period(add_period(first, "month"), "month")  # no grace days creeping in
    plan_until = datetime.fromisoformat(db().get(USERS, "boss")["plan_until"])
    assert (plan_until - third).days == 3  # grace only on top of the paid period
    assert add_period(datetime(2026, 1, 31, tzinfo=timezone.utc), "month").day == 28
    assert add_period(datetime(2028, 2, 29, tzinfo=timezone.utc), "year").day == 28


def test_renewal_found_by_token_when_payment_id_missing(client):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    itn(client, sid, "279.00", pf_id="p1", token="tok-1")
    assert itn(client, "", "279.00", pf_id="p2", token="tok-1") == 200
    assert len(db().query(PAYMENTS, uid="boss")) == 2


def test_switching_plans_cancels_the_old_subscription_once_paid(client, monkeypatch):
    calls = []
    monkeypatch.setattr(payfast, "cancel_subscription", lambda token: calls.append(token) or {})
    h = admin(client)
    old = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    itn(client, old, "279.00", pf_id="p1", token="tok-old")
    new = client.post("/api/billing/checkout", headers=h, json={"plan": "pro"}).json()["fields"]["m_payment_id"]
    assert db().get(SUBSCRIPTIONS, old)["status"] == "active" and not calls  # nothing changes until paid
    itn(client, new, "549.00", pf_id="p2", token="tok-new")
    assert calls == ["tok-old"] and db().get(SUBSCRIPTIONS, old)["status"] == "cancelled"
    assert client.get("/api/me", headers=h).json()["user"]["plan"] == "pro"


def test_paid_plans_keep_originals_longer_and_count_them_in_storage():
    from app.storage import original_key
    assert original_key("u", "a", ".mp4", 7).startswith("originals/u/")
    assert original_key("u", "a", ".mp4", 30).startswith("originals-30d/u/")


def test_cancelling_always_works_even_if_payfast_is_down(client, monkeypatch):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    itn(client, sid, "279.00", pf_id="p1")

    def down(token):
        raise payfast.PayFastError("PayFast didn't accept that request.")
    monkeypatch.setattr(payfast, "cancel_subscription", down)
    r = client.post("/api/billing/cancel", headers=h)
    assert r.status_code == 200 and r.json()["subscription"]["status"] == "cancelled"  # the customer sees it done
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "cancel_pending"
    pending = client.get("/api/admin/overview", headers=h).json()["billing_attention"]["cancel_pending"]
    assert [p["id"] for p in pending] == [sid]
    # PayFast charges anyway before we get through: flagged for a refund, no extra time, cancelled again
    until = db().get(USERS, "boss")["plan_until"]
    calls = []
    monkeypatch.setattr(payfast, "cancel_subscription", lambda token: calls.append(token) or {})
    assert itn(client, sid, "279.00", pf_id="p2") == 200
    assert db().get(USERS, "boss")["plan_until"] == until
    assert db().get(PAYMENTS, "p2")["refund_due"] is True
    assert calls and db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled"
    refunds = client.get("/api/admin/overview", headers=h).json()["billing_attention"]["refunds_due"]
    assert [p["id"] for p in refunds] == ["p2"]


def test_pending_cancellations_are_retried_on_the_next_visit(client, monkeypatch):
    h = admin(client)
    sid = client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).json()["fields"]["m_payment_id"]
    itn(client, sid, "279.00", pf_id="p1")
    monkeypatch.setattr(payfast, "cancel_subscription", lambda t: (_ for _ in ()).throw(payfast.PayFastError("x")))
    client.post("/api/billing/cancel", headers=h)
    monkeypatch.setattr(payfast, "cancel_subscription", lambda t: {})
    client.get("/api/billing", headers=h)
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled"
