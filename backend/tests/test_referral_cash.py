"""Cash referrals: $5 when a referred friend first pays for a plan, held 30 days, voided by refunds, capped, paid out
by hand from $20."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import mailer
from app.api import referrals
from app.store import PAYMENTS, REFERRAL_EARNINGS, USERS, db, now_iso
from tests.test_billing import admin, buy, hook, payment, renewal, user
from tests.test_credits import client  # noqa: F401 - shared fixtures (lifts the per-IP sign-up limit)


def invite(c, inviter: str, friend_h: dict) -> None:
    h = user(c, inviter)
    k = c.get("/api/referrals", headers=h).json()["code"]
    assert c.post("/api/referrals/claim", headers=friend_h, json={"code": k}).status_code == 200


def pay(uid: str, n: int = 1, sub: str = "sub") -> None:
    """Record a subscription payment the way billing does, then tell referrals about it."""
    pid = f"pay-{uid}-{n}"
    db().put(PAYMENTS, pid, {"uid": uid, "subscription_id": f"{sub}-{uid}", "plan": "creator", "created_at": now_iso()})
    referrals.on_paid(uid, pid, f"{sub}-{uid}", "dodo", "creator")


def age(friend: str, days: int = referrals.HOLD_DAYS + 1) -> None:
    then = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    db().update(REFERRAL_EARNINGS, friend, {"available_at": then})


def stats(c, uid: str) -> dict:
    return c.get("/api/referrals", headers=user(c, uid)).json()


def test_card_payment_earns_the_inviter_once(client, fake):
    boss = admin(client)  # only admins can check out before launch, so the admin is the friend here
    invite(client, "ann", boss)
    _, first = buy(client, boss, fake)
    assert hook(client, "payment.succeeded", renewal(fake, "pay_r1", first)) == 200  # the renewal doesn't earn again
    e = db().get(REFERRAL_EARNINGS, "boss")
    assert e["inviter"] == "ann" and e["status"] == "pending" and e["amount_usd"] == 5.0 and e["provider"] == "dodo"
    s = stats(client, "ann")
    assert s["paying"] == 1 and s["pending_usd"] == 5.0 and s["available_usd"] == 0 and not s["can_request"]
    assert s["friends"][0]["status"] == "pending"


def test_credit_packs_dont_earn(client, fake):
    boss = admin(client)
    invite(client, "ann", boss)
    client.post("/api/billing/topup", headers=boss, json={"pack": "s"})
    co = fake.checkouts[0]
    assert hook(client, "payment.succeeded", payment("pay_1", co["metadata"], "pack:s")) == 200
    assert db().get(REFERRAL_EARNINGS, "boss") is None


def test_hold_then_available(client):
    invite(client, "ann", user(client, "bob"))
    pay("bob")
    age("bob")
    s = stats(client, "ann")
    assert s["pending_usd"] == 0 and s["available_usd"] == 5.0 and s["friends"][0]["status"] == "available"


def test_refund_in_the_hold_voids_it(client):
    invite(client, "ann", user(client, "bob"))
    pay("bob")
    referrals.void_for_payment("pay-bob-1")
    assert db().get(REFERRAL_EARNINGS, "bob")["status"] == "void"
    pay("bob", 2)  # paying again later doesn't bring it back
    s = stats(client, "ann")
    assert s["paying"] == 0 and s["friends"][0]["status"] == "cancelled"


def test_no_earning_without_an_invite_or_for_a_customer_who_paid_first(client):
    user(client, "solo")
    pay("solo")
    assert db().get(REFERRAL_EARNINGS, "solo") is None
    h = user(client, "early")
    db().put(PAYMENTS, "old", {"uid": "early", "subscription_id": "s0", "created_at": "2020-01-01T00:00:00+00:00"})
    invite(client, "ann", h)
    pay("early")
    assert db().get(REFERRAL_EARNINGS, "early")["void_reason"] == "paid_before_invite"


def test_monthly_cap_and_suspended_inviters(client, monkeypatch):
    monkeypatch.setattr(referrals, "REFERRER_MONTHLY_CAP", 1)
    for f in ("hal", "ivy"):
        invite(client, "gus", user(client, f))
        pay(f)
    assert db().get(REFERRAL_EARNINGS, "hal")["status"] == "pending"
    assert db().get(REFERRAL_EARNINGS, "ivy")["void_reason"] == "monthly_cap"
    invite(client, "sus", user(client, "jon"))
    db().update(USERS, "sus", {"suspended": True})
    pay("jon")
    assert db().get(REFERRAL_EARNINGS, "jon")["void_reason"] == "inviter_suspended"


def payout_body(**kw) -> dict:
    return {"method": "paypal", "destination": "ann@example.com", "legal_name": "Ann Smith", "country": "Canada",
            "accept_terms": True, **kw}


def four_available(c, inviter: str = "ann") -> dict:
    h = user(c, inviter)
    for f in ("f1", "f2", "f3", "f4"):
        invite(c, inviter, user(c, f))
        pay(f)
        age(f)
    return h


def test_payout_needs_the_minimum(client):
    h = user(client, "ann")
    invite(client, "ann", user(client, "f1"))
    pay("f1")
    age("f1")
    r = client.post("/api/referrals/payouts", headers=h, json=payout_body())
    assert r.status_code == 409


def test_payout_request_paid_by_admin(client):
    h = four_available(client)
    assert stats(client, "ann")["can_request"]
    assert client.post("/api/referrals/payouts", headers=h, json=payout_body(destination="nope")).status_code == 400
    assert client.post("/api/referrals/payouts", headers=h, json=payout_body(accept_terms=False)).status_code == 400
    r = client.post("/api/referrals/payouts", headers=h, json=payout_body())
    assert r.status_code == 200, r.text
    assert r.json()["payout"]["amount_usd"] == 20.0
    assert client.post("/api/referrals/payouts", headers=h, json=payout_body()).status_code == 409  # one at a time
    s = stats(client, "ann")
    assert s["available_usd"] == 0 and s["requested_usd"] == 20.0 and s["open_payout"] and not s["can_request"]

    boss = admin(client)
    q = client.get("/api/admin/payouts", headers=boss).json()
    assert q["open"] == 1 and len(q["payouts"][0]["earnings"]) == 4
    pid = q["payouts"][0]["id"]
    assert client.get("/api/admin/payouts", headers=h).status_code == 404  # admins only
    mailer.OUTBOX.clear()
    r = client.post(f"/api/admin/payouts/{pid}/paid", headers=boss, json={"reference": "PP-123"})
    assert r.status_code == 200 and r.json()["amount_usd"] == 20.0
    assert any(m["To"] == "ann@example.com" and "$20.00" in m["Subject"] for m in mailer.OUTBOX)
    s = stats(client, "ann")
    assert s["paid_usd"] == 20.0 and s["open_payout"] is None and s["payouts"][0]["status"] == "paid"
    referrals.void_for_payment("pay-f1-1")  # a refund after payout can't take back what was paid
    assert db().get(REFERRAL_EARNINGS, "f1")["status"] == "paid"


def test_rejected_payout_returns_or_cancels_the_earnings(client):
    h = four_available(client)
    boss = admin(client)
    client.post("/api/referrals/payouts", headers=h, json=payout_body())
    pid = client.get("/api/admin/payouts", headers=boss).json()["payouts"][0]["id"]
    assert client.post(f"/api/admin/payouts/{pid}/rejected", headers=boss, json={"note": "wrong email"}).status_code == 200
    s = stats(client, "ann")
    assert s["available_usd"] == 20.0 and s["can_request"]  # back to the balance
    client.post("/api/referrals/payouts", headers=h, json=payout_body())
    pid = [p for p in client.get("/api/admin/payouts", headers=boss).json()["payouts"] if p["status"] == "requested"][0]["id"]
    client.post(f"/api/admin/payouts/{pid}/rejected", headers=boss, json={"note": "self-referrals", "fraud": True})
    s = stats(client, "ann")
    assert s["available_usd"] == 0 and s["paying"] == 0


def test_admin_can_void_an_earning_after_a_manual_refund(client):
    invite(client, "ann", user(client, "bob"))
    pay("bob")
    boss = admin(client)
    assert client.post("/api/admin/referral-earnings/bob/void", headers=boss, json={"note": "7-day refund"}).status_code == 200
    assert db().get(REFERRAL_EARNINGS, "bob")["status"] == "void"
    assert client.post("/api/admin/referral-earnings/bob/void", headers=boss, json={}).status_code == 409
