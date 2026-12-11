"""Referrals: the friend gets free AI edits on sign-up; the inviter earns cash only once the friend pays for a plan.
Self-invites, repeats, throwaway inboxes, old accounts, refunds and over-cap inviters don't count."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.api import referrals
from app.config import settings
from app.store import USERS, db
from tests.test_credits import client, fake_ai, me, user  # noqa: F401 - shared fixtures and helpers


def code(c, h):
    return c.get("/api/referrals", headers=h).json()["code"]


def test_invite_gives_the_friend_credits_and_the_inviter_nothing_yet(client):
    inviter = user(client, "ann")
    friend = user(client, "bob")
    k = code(client, inviter)
    assert len(k) == 7 and code(client, inviter) == k  # stable
    before = me(client, friend)["credits"]["total"]
    r = client.post("/api/referrals/claim", headers=friend, json={"code": k.lower()})
    assert r.status_code == 200, r.text
    assert me(client, friend)["credits"]["total"] == before + referrals.REWARD
    assert me(client, inviter)["credits"]["total"] == settings.signup_credits  # no reward until the friend pays
    again = client.post("/api/referrals/claim", headers=friend, json={"code": k})
    assert again.status_code == 409
    stats = client.get("/api/referrals", headers=inviter).json()
    assert stats["joined"] == 1 and stats["paying"] == 0 and stats["pending_usd"] == 0
    assert stats["friends"][0]["status"] == "joined" and stats["friends"][0]["name"] == "b•••@example.com"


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


def test_badge_follows_the_plan(client):
    from app import services
    user(client, "joe")
    assert services.wants_badge("joe")  # free plan
    future = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()
    db().update(USERS, "joe", {"plan": "creator", "plan_until": future})
    assert not services.wants_badge("joe")  # paid: no badge
    db().update(USERS, "joe", {"plan_until": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()})
    assert services.wants_badge("joe")  # lapsed: back on free


def test_badge_only_on_exports(client):
    from app import services
    user(client, "kim")  # free plan
    assert services.badge_for("kim", "export")
    assert not services.badge_for("kim", "preview")


def test_visits_and_insights(client):
    inviter = user(client, "ivy")
    k = code(client, inviter)
    assert client.post("/api/referrals/visit", json={"code": k}).status_code == 200
    assert client.post("/api/referrals/visit", json={"code": k.lower()}).status_code == 200
    assert client.post("/api/referrals/visit", json={"code": "NOPE999"}).status_code == 200  # unknown: ignored
    friend = user(client, "jon")
    assert client.post("/api/referrals/claim", headers=friend, json={"code": k}).status_code == 200
    referrals.on_paid("jon", "pay1", "sub1", "dodo", "creator")
    r = client.get("/api/referrals/insights", headers=inviter)
    assert r.status_code == 200, r.text
    i = r.json()
    assert i["totals"] == {"visits": 2, "joins": 1, "subs": 1, "earned_usd": referrals.CASH_REWARD_USD, "voided": 0}
    assert len(i["days"]) >= 90 and i["days"][-1]["d"] == i["today"]
    last = i["days"][-1]
    assert last["visits"] == 2 and last["joins"] == 1 and last["subs"] == 1
    assert i["by_status"] == {"pending": 1} and i["plans"] == {"creator": 1}
    assert len(i["unlocks"]) == 1 and i["month_count"] == 1
    assert client.get("/api/referrals/insights").status_code in (401, 403)
