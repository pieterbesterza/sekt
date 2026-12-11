"""Prompt 04: the sample project, its one free AI edit, recut for other platforms, dashboard return hooks, and
lifecycle emails (opt-outs, unsubscribe links, once-only sending, the daily cap, video-ready only when away)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from app import lifecycle, samples
from app.config import settings
from app.storage import asset_prefix, storage
from app.store import ASSETS, EMAIL_LOG, EXPORTS, PROJECTS, USERS, db, now_iso
from tests.test_credits import client, fake_ai, me, project, user  # noqa: F401 - fixtures

OUT: list = []


@pytest.fixture(autouse=True)
def mail(monkeypatch):
    from app import mailer
    OUT.clear()
    monkeypatch.setattr(settings, "mail", "smtp")
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html, headers=None: OUT.append(
        {"to": to, "subject": subject, "text": text, "html": html, "headers": headers or {}}))


def build_sample_template(n=3):
    db().put(PROJECTS, samples.SAMPLE_PID, {"uid": samples.SAMPLE_UID, "name": samples.SAMPLE_NAME,
                                            "created_at": now_iso(), "current_version": 0, "template": True})
    for i in range(n):
        aid = f"sample{i + 1}"
        raw = f"{samples.RAW_PREFIX}/clip{i}.webm"
        storage.local_path(raw).write_bytes(b"x" * 1000)
        a = db().put(ASSETS, aid, {"uid": samples.SAMPLE_UID, "project_id": samples.SAMPLE_PID, "position": i,
                                   "filename": f"Clip {i}.webm", "kind": "video", "status": "ready",
                                   "size_bytes": 1000, "duration": 8, "original_key": raw, "sample": True,
                                   "created_at": now_iso()})
        pre = asset_prefix(samples.SAMPLE_UID, aid)
        storage.local_path(f"{pre}/index.json").write_text(json.dumps({"asset_id": aid, "duration": 8}))
        storage.local_path(f"{pre}/proxy.mp4").write_bytes(b"p")
        storage.local_path(f"{pre}/thumb.jpg").write_bytes(b"t")
        assert a


# ------------------------------------------------------------------ sample project

def test_sample_project_unavailable_without_template(client):
    h = user(client, "s0")
    r = client.post("/api/projects/sample", headers=h)
    assert r.status_code == 503


def test_sample_project_copies_ready_clips_and_skips_upload_quota(client):
    build_sample_template()
    h = user(client, "s1")
    r = client.post("/api/projects/sample", headers=h)
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    assert r.json()["sample"] is True
    mine = db().query(ASSETS, project_id=pid)
    assert len(mine) == 3 and all(a["status"] == "ready" and a["uid"] == "s1" and a["sample"] for a in mine)
    for a in mine:
        pre = asset_prefix("s1", a["id"])
        assert json.loads(storage.local_path(f"{pre}/index.json").read_text())["asset_id"] == a["id"]
        assert storage.exists(f"{pre}/proxy.mp4") and storage.exists(a["original_key"])
        assert a["original_key"].startswith("originals")
    # the template itself is untouched and not anyone's project
    assert len(db().query(ASSETS, project_id=samples.SAMPLE_PID)) == 3
    assert client.get(f"/api/projects/{samples.SAMPLE_PID}", headers=h).status_code == 404


def test_free_sample_edit_once_and_signup_credits_untouched(client):
    build_sample_template()
    h = user(client, "s2")
    start = me(client, h)
    assert start["sample_edit"] is True
    full = start["credits"]["total"]
    pid = client.post("/api/projects/sample", headers=h).json()["id"]
    d = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"}).json()
    d = d["messages"][-1]["data"]
    assert d["kind"] == "edit" and d["credits_used"] == 0 and d["free_sample_edit"] is True
    after = me(client, h)
    assert after["credits"]["total"] == full and after["sample_edit"] is False
    # the second AI edit is charged as normal
    d = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make it more dramatic and moody"}).json()
    assert d["messages"][-1]["data"]["credits_used"] == 1
    assert me(client, h)["credits"]["total"] == full - 1
    # a second sample project doesn't bring the free edit back
    pid2 = client.post("/api/projects/sample", headers=h).json()["id"]
    d = client.post(f"/api/projects/{pid2}/chat", headers=h, json={"message": "make something beautiful"}).json()
    assert d["messages"][-1]["data"]["credits_used"] == 1


def test_free_sample_edit_only_on_sample_projects(client, index):
    h = user(client, "s3")
    pid = project(client, h, "s3", index)
    d = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"}).json()
    assert d["messages"][-1]["data"]["credits_used"] == 1
    assert me(client, h)["sample_edit"] is True  # still there for the sample


def test_no_free_sample_edit_for_refused_signups(client):
    build_sample_template()
    h = user(client, "s4")
    u = db().get(USERS, "s4")
    db().update(USERS, "s4", {"credits": {**(u.get("credits") or {}), "signup": "inbox_already_used", "free": 0}})
    assert me(client, h)["sample_edit"] is False


# ------------------------------------------------------------------ recut and dashboard

def test_recut_is_free_and_makes_a_new_version(client, index):
    h = user(client, "r1")
    pid = project(client, h, "r1", index)
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    left = me(client, h)["credits"]["total"]
    r = client.post(f"/api/projects/{pid}/recut", headers=h, json={"aspect": "1:1"})
    assert r.status_code == 200, r.text
    v = r.json()["current_version"]
    assert me(client, h)["credits"]["total"] == left
    cards = client.get("/api/dashboard", headers=h).json()
    card = next(p for p in cards["projects"] if p["id"] == pid)
    assert card["aspect"] == "1:1" and v == 2
    assert client.post(f"/api/projects/{pid}/recut", headers=h, json={"aspect": "1:1"}).json()["unchanged"]
    assert client.post(f"/api/projects/{pid}/recut", headers=h, json={"aspect": "2:3"}).status_code == 422


def test_recut_needs_an_edit(client, index):
    h = user(client, "r2")
    pid = project(client, h, "r2", index)
    assert client.post(f"/api/projects/{pid}/recut", headers=h, json={"aspect": "9:16"}).status_code == 400
    h2 = user(client, "r3")
    assert client.post(f"/api/projects/{pid}/recut", headers=h2, json={"aspect": "9:16"}).status_code == 404


def test_dashboard_counts_this_months_videos_and_offers_make_another(client, index):
    h = user(client, "d1")
    d = client.get("/api/dashboard", headers=h).json()
    assert d["videos_this_month"] == 0 and d["make_another"] is None
    pid = project(client, h, "d1", index)
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    for i, when in enumerate([now_iso(), "2020-01-05T00:00:00+00:00"]):
        db().put(EXPORTS, f"e{i}", {"uid": "d1", "project_id": pid, "status": "done", "created_at": when, "version": 1, "preset": "tiktok",
                                    "finished_at": when})
    d = client.get("/api/dashboard", headers=h).json()
    assert d["videos_this_month"] == 1
    assert d["make_another"]["from"] == "p"


# ------------------------------------------------------------------ lifecycle emails

def _u(uid, **kw):
    return db().put(USERS, uid, {"email": f"{uid}@example.com", "email_verified": True, "plan": "free",
                                 "consent": {"terms_version": "x"}, "created_at": now_iso(), **kw})


def test_email_sent_once_with_unsubscribe_headers(client):
    u = _u("m1")
    assert lifecycle.send(u, "finish", "once", "S", "H", ["p"], ("Go", "https://x"))
    assert not lifecycle.send(u, "finish", "once", "S", "H", ["p"], ("Go", "https://x"))
    assert len(OUT) == 1
    hd = OUT[0]["headers"]
    assert hd["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click" and "/api/email/unsubscribe?" in hd["List-Unsubscribe"]
    assert "(Pty)" not in OUT[0]["html"] and "SEKT" in OUT[0]["html"]


def test_opt_out_in_settings_is_respected(client):
    h = user(client, "m2")
    r = client.patch("/api/settings", headers=h, json={"emails": {"winback": False, "nope": False}})
    prefs = {e["id"]: e["on"] for e in r.json()["user"]["settings"]["emails"]}
    assert prefs["winback"] is False and prefs["ready"] is True
    u = db().get(USERS, "m2")
    assert not lifecycle.send(u, "winback", "k", "S", "H", ["p"], ("Go", "https://x"))
    assert lifecycle.send(u, "ready", "k", "S", "H", ["p"], ("Go", "https://x"))


def test_one_click_unsubscribe(client):
    _u("m3")
    q = lifecycle.unsubscribe_query("m3", "refill")
    assert client.get(f"/api/email/unsubscribe?{q}").status_code == 200  # GET only shows a confirm page
    assert "refill" not in (db().get(USERS, "m3").get("email_off") or [])
    assert client.post(f"/api/email/unsubscribe?{q}").json()["ok"]
    assert db().get(USERS, "m3")["email_off"] == ["refill"]
    bad = q.replace("k=refill", "k=winback")
    assert client.post(f"/api/email/unsubscribe?{bad}").status_code == 400
    assert client.post(f"/api/email/unsubscribe?u=m3&k=all&s=forged").status_code == 400
    assert client.get(f"/api/email/unsubscribe/check?{q}").json()["ok"] is True


def test_daily_cap(client, monkeypatch):
    monkeypatch.setattr(settings, "lifecycle_daily_cap", 2)
    for i in range(4):
        lifecycle.send(_u(f"c{i}"), "finish", "once", "S", "H", ["p"], ("Go", "https://x"))
    assert len(OUT) == 2


def test_unverified_or_unconsented_never_emailed(client):
    assert not lifecycle.send(_u("n1", email_verified=False), "finish", "once", "S", "H", [], ("Go", "x"))
    assert not lifecycle.send(_u("n2", consent=None), "finish", "once", "S", "H", [], ("Go", "x"))
    assert not OUT


def test_video_ready_only_when_away(client):
    db().put(PROJECTS, "vp", {"uid": "v1", "name": "Trip"})
    _u("v1", last_seen_at=datetime.now(timezone.utc).isoformat())
    assert not lifecycle.video_ready("v1", "vp", "e1", "9:16 1080p")
    db().update(USERS, "v1", {"last_seen_at": (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()})
    assert lifecycle.video_ready("v1", "vp", "e1", "9:16 1080p")
    assert not lifecycle.video_ready("v1", "vp", "e1", "9:16 1080p")  # once per export
    assert "Trip" in OUT[0]["subject"]


def test_requests_mark_people_present(client):
    h = user(client, "t1")
    u = db().get(USERS, "t1")
    assert u["last_seen_at"] and u["active_day"] == u["signup_day"]
    assert not lifecycle.away(u)


def test_sweep_finish_unused_and_winback(client):
    now = datetime.now(timezone.utc)
    day = lambda d: (now - timedelta(days=d)).strftime("%Y-%m-%d")  # noqa: E731
    _u("w1", signup_day=day(1), created_at=(now - timedelta(hours=30)).isoformat())
    _u("w2", signup_day=day(1), created_at=(now - timedelta(hours=30)).isoformat())
    db().put(EXPORTS, "x", {"uid": "w2", "project_id": "p", "status": "done"})  # already exported: no nudge
    _u("w3", signup_day=day(3), created_at=(now - timedelta(days=3)).isoformat(),
       credits={"free": settings.signup_credits})
    _u("w4", active_day=day(14))
    out = lifecycle.sweep(now)
    assert out["finish"] == 1 and out["unused"] == 1 and out["winback"] == 1
    assert sorted(m["to"] for m in OUT) == ["w1@example.com", "w3@example.com", "w4@example.com"]
    lifecycle.sweep(now)
    assert len(OUT) == 3  # nothing twice
    assert len(db().query(EMAIL_LOG, uid="w1")) == 1


def test_internal_sweep_endpoint_needs_gcp_token_only_on_gcp(client):
    assert client.post("/internal/lifecycle").status_code == 200  # local backend: no OIDC
