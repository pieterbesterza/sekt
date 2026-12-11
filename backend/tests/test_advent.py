"""SEKT Advent: one door a day, credits only on the day, never twice, the Christmas Eve gift grows, abuse gets none."""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient

from app import advent
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app import credits
from app.store import ADVENT_DAYS, CREDITS, USERS, SqliteStore, db


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "signup_grants_per_ip_per_day", 1000)
    monkeypatch.setattr(settings, "anthropic_key", "sk-ant-test")  # credits are only shown when AI is set up
    monkeypatch.setattr(settings, "staging", False)
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def on(monkeypatch, d: date):
    monkeypatch.setattr(advent, "local_today", lambda tz: d)


def user(c, uid):
    h = {"Authorization": f"Bearer test:{uid}:{uid}@example.com"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    return h


def total(c, h):
    return c.get("/api/me", headers=h).json()["user"]["credits"]["total"]


def test_season_phases(monkeypatch):
    monkeypatch.setattr(settings, "staging", False)
    assert advent.season(date(2026, 11, 1))["phase"] == "off"
    assert advent.season(date(2026, 11, 30))["phase"] == "off"  # starts on 1 December by default
    assert advent.season(date(2026, 12, 1))["day"] == 1
    monkeypatch.setattr(settings, "holiday_from_day", 20)  # optional countdown
    s = advent.season(date(2026, 11, 25))
    assert s["phase"] == "before" and s["days_to_go"] == 6 and s["theme"]
    assert advent.season(date(2026, 12, 7))["day"] == 7
    assert advent.season(date(2027, 1, 3)) == {**advent.season(date(2027, 1, 3)), "phase": "after", "year": 2026}
    assert advent.season(date(2027, 1, 10))["phase"] == "off"
    monkeypatch.setattr(settings, "staging", True)  # staging previews December in November
    assert advent.season(date(2026, 11, 19))["day"] == 19


def test_only_todays_door_and_credits_once(client, monkeypatch):
    h = user(client, "ann")
    start = total(client, h)
    on(monkeypatch, date(2026, 12, 1))
    assert client.post("/api/advent/2/open", headers=h).status_code == 400  # no peeking
    r = client.post("/api/advent/1/open", headers=h).json()
    assert r["first"] and r["door"]["gift"]["credits_given"] == 2
    again = client.post("/api/advent/1/open", headers=h).json()
    assert not again["first"]
    assert total(client, h) == start + 2
    assert len(db().query(CREDITS, uid="ann", reason="advent")) == 1
    cal = client.get("/api/advent", headers=h).json()
    assert [d["state"] for d in cal["doors"][:2]] == ["opened", "locked"]


def test_late_doors_show_the_idea_but_no_credits(client, monkeypatch):
    h = user(client, "ben")
    start = total(client, h)
    on(monkeypatch, date(2026, 12, 3))
    cal = client.get("/api/advent", headers=h).json()
    assert cal["doors"][0]["state"] == "late" and cal["doors"][2]["state"] == "today"
    g = client.post("/api/advent/1/open", headers=h).json()["door"]["gift"]
    assert g["credits_given"] == 0 and g["note"] == "late"
    g = client.post("/api/advent/2/open", headers=h).json()["door"]["gift"]
    assert g["prompt"] and g["note"] is None
    assert total(client, h) == start


def test_christmas_eve_grows_with_doors_opened_on_their_day(client, monkeypatch):
    h = user(client, "cat")
    for d in range(1, 13):  # 12 doors on their day: +3
        on(monkeypatch, date(2026, 12, d))
        client.post(f"/api/advent/{d}/open", headers=h)
    on(monkeypatch, date(2026, 12, 24))
    before = total(client, h)
    g = client.post("/api/advent/24/open", headers=h).json()["door"]["gift"]
    assert g["credits_given"] == advent.EVE_BASE + 3
    assert total(client, h) == before + advent.EVE_BASE + 3
    assert advent.MAX_CREDITS <= 25  # keep the season's cost small (free-tier rule)


def test_reused_inbox_gets_ideas_but_no_credits(client, monkeypatch):
    h = {"Authorization": "Bearer test:dan2:d.a.n+x@gmail.com"}
    h1 = {"Authorization": "Bearer test:dan1:dan@gmail.com"}
    for hh in (h1, h):
        client.get("/api/me", headers=hh)
        client.post("/api/consent", headers=hh, json={"accept_terms": True, "accept_privacy": True,
                                                      "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
        client.get("/api/me", headers=hh)
    assert db().get(USERS, "dan2")["credits"]["signup"] == "inbox_already_used"
    on(monkeypatch, date(2026, 12, 1))
    g = client.post("/api/advent/1/open", headers=h).json()["door"]["gift"]
    assert g["credits_given"] == 0 and g["note"] == "not_eligible"


def test_daily_cap(client, monkeypatch):
    monkeypatch.setattr(settings, "advent_grants_per_day", 1)
    on(monkeypatch, date(2026, 12, 1))
    client.post("/api/advent/1/open", headers=user(client, "eve"))
    g = client.post("/api/advent/1/open", headers=user(client, "fay")).json()["door"]["gift"]
    assert g["credits_given"] == 0 and g["note"] == "sold_out"


def test_off_season_has_no_theme(client, monkeypatch):
    on(monkeypatch, date(2026, 10, 1))
    cal = client.get("/api/advent", headers=user(client, "gus")).json()
    assert not cal["theme"] and all(d["state"] == "locked" for d in cal["doors"])


def test_time_zone_is_locked_by_the_first_door(client, monkeypatch):
    """Switching the computer's time zone can't turn yesterday's door back into today's."""
    seen = []
    monkeypatch.setattr(advent, "local_today", lambda tz: seen.append(tz) or date(2026, 12, 1))
    h = user(client, "ivy")
    client.post("/api/advent/1/open?tz=120", headers=h)
    assert db().get(USERS, "ivy")["advent"]["2026"]["tz"] == 120
    seen.clear()
    client.get("/api/advent?tz=-600", headers=h)
    client.post("/api/advent/1/open?tz=840", headers=h)
    assert seen and set(seen) == {120}


def test_a_failed_grant_is_paid_on_retry_exactly_once(client, monkeypatch):
    on(monkeypatch, date(2026, 12, 1))
    h = user(client, "jon")
    start = total(client, h)
    real = credits.add
    calls = {"n": 0}

    def flaky(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("store hiccup")
        return real(*a, **k)

    monkeypatch.setattr(credits, "add", flaky)
    with pytest.raises(RuntimeError):
        client.post("/api/advent/1/open", headers=h)
    assert db().get(USERS, "jon")["advent"]["2026"]["opened"]["1"]["credits"] == 2  # door recorded, not paid yet
    for _ in range(3):
        g = client.post("/api/advent/1/open", headers=h).json()["door"]["gift"]
    assert g["credits_given"] == 2
    assert total(client, h) == start + 2
    assert len([r for r in db().query(CREDITS, uid="jon") if r.get("reason") == "advent"]) == 1


def test_cap_counter_counts_each_gift_once(client, monkeypatch):
    monkeypatch.setattr(settings, "advent_grants_per_day", 2)
    on(monkeypatch, date(2026, 12, 1))
    h = user(client, "kim")
    for _ in range(3):  # double clicks don't use up slots
        client.post("/api/advent/1/open", headers=h)
    client.post("/api/advent/1/open", headers=user(client, "lou"))
    assert db().get(ADVENT_DAYS, "2026-12-01")["given"] == 2
    g = client.post("/api/advent/1/open", headers=user(client, "max")).json()["door"]["gift"]
    assert g["note"] == "sold_out"
