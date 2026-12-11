"""Admin money metrics: monthly value per paying user, cash in, and what's left out (sandbox, Google Play)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.config import settings
from app.store import PAYMENTS, SUBSCRIPTIONS, USAGE, USERS, db, now_iso
from tests.test_billing import admin, client, user  # noqa: F401  (client is a fixture)


def test_per_paying_user_is_monthly_and_true(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(settings, "pay_mode", "live")
    h = admin(client)
    for uid in ("monthly", "yearly", "play", "freeai", "freeidle", "tester"):
        user(client, uid)
    until = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
    rate = settings.zar_per_usd
    db().put(SUBSCRIPTIONS, "s1", {"uid": "monthly", "plan": "creator", "period": "month", "amount": 15, "currency": "USD",
                                   "provider": "dodo", "status": "active"})
    db().put(SUBSCRIPTIONS, "s2", {"uid": "yearly", "plan": "creator", "period": "year", "amount": 2679, "status": "active"})  # an old rand one
    db().put(SUBSCRIPTIONS, "s3", {"uid": "play", "plan": "pro", "period": "month", "provider": "play", "amount": 0,
                                   "status": "active"})
    db().put(SUBSCRIPTIONS, "s4", {"uid": "tester", "plan": "creator", "period": "year", "amount": 2679,
                                   "status": "cancelled", "mode": "sandbox"})  # pre-launch test checkout
    for uid, sid, plan in (("tester", "s4", "creator"), ("monthly", "s1", "creator"), ("yearly", "s2", "creator"), ("play", "s3", "pro")):
        db().update(USERS, uid, {"plan": plan, "plan_until": until, "subscription_id": sid})
    db().put(PAYMENTS, "p1", {"uid": "monthly", "subscription_id": "s1", "amount_gross": 15, "amount_net": 13.5,
                              "currency": "USD", "provider": "dodo", "mode": "live", "created_at": now_iso()})
    db().put(PAYMENTS, "p2", {"uid": "freeai", "kind": "topup", "amount_gross": 5, "amount_net": 4.5,
                              "currency": "USD", "provider": "dodo", "mode": "live", "created_at": now_iso()})
    db().put(PAYMENTS, "p3", {"uid": "freeai", "subscription_id": "x", "amount_gross": 279, "amount_net": 270,
                              "mode": "sandbox", "created_at": now_iso()})  # a test payment: not revenue on live
    db().put(PAYMENTS, "p4", {"uid": "play", "subscription_id": "s3", "provider": "play", "amount_gross": 0,
                              "created_at": now_iso()})
    day = now_iso()[:10]
    db().put(USAGE, "u1", {"uid": "monthly", "day": day, "cost_usd": 3.0})
    db().put(USAGE, "u2", {"uid": "freeai", "day": day, "cost_usd": 0.5})

    m = client.get("/api/admin/metrics?days=30", headers=h).json()
    r, money = m["recurring"], m["money"]
    assert r["paying_now"] == 3 and r["test_plans"] == 1 and r["monthly"] == 2 and r["yearly"] == 1 and r["list_priced"] == 1
    mrr = 15 + 2679 / 12 / rate + 29
    assert abs(r["mrr_usd"] - mrr) < 0.01
    assert abs(r["per_user_in_usd"] - mrr / 3) < 0.01
    assert abs(r["per_user_ai_usd"] - 1.0) < 0.01  # $3 over 30 days across 3 paying users
    assert money["revenue_usd"] == 18.0 and money["subs_usd"] == 13.5 and money["packs_usd"] == 4.5
    assert money["card_payments"] == 2 and money["play_payments"] == 1
    assert money["free_ai_users"] == 1 and money["ai_cost_per_free_ai_user_usd"] == 0.5
    assert m["conversion"]["ever_paid"] == 2  # monthly + play; the sandbox payer doesn't count
