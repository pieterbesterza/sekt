"""Referrals: both sides get free AI edits; self-invites, repeats, throwaway inboxes, old accounts and over-cap
inviters don't."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.api import referrals
from app.config import settings
from app.store import USERS, db
from tests.test_credits import client, fake_ai, me, user  # noqa: F401 - shared fixtures and helpers


def code(c, h):
    return c.get("/api/referrals", headers=h).json()["code"]


def test_invite_rewards_both_sides_once(client):
    inviter = user(client, "ann")
    friend = user(client, "bob")
    k = code(client, inviter)
    assert len(k) == 7 and code(client, inviter) == k  # stable
    before = me(client, friend)["credits"]["total"]
    r = client.post("/api/referrals/claim", headers=friend, json={"code": k.lower()})
    assert r.status_code == 200, r.text
    assert me(client, friend)["credits"]["total"] == before + referrals.REWARD
    assert me(client, inviter)["credits"]["total"] == settings.signup_credits + referrals.REWARD
    again = client.post("/api/referrals/claim", headers=friend, json={"code": k})
    assert again.status_code == 409
    stats = client.get("/api/referrals", headers=inviter).json()
    assert stats["joined"] == 1 and stats["earned"] == referrals.REWARD


def test_no_self_invites_or_bad_codes(client):
    h = user(client, "cat")
    assert client.post("/api/referrals/claim", headers=h, json={"code": code(client, h)}).status_code == 400
    assert client.post("/api/referrals/claim", headers=h, json={"code": "NOPE999"}).status_code == 404


def test_throwaway_inboxes_and_old_accounts_get_nothing(client):
    k = code(client, user(client, "dan"))
    fake = user(client, "eve", email="eve@mailinator.com")
    assert client.post("/api/referrals/claim", headers=fake, json={"code": k}).status_code == 409
    old = user(client, "fay")
    db().update(USERS, "fay", {"created_at": (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()})
    assert client.post("/api/referrals/claim", headers=old, json={"code": k}).status_code == 409


def test_inviter_reward_is_capped_per_month(client, monkeypatch):
    monkeypatch.setattr(referrals, "REFERRER_MONTHLY_CAP", 1)
    k = code(client, user(client, "gus"))
    for name in ("hal", "ivy"):
        assert client.post("/api/referrals/claim", headers=user(client, name), json={"code": k}).status_code == 200
    # both friends got their credits; the inviter only once
    assert db().get(USERS, "gus")["credits"]["free"] == settings.signup_credits + referrals.REWARD
    assert db().get(USERS, "ivy")["credits"]["free"] == settings.signup_credits + referrals.REWARD


def test_badge_follows_the_plan(client):
    from app import services
    user(client, "joe")
    assert services.wants_badge("joe")  # free plan
    future = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()
    db().update(USERS, "joe", {"plan": "creator", "plan_until": future})
    assert not services.wants_badge("joe")  # paid: no badge
    db().update(USERS, "joe", {"plan_until": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()})
    assert services.wants_badge("joe")  # lapsed: back on free
