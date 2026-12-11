"""Dodo Payments billing: hosted checkouts, signed webhooks, renewals, plan switches, cancellation, refunds."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import dodo
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import ORDERS, PAYMENTS, SUBSCRIPTIONS, USERS, SqliteStore, db
from tests.conftest import PRICES, WEBHOOK_SECRET, FakeDodo, pid, zulu


@pytest.fixture
def client(tmp_path, fake):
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


def _z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


days = zulu
_msg = iter(range(1, 10**6))


def hook(c: TestClient, kind: str, data: dict, at: str | None = None, headers: dict | None = None) -> int:
    """Post a webhook shaped like Dodo's, signed the way Dodo signs it (Standard Webhooks)."""
    raw = json.dumps({"business_id": "bus_1", "type": kind, "timestamp": at or days(0), "data": data}).encode()
    h = dodo.sign(raw, msg_id=f"msg_{next(_msg)}") if headers is None else headers
    return c.post("/api/billing/dodo/webhook", content=raw,
                  headers={"Content-Type": "application/json", **h}).status_code


def payment(pay_id: str, metadata: dict, key: str, sub: str | None = None, charge_type: str = "new",
            ends: str | None = None, checkout: str | None = None) -> dict:
    cents = PRICES[key]
    p = {"payment_id": pay_id, "status": "succeeded", "metadata": metadata, "business_id": "bus_1",
         "customer": {"customer_id": "cus_boss", "email": "boss@example.com", "name": "Boss"},
         "total_amount": cents, "tax": 0, "currency": "USD", "settlement_amount": cents - cents // 10,
         "settlement_tax": 0, "settlement_currency": "USD", "charge_type": charge_type,
         "is_update_payment_method": False, "subscription_id": sub, "checkout_session_id": checkout,
         "product_cart": None if sub else [{"product_id": pid(key), "quantity": 1}]}
    if sub:
        p["service_periods"] = [{"subscription_id": sub, "starts_at": days(0), "ends_at": ends or days(30)}]
    return p


def dodo_sub(sub_id: str, status: str, key: str, ends: str | None = None, metadata: dict | None = None,
             **extra) -> dict:
    return {"subscription_id": sub_id, "status": status, "product_id": pid(key), "metadata": metadata or {},
            "next_billing_date": ends or days(30), "previous_billing_date": days(0),
            "cancel_at_next_billing_date": False, "cancelled_at": None,
            "customer": {"customer_id": "cus_boss", "email": "boss@example.com"}, **extra}


def buy(c: TestClient, h: dict, fake: FakeDodo, plan: str = "creator", period: str = "month",
        sub: str = "sub_1", ends: str | None = None) -> tuple[str, dict]:
    """Check out and have Dodo report the first payment. Returns (SEKT subscription id, the payment)."""
    r = c.post("/api/billing/checkout", headers=h, json={"plan": plan, "period": period})
    assert r.status_code == 200, r.text
    co = fake.checkouts[-1]
    fake.subs[sub] = dodo_sub(sub, "active", f"{plan}:{period}", ends=ends, metadata=co["metadata"])
    paid = payment(f"pay_{len(fake.checkouts)}", co["metadata"], f"{plan}:{period}", sub=sub, ends=ends,
                   checkout=co["session_id"])
    assert hook(c, "payment.succeeded", paid) == 200
    return co["metadata"]["sid"], paid


def renewal(fake: FakeDodo, pay_id: str, first: dict, ends: str | None = None, key: str = "creator:month") -> dict:
    return payment(pay_id, first["metadata"], key, sub=first["subscription_id"], charge_type="renewal",
                   ends=ends or days(60))


def plan(c: TestClient, h: dict) -> str:
    return c.get("/api/me", headers=h).json()["user"]["plan"]


# ---------------------------------------------------------------- checkout

def test_only_admins_can_check_out_before_launch(client, fake):
    assert client.post("/api/billing/checkout", headers=user(client, "amy"), json={"plan": "creator"}).status_code == 503
    r = client.post("/api/billing/checkout", headers=admin(client), json={"plan": "creator", "period": "month"})
    assert r.status_code == 200
    assert r.json() == {"checkout_url": "https://test.checkout.dodopayments.com/session/cks_1", "mode": "sandbox"}
    co = fake.checkouts[0]
    assert co["product_id"] == "pdt_creator_month" and co["customer"]["email"] == settings.admin_emails[0]
    assert co["metadata"]["kind"] == "subscription" and co["metadata"]["uid"] == "boss"
    assert co["return_url"].endswith("/wallet?billing=done")
    sub = db().get(SUBSCRIPTIONS, co["metadata"]["sid"])
    assert sub["status"] == "pending" and sub["checkout_id"] == "cks_1" and sub["amount"] == 15
    client.post("/api/billing/checkout", headers=admin(client), json={"plan": "pro", "period": "year"})
    assert fake.checkouts[1]["product_id"] == "pdt_pro_year"


def test_the_dodo_customer_is_kept_after_the_first_payment(client, fake):
    h = admin(client)
    buy(client, h, fake)
    assert db().get(USERS, "boss")["dodo_customer_sandbox"] == "cus_boss"
    client.post("/api/billing/topup", headers=h, json={"pack": "s"})
    assert fake.checkouts[-1]["customer"] == {"customer_id": "cus_boss"}


def test_checkout_goes_back_to_the_site_it_came_from(client, fake):
    origin = settings.public_origins[-1]
    client.post("/api/billing/topup", headers={**admin(client), "Origin": origin}, json={"pack": "s"})
    assert fake.checkouts[0]["return_url"] == f"{origin}/wallet?billing=topup"
    client.post("/api/billing/topup", headers={**admin(client), "Origin": "https://evil.example"}, json={"pack": "s"})
    assert fake.checkouts[1]["return_url"].startswith(settings.public_origins[0])


def test_checkout_without_dodo_keys_says_so(client, monkeypatch):
    monkeypatch.setattr(settings, "dodo_api_key", "")
    assert client.post("/api/billing/checkout", headers=admin(client), json={"plan": "creator"}).status_code == 503


def test_billing_testers_can_check_out_before_launch(client):
    h = user(client, "piet", settings.billing_testers[0])
    assert client.get("/api/me", headers=h).json()["user"]["can_checkout"] is True
    assert client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).status_code == 200
    other = user(client, "olga")
    assert client.get("/api/me", headers=other).json()["user"]["can_checkout"] is False


# ---------------------------------------------------------------- payments and renewals

def test_payment_activates_and_renews_the_plan(client, fake):
    h = admin(client)
    client.post("/api/billing/checkout", headers=h, json={"plan": "creator"})
    assert plan(client, h) == "free"
    co = fake.checkouts[0]
    fake.subs["sub_1"] = dodo_sub("sub_1", "active", "creator:month", metadata=co["metadata"])
    first = payment("pay_1", co["metadata"], "creator:month", sub="sub_1", ends=days(30))
    assert hook(client, "payment.succeeded", first) == 200
    assert plan(client, h) == "creator"
    sid = co["metadata"]["sid"]
    assert db().get(SUBSCRIPTIONS, sid)["dodo_id"] == "sub_1"
    until1 = db().get(USERS, "boss")["plan_until"]
    assert hook(client, "payment.succeeded", first) == 200  # Dodo retry: applied once
    assert len(db().query(PAYMENTS, uid="boss")) == 1
    assert hook(client, "payment.succeeded", renewal(fake, "pay_r1", first, ends=days(60))) == 200
    assert db().get(USERS, "boss")["plan_until"] > until1
    b = client.get("/api/billing", headers=h).json()
    assert b["subscription"]["status"] == "active" and len(b["payments"]) == 2 and b["portal"] is True
    p = db().get(PAYMENTS, "pay_1")
    assert p["amount_gross"] == 15.0 and p["amount_fee"] == 1.5 and p["amount_net"] == 13.5 and p["currency"] == "USD"
    assert p["item_name"] == "SEKT Creator (monthly)" and p["provider"] == "dodo"
    # buying the same plan twice isn't allowed
    assert client.post("/api/billing/checkout", headers=h, json={"plan": "creator"}).status_code == 409


def test_the_first_payment_is_found_by_metadata_or_checkout_session(client, fake):
    h = admin(client)
    client.post("/api/billing/checkout", headers=h, json={"plan": "creator"})
    co = fake.checkouts[0]
    fake.subs["sub_1"] = dodo_sub("sub_1", "active", "creator:month")
    paid = payment("pay_1", {}, "creator:month", sub="sub_1", checkout="cks_1")  # metadata lost: session still matches
    assert hook(client, "payment.succeeded", paid) == 200
    assert plan(client, h) == "creator" and db().get(SUBSCRIPTIONS, co["metadata"]["sid"])["dodo_id"] == "sub_1"


def test_a_card_update_is_not_a_purchase(client, fake):
    h = admin(client)
    _, first = buy(client, h, fake)
    check = {**renewal(fake, "pay_card", first), "is_update_payment_method": True}
    assert hook(client, "payment.succeeded", check) == 200
    assert not db().get(PAYMENTS, "pay_card")


def test_the_plan_runs_to_the_paid_period_plus_grace(client, fake):
    h = admin(client)
    ends = datetime.now(timezone.utc) + timedelta(days=30)
    sid, _ = buy(client, h, fake, ends=_z(ends))
    paid_until = datetime.fromisoformat(db().get(SUBSCRIPTIONS, sid)["paid_until"])
    assert abs((paid_until - ends).total_seconds()) < 1
    plan_until = datetime.fromisoformat(db().get(USERS, "boss")["plan_until"])
    assert (plan_until - paid_until).days == 3  # grace only on top of the paid period


def test_forged_or_stale_webhooks_are_rejected(client, fake):
    h = admin(client)
    client.post("/api/billing/checkout", headers=h, json={"plan": "creator"})
    co = fake.checkouts[0]
    fake.subs["sub_1"] = dodo_sub("sub_1", "active", "creator:month")
    body = payment("pay_1", co["metadata"], "creator:month", sub="sub_1")
    raw = json.dumps({"type": "payment.succeeded", "data": body}).encode()
    assert hook(client, "payment.succeeded", body, headers={}) == 401
    wrong = "whsec_" + "d3Jvbmctc2VjcmV0LXdyb25nLXNlY3JldC13cm9uZw=="
    assert hook(client, "payment.succeeded", body, headers=dodo.sign(raw, secret=wrong)) == 401
    assert hook(client, "payment.succeeded", body, headers=dodo.sign(raw)) == 401  # signed for another body
    old = int(datetime.now(timezone.utc).timestamp()) - 3600
    stale = json.dumps({"business_id": "bus_1", "type": "payment.succeeded", "timestamp": days(0), "data": body})
    r = client.post("/api/billing/dodo/webhook", content=stale.encode(),
                    headers={"Content-Type": "application/json", **dodo.sign(stale.encode(), ts=old)})
    assert r.status_code == 401  # replayed an hour later
    assert plan(client, h) == "free"


def test_signature_check_accepts_rotated_secrets(monkeypatch):
    monkeypatch.setattr(settings, "dodo_webhook_secret", WEBHOOK_SECRET)
    raw = b'{"a":1}'
    good = dodo.sign(raw)
    other = dodo.sign(raw, secret="whsec_" + "b2xkLXNlY3JldC1vbGQtc2VjcmV0LW9sZC1zZWNyZXQ=")
    both = {**good, "webhook-signature": other["webhook-signature"] + " " + good["webhook-signature"]}
    assert dodo.signature_ok(good, raw) and dodo.signature_ok(both, raw)
    assert not dodo.signature_ok(good, raw + b" ")
    assert not dodo.signature_ok(other, raw)
    monkeypatch.setattr(settings, "dodo_webhook_secret", "")
    assert not dodo.signature_ok(good, raw)  # no secret configured: nothing is trusted


def test_a_payment_for_an_unknown_subscription_is_retried(client, fake):
    admin(client)
    assert hook(client, "payment.succeeded", payment("pay_x", {}, "creator:month", sub="sub_nobody")) == 409
    assert hook(client, "payment.succeeded", payment("pay_y", {}, "pack:s")) == 200  # not ours: ignored
    assert hook(client, "payment.succeeded", payment("pay_z", {"kind": "topup", "oid": "nope"}, "pack:s")) == 200


def test_unknown_event_types_are_accepted(client, fake):
    assert hook(client, "license_key.created", {"id": "lic_1"}) == 200


def test_subscription_events_keep_the_plan_in_step(client, fake):
    h = admin(client)
    sid, first = buy(client, h, fake)
    md = first["metadata"]
    until = db().get(USERS, "boss")["plan_until"]
    assert hook(client, "subscription.on_hold", dodo_sub("sub_1", "on_hold", "creator:month", metadata=md),
                at=days(0.01)) == 200
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "past_due"
    assert db().get(USERS, "boss")["plan_until"] == until  # no extension while unpaid
    assert hook(client, "subscription.renewed", dodo_sub("sub_1", "active", "creator:month", ends=days(60),
                                                         metadata=md), at=days(0.02)) == 200
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "active" and db().get(USERS, "boss")["plan_until"] > until
    # an older event arriving late changes nothing
    assert hook(client, "subscription.past_due", dodo_sub("sub_1", "past_due", "creator:month", metadata=md),
                at=days(0.005)) == 200
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "active"
    # a plan changed in Dodo's dashboard follows through
    assert hook(client, "subscription.plan_changed", dodo_sub("sub_1", "active", "pro:month", ends=days(60),
                                                              metadata=md), at=days(0.03)) == 200
    assert db().get(SUBSCRIPTIONS, sid)["plan"] == "pro" and plan(client, h) == "pro"


def test_a_first_payment_that_fails_marks_the_subscription_failed(client, fake):
    h = admin(client)
    client.post("/api/billing/checkout", headers=h, json={"plan": "creator"})
    md = fake.checkouts[0]["metadata"]
    assert hook(client, "subscription.failed", dodo_sub("sub_1", "failed", "creator:month", metadata=md)) == 200
    assert db().get(SUBSCRIPTIONS, md["sid"])["status"] == "failed" and plan(client, h) == "free"


def test_cancelled_in_dodo_ends_at_the_period_or_straight_away(client, fake):
    h = admin(client)
    sid, _ = buy(client, h, fake)
    sched = dodo_sub("sub_1", "active", "creator:month", cancel_at_next_billing_date=True)
    assert hook(client, "subscription.updated", sched, at=days(0.01)) == 200
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled" and plan(client, h) == "creator"
    assert not db().get(SUBSCRIPTIONS, sid).get("ended_early")
    now = days(0.02)
    gone = dodo_sub("sub_1", "cancelled", "creator:month", cancelled_at=now)
    assert hook(client, "subscription.cancelled", gone, at=now) == 200  # cancelled now from the dashboard
    s = db().get(SUBSCRIPTIONS, sid)
    assert s["ended_early"] is True
    assert db().get(USERS, "boss")["plan_until"] == s["paid_until"]  # no grace after an immediate cancel


def test_a_scheduled_cancel_running_out_keeps_the_paid_period(client, fake):
    h = admin(client)
    sid, _ = buy(client, h, fake)
    paid_until = db().get(SUBSCRIPTIONS, sid)["paid_until"]
    client.post("/api/billing/cancel", headers=h)
    gone = dodo_sub("sub_1", "cancelled", "creator:month", cancelled_at=days(0.01), cancel_at_next_billing_date=True)
    assert hook(client, "subscription.cancelled", gone, at=days(0.01)) == 200
    s = db().get(SUBSCRIPTIONS, sid)
    assert s["paid_until"] == paid_until and not s.get("ended_early") and plan(client, h) == "creator"


# ---------------------------------------------------------------- switching plans

def test_switching_plans_changes_the_dodo_subscription(client, fake):
    h = admin(client)
    sid, _ = buy(client, h, fake)
    r = client.post("/api/billing/checkout", headers=h, json={"plan": "pro", "period": "month"})
    assert r.status_code == 200 and r.json()["changed"] is True and r.json()["plan"] == "pro"
    assert fake.changed == [("sub_1", "pdt_pro_month")] and len(fake.checkouts) == 1  # no new checkout
    assert db().get(SUBSCRIPTIONS, sid)["plan"] == "pro" and plan(client, h) == "pro"
    fake.card_declined = True
    r = client.post("/api/billing/checkout", headers=h, json={"plan": "pro", "period": "year"})
    assert r.status_code == 402 and db().get(SUBSCRIPTIONS, sid)["period"] == "month"


def test_the_plan_change_payment_is_recorded(client, fake):
    h = admin(client)
    sid, first = buy(client, h, fake)
    client.post("/api/billing/checkout", headers=h, json={"plan": "pro", "period": "month"})
    change = payment("pay_chg", first["metadata"], "pro:month", sub="sub_1", charge_type="plan_change")
    assert hook(client, "payment.succeeded", change) == 200
    p = db().get(PAYMENTS, "pay_chg")
    assert p["plan"] == "pro" and p["origin"] == "plan_change" and plan(client, h) == "pro"


def test_buying_on_the_website_stops_a_google_play_subscription(client, fake, monkeypatch):
    from app.api import play
    stopped = []
    monkeypatch.setattr(play, "cancel_subscription", lambda s: stopped.append(s["id"]))
    h = admin(client)
    db().put(SUBSCRIPTIONS, "gp1", {"uid": "boss", "plan": "creator", "period": "month", "provider": "play",
                                    "status": "active", "product_id": "creator", "token": "t"})
    buy(client, h, fake, plan="pro")
    assert stopped == ["gp1"] and plan(client, h) == "pro"


# ---------------------------------------------------------------- cancelling

def test_cancel_stops_billing_but_keeps_the_paid_period(client, fake):
    h = admin(client)
    buy(client, h, fake, plan="pro")
    r = client.post("/api/billing/cancel", headers=h)
    assert r.status_code == 200 and r.json()["subscription"]["status"] == "cancelled"
    assert fake.cancelled == ["sub_1"]
    assert plan(client, h) == "pro"  # paid until the period ends
    db().update(USERS, "boss", {"plan_until": "2020-01-01T00:00:00+00:00"})
    assert plan(client, h) == "free"


def test_account_deletion_cancels_the_subscription(client, fake):
    h = admin(client)
    sid, _ = buy(client, h, fake)
    assert client.post("/api/account/delete", headers=h, json={"confirm": "DELETE"}).status_code == 200
    assert fake.cancelled == ["sub_1"] and db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled"
    assert db().query(PAYMENTS, uid="boss")  # payment records are kept (tax law)


def test_cancelling_always_works_even_if_dodo_is_down(client, fake):
    h = admin(client)
    sid, first = buy(client, h, fake)
    fake.down = True
    r = client.post("/api/billing/cancel", headers=h)
    assert r.status_code == 200 and r.json()["subscription"]["status"] == "cancelled"  # the customer sees it done
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "cancel_pending"
    pending = client.get("/api/admin/overview", headers=h).json()["billing_attention"]["cancel_pending"]
    assert [p["id"] for p in pending] == [sid]
    # Dodo renews anyway before we get through: refunded, no extra time, cancelled again
    until = db().get(USERS, "boss")["plan_until"]
    fake.down = False
    assert hook(client, "payment.succeeded", renewal(fake, "pay_r1", first)) == 200
    assert db().get(USERS, "boss")["plan_until"] == until
    p = db().get(PAYMENTS, "pay_r1")
    assert p["refund_due"] is True and p["refund_requested"] is True and fake.refunds == ["pay_r1"]
    assert "sub_1" in fake.cancelled and db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled"
    refunds = client.get("/api/admin/overview", headers=h).json()["billing_attention"]["refunds_due"]
    assert [x["id"] for x in refunds] == ["pay_r1"]


def test_pending_cancellations_are_retried_on_the_next_visit(client, fake):
    h = admin(client)
    sid, _ = buy(client, h, fake)
    fake.down = True
    client.post("/api/billing/cancel", headers=h)
    fake.down = False
    client.get("/api/billing", headers=h)
    assert db().get(SUBSCRIPTIONS, sid)["status"] == "cancelled" and fake.cancelled == ["sub_1"]


def test_a_charge_after_cancelling_emails_the_admins(client, fake, monkeypatch):
    from app import mailer
    monkeypatch.setattr(settings, "mail", "log")
    h = admin(client)
    sid, first = buy(client, h, fake)
    db().update(SUBSCRIPTIONS, sid, {"status": "cancelled"})
    mailer.OUTBOX.clear()
    assert hook(client, "payment.succeeded", renewal(fake, "pay_r2", first)) == 200
    assert any("refund" in m["Subject"].lower() for m in mailer.OUTBOX)
    assert db().get(PAYMENTS, "pay_r2")["refund_due"] is True


# ---------------------------------------------------------------- refunds and chargebacks

def test_a_refunded_payment_ends_the_plan(client, fake):
    h = admin(client)
    sid, first = buy(client, h, fake)
    ref = {"refund_id": "ref_9", "payment_id": first["payment_id"], "is_partial": False, "amount": 1500,
           "status": "failed"}
    assert hook(client, "refund.failed", ref) == 200
    assert plan(client, h) == "creator"  # nothing changes unless the refund goes through
    assert hook(client, "refund.succeeded", {**ref, "status": "succeeded"}) == 200
    assert plan(client, h) == "free" and db().get(SUBSCRIPTIONS, sid)["status"] == "refunded"
    assert db().get(PAYMENTS, first["payment_id"])["refunded"] is True
    assert client.get("/api/billing", headers=h).json()["payments"] == []


def test_a_lost_chargeback_on_a_credit_pack_takes_the_credits_back_once(client, fake, monkeypatch):
    from app import mailer
    monkeypatch.setattr(settings, "mail", "log")
    h = admin(client)
    client.post("/api/billing/topup", headers=h, json={"pack": "m"})
    co = fake.checkouts[0]
    assert co["metadata"]["kind"] == "topup" and co["product_id"] == "pdt_pack_m"
    assert hook(client, "payment.succeeded", payment("pay_1", co["metadata"], "pack:m")) == 200
    assert db().get(USERS, "boss")["credits"]["topup"] == 150
    mailer.OUTBOX.clear()
    dispute = {"dispute_id": "dsp_1", "payment_id": "pay_1", "amount": "1200", "currency": "USD",
               "dispute_status": "dispute_opened"}
    assert hook(client, "dispute.opened", dispute) == 200
    assert any("chargeback" in m["Subject"].lower() for m in mailer.OUTBOX)
    assert db().get(USERS, "boss")["credits"]["topup"] == 150  # nothing taken until it's lost
    assert hook(client, "dispute.lost", {**dispute, "dispute_status": "dispute_lost"}) == 200
    assert hook(client, "dispute.lost", {**dispute, "dispute_status": "dispute_lost"}) == 200
    assert db().get(USERS, "boss")["credits"]["topup"] == 0
    assert db().get(PAYMENTS, "pay_1")["refund_action"] == "chargeback"


def test_a_won_chargeback_changes_nothing(client, fake):
    h = admin(client)
    _, first = buy(client, h, fake)
    assert hook(client, "dispute.won", {"dispute_id": "dsp_2", "payment_id": first["payment_id"]}) == 200
    assert plan(client, h) == "creator"


def test_a_partial_refund_keeps_the_purchase(client, fake):
    h = admin(client)
    _, first = buy(client, h, fake)
    ref = {"refund_id": "ref_p", "payment_id": first["payment_id"], "is_partial": True, "amount": 500,
           "status": "succeeded"}
    assert hook(client, "refund.succeeded", ref) == 200
    assert plan(client, h) == "creator" and db().get(PAYMENTS, first["payment_id"])["partial_refund"] is True


# ---------------------------------------------------------------- credit packs

def test_topup_purchase_adds_credits_once(client, fake):
    h = admin(client)
    assert client.post("/api/billing/topup", headers=user(client, "cal"), json={"pack": "s"}).status_code == 503
    assert client.post("/api/billing/topup", headers=h, json={"pack": "s"}).status_code == 200
    co = fake.checkouts[0]
    paid = payment("pay_1", co["metadata"], "pack:s")
    assert hook(client, "payment.succeeded", paid) == 200
    assert hook(client, "payment.succeeded", paid) == 200  # retry
    assert db().get(USERS, "boss")["credits"]["topup"] == 50
    assert db().get(PAYMENTS, "pay_1")["item_name"] == "SEKT 50 AI credits"
    wrong = payment("pay_w", co["metadata"], "pack:l")  # a different pack than the order: ignored
    assert hook(client, "payment.succeeded", wrong) == 200
    assert db().get(USERS, "boss")["credits"]["topup"] == 50
    other = payment("pay_o", {**co["metadata"], "uid": "cal"}, "pack:s")  # someone else's order: ignored
    assert hook(client, "payment.succeeded", other) == 200
    assert not db().get(PAYMENTS, "pay_o")


# ---------------------------------------------------------------- failures half-way

def _fail_once(monkeypatch, coll: str):
    """Make the next write to `coll` fail, like a Cloud Run instance dying half-way through a webhook."""
    store, real = db(), db().update
    state = {"armed": True}

    def update(c, doc_id, data):
        if c == coll and state["armed"]:
            state["armed"] = False
            raise RuntimeError("instance died")
        return real(c, doc_id, data)
    monkeypatch.setattr(store, "update", update)


def test_a_webhook_that_fails_half_way_is_finished_by_the_retry(client, fake, monkeypatch):
    h = admin(client)
    client.post("/api/billing/checkout", headers=h, json={"plan": "creator"})
    co = fake.checkouts[0]
    sid = co["metadata"]["sid"]
    fake.subs["sub_1"] = dodo_sub("sub_1", "active", "creator:month")
    paid = payment("pay_1", co["metadata"], "creator:month", sub="sub_1")
    db().update(SUBSCRIPTIONS, sid, {"dodo_id": "sub_1"})
    _fail_once(monkeypatch, USERS)  # the period is recorded on the subscription, then the user update fails
    with pytest.raises(RuntimeError):
        hook(client, "payment.succeeded", paid)
    assert plan(client, h) == "free"
    assert not db().query(PAYMENTS, uid="boss")  # no receipt yet, so Dodo's retry isn't ignored
    assert hook(client, "payment.succeeded", paid) == 200  # Dodo retries
    assert plan(client, h) == "creator"
    paid_until = db().get(SUBSCRIPTIONS, sid)["paid_until"]
    assert hook(client, "payment.succeeded", paid) == 200
    assert db().get(SUBSCRIPTIONS, sid)["paid_until"] == paid_until
    assert len(db().query(PAYMENTS, uid="boss")) == 1


def test_a_topup_that_fails_half_way_still_adds_the_credits_once(client, fake, monkeypatch):
    from app.api import billing
    h = admin(client)
    client.post("/api/billing/topup", headers=h, json={"pack": "s"})
    co = fake.checkouts[0]
    oid = co["metadata"]["oid"]
    paid = payment("pay_1", co["metadata"], "pack:s")
    _fail_once(monkeypatch, ORDERS)  # credits added, then marking the order paid fails
    with pytest.raises(RuntimeError):
        billing._apply_order(db().get(ORDERS, oid), paid)
    assert not db().query(PAYMENTS, uid="boss")
    billing._apply_order(db().get(ORDERS, oid), paid)  # the retry
    billing._apply_order(db().get(ORDERS, oid), paid)
    assert db().get(USERS, "boss")["credits"]["topup"] == 50
    assert db().get(ORDERS, oid)["status"] == "paid" and len(db().query(PAYMENTS, uid="boss")) == 1


def test_duplicate_webhooks_at_the_same_moment_apply_once(client, fake):
    from concurrent.futures import ThreadPoolExecutor

    from app.api import billing
    h = admin(client)
    client.post("/api/billing/topup", headers=h, json={"pack": "m"})
    client.post("/api/billing/checkout", headers=h, json={"plan": "pro"})
    top, sub = fake.checkouts
    fake.subs["sub_1"] = dodo_sub("sub_1", "active", "pro:month")
    order = db().get(ORDERS, top["metadata"]["oid"])
    topup = payment("pay_t", top["metadata"], "pack:m")
    pay = payment("pay_s", sub["metadata"], "pro:month", sub="sub_1")
    with ThreadPoolExecutor(8) as pool:
        list(pool.map(lambda i: billing._apply_order(dict(order), topup) if i % 2
                      else billing._subscription_paid(pay, "sub_1"), range(16)))
    assert db().get(USERS, "boss")["credits"]["topup"] == 150
    assert len(db().query(PAYMENTS, uid="boss")) == 2


# ---------------------------------------------------------------- the customer's page and the admin's

def test_portal_link_only_after_paying(client, fake):
    h = admin(client)
    assert client.post("/api/billing/portal", headers=h, json={}).status_code == 404
    buy(client, h, fake)
    url = client.post("/api/billing/portal", headers=h, json={}).json()["url"]
    assert url == "https://test.customer.dodopayments.com/session/cus_boss"


def test_admin_metrics_and_marking_a_refund_done(client, fake, monkeypatch):
    h = admin(client)
    user(client, "amy")
    sid, first = buy(client, h, fake)
    fake.down = True  # Dodo can't be asked for the refund: the admin does it by hand
    db().update(SUBSCRIPTIONS, sid, {"status": "cancelled"})
    assert hook(client, "payment.succeeded", renewal(fake, "pay_r3", first)) == 200  # charged after cancelling
    fake.down = False
    assert db().get(PAYMENTS, "pay_r3")["refund_requested"] is False
    assert client.get("/api/admin/metrics", headers=user(client, "amy")).status_code == 404
    m = client.get("/api/admin/metrics", headers=h).json()
    assert m["signups"]["total"] == 2 and m["signups"]["by_day"][-1]["n"] == 2
    assert m["conversion"]["paying_now"] == 1 and m["conversion"]["rate_all"] == 0.5
    assert m["money"]["revenue_usd"] == 13.5 and m["money"]["card_payments"] == 1  # after Dodo's cut, refund left out
    assert m["refunds_owed"] == {"count": 1, "total_usd": 15.0}
    assert client.post("/api/admin/payments/pay_r3/refunded", headers=h, json={"note": "done"}).status_code == 200
    assert client.get("/api/admin/metrics", headers=h).json()["refunds_owed"]["count"] == 0
    assert client.post("/api/admin/payments/pay_r3/refunded", headers=h, json={}).status_code == 404
    assert len(client.get("/api/billing", headers=h).json()["payments"]) == 1


def test_paid_plans_keep_originals_longer_and_count_them_in_storage():
    from app.storage import original_key
    assert original_key("u", "a", ".mp4", 7).startswith("originals/u/")
    assert original_key("u", "a", ".mp4", 30).startswith("originals-30d/u/")
