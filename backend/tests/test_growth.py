"""Prompt 05 growth features: share-page remixes, the showcase opt-in, free tools and publishing (API level)."""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import credits, jobs, mailer, publishing, services
from app.api import studio, tools
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.crypto import decrypt
from app.main import create_app
from app.plan.footage import AssetIndex, Shot
from app.security import limiter
from app.store import (EXPORTS, JOBS, MESSAGES, PROJECTS, PUBLISH_ACCOUNTS, PUBLISH_POSTS, SHARES, SHOWCASE,
                       TOOL_RUNS, USERS, SqliteStore, db, now_iso)
from app.storage import storage

MAIL: list[dict] = []


@pytest.fixture
def client(tmp_path, monkeypatch):
    MAIL.clear()
    monkeypatch.setattr(mailer, "send", lambda to, subject, text, html, headers=None: MAIL.append(
        {"to": to, "subject": subject, "text": text}))
    # tests have no proxy in front, so read the address the tools see from the header
    monkeypatch.setattr(tools, "client_ip", lambda r: r.headers.get("x-forwarded-for", "?"))
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def user(c, uid, email=None):
    h = {"Authorization": f"Bearer test:{uid}:{email or uid + '@example.com'}"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    return h


def paid(uid):
    db().update(USERS, uid, {"plan": "creator", "plan_until": "2999-01-01T00:00:00+00:00"})


def export(uid, eid="e1", pid="p1"):
    if not db().get(PROJECTS, pid):
        db().put(PROJECTS, pid, {"uid": uid, "name": "Garden tour", "created_at": now_iso(), "updated_at": now_iso(),
                                 "current_version": 1, "version_count": 1, "export_count": 1, "style": None})
    db().put(EXPORTS, eid, {"uid": uid, "project_id": pid, "version": 1, "preset": "tiktok", "status": "done",
                            "key": f"users/{uid}/exports/{eid}.mp4", "created_at": now_iso(), "job_id": "",
                            "width": 1080, "height": 1920, "duration": 20})
    storage.local_path(f"users/{uid}/exports/{eid}.mp4").write_bytes(b"\0" * 2048)


def queued(kind):
    return [j for j in db().query(JOBS) if j["kind"] == kind and j["status"] == "queued"]


DNA = {"cuts_per_min": 24.0, "median_shot": 2.4, "caption_y": 0.7, "caption_changes_per_s": 2.6, "zoom_moves": 3,
       "duration": 20.0}


# ---------------------------------------------------------------- 5.2 share pages become a remix loop

def _studied(monkeypatch, client, h):
    import app.media.reference as ref
    monkeypatch.setattr(ref, "analyze_style", lambda path: type("D", (), {"public": lambda self: dict(DNA)})())
    token = client.post("/api/exports/e1/share", headers=h).json()["token"]
    (job,) = queued("share_style")
    jobs.run_one(job)
    return token


def test_shared_video_style_can_be_remixed_and_credits_the_sharer(client, monkeypatch):
    owner = user(client, "own")
    export("own")
    token = client.post("/api/exports/e1/share", headers=owner).json()["token"]
    pub = client.get(f"/api/share/{token}").json()
    assert pub["remix"] is True and pub["style"] is None  # still being measured
    visitor = user(client, "vis")
    assert client.post(f"/api/share/{token}/remix", headers=visitor).status_code == 409
    import app.media.reference as ref
    monkeypatch.setattr(ref, "analyze_style", lambda path: type("D", (), {"public": lambda self: dict(DNA)})())
    for job in queued("share_style"):
        jobs.run_one(job)
    assert db().get(EXPORTS, "e1")["style"]["cuts_per_min"] == 24.0
    pub = client.get(f"/api/share/{token}").json()
    assert pub["style"]["cuts_per_min"] == 24 and pub["style"]["word_by_word"] is True

    r = client.post(f"/api/share/{token}/remix", headers=visitor)
    assert r.status_code == 200
    p = db().get(PROJECTS, r.json()["project_id"])
    assert p["uid"] == "vis" and p["reference"]["cuts_per_min"] == 24.0 and p["remix_of"] == token
    assert "picked" not in p["reference"]  # the "what to copy" popup opens
    assert any(m["project_id"] == p["id"] for m in db().query(MESSAGES, uid="vis"))
    assert not any(k.endswith(".mp4") for k in json.dumps(p).split('"'))  # only numbers, never the footage
    assert db().get(USERS, "vis")["signup_src"] == {**db().get(USERS, "vis")["signup_src"], "kind": "share",
                                                     "by": "own", "token": token}
    client.post(f"/api/share/{token}/remix", headers=visitor)  # a second remix doesn't count a second sign-up
    s = db().get(SHARES, token)
    assert s["signups"] == 1 and s["remixes"] == 2
    stats = client.get("/api/exports/e1/share", headers=owner).json()
    assert stats["signups"] == 1 and stats["remixes"] == 2

    # the owner's own remix isn't a sign-up; an old account isn't one either
    client.post(f"/api/share/{token}/remix", headers=owner)
    old = user(client, "old")
    db().update(USERS, "old", {"created_at": (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()})
    client.post(f"/api/share/{token}/remix", headers=old)
    assert db().get(SHARES, token)["signups"] == 1 and "signup_src" not in db().get(USERS, "old")


def test_owner_can_switch_remixing_off(client, monkeypatch):
    owner = user(client, "own")
    export("own")
    token = _studied(monkeypatch, client, owner)
    assert client.patch("/api/exports/e1/share", headers=user(client, "x"), json={"remix": False}).status_code == 404
    assert client.patch("/api/exports/e1/share", headers=owner, json={"remix": False}).json()["remix"] is False
    pub = client.get(f"/api/share/{token}").json()
    assert pub["remix"] is False and pub["style"] is None
    assert client.post(f"/api/share/{token}/remix", headers=user(client, "vis")).status_code == 403
    client.delete("/api/exports/e1/share", headers=owner)
    assert client.post(f"/api/share/{token}/remix", headers=user(client, "vis")).status_code == 404


def test_share_card_has_playable_open_graph_tags(client, monkeypatch):
    owner = user(client, "own")
    export("own")
    db().update(EXPORTS, "e1", {"thumb_key": "users/own/exports/e1.jpg"})
    token = client.post("/api/exports/e1/share", headers=owner).json()["token"]
    page = ('<html><head><meta property="og:title" content="SEKT" />'
            '<meta name="twitter:card" content="summary" /></head><body><div id="root"></div></body></html>')
    monkeypatch.setattr(studio, "_site_index", lambda: page)
    r = client.get(f"/w/{token}")
    assert r.status_code == 200 and '<div id="root">' in r.text
    assert f'og:video:secure_url" content="{settings.public_api.rstrip("/")}/api/share/{token}/video.mp4"' in r.text
    assert 'og:video:type" content="video/mp4"' in r.text and 'og:title" content="Garden tour' in r.text
    assert r.text.count('property="og:title"') == 1  # the site's default card is replaced, not doubled
    v = client.get(f"/api/share/{token}/video.mp4", follow_redirects=False)
    assert v.status_code == 302 and "/api/m/xwatch/e1?" in v.headers["location"]
    assert client.get(f"/api/share/{token}/poster.jpg", follow_redirects=False).status_code == 302
    # a dead link still gets the normal page, just without a video card
    assert 'og:video' not in client.get("/w/not-a-real-token-123").text


# ---------------------------------------------------------------- 5.5 opt-in showcase

def test_showcase_opt_in_admin_decision_and_withdrawal(client):
    h = user(client, "cre")
    export("cre")
    terms = client.get("/api/showcase/terms").json()
    assert client.post("/api/exports/e1/showcase", headers=h, json={"consent": True, "version": "old"}).status_code == 409
    assert client.post("/api/exports/e1/showcase", headers=user(client, "x"),
                       json={"consent": True, "version": terms["version"]}).status_code == 404
    r = client.post("/api/exports/e1/showcase", headers=h, json={"consent": True, "version": terms["version"]})
    assert r.json()["status"] == "pending"
    d = db().get(SHOWCASE, "e1")
    assert d["consent"]["version"] == terms["version"] and d["consent"]["text"] == terms["text"]

    boss = user(client, "boss", settings.admin_emails[0])
    assert client.get("/api/admin/showcase", headers=h).status_code in (403, 404)
    q = client.get("/api/admin/showcase", headers=boss).json()["items"]
    assert [i["id"] for i in q] == ["e1"] and q[0]["watch"]

    before = credits.balance(db().get(USERS, "cre"), grant=False)["total"]
    r = client.post("/api/admin/showcase/e1", headers=boss, json={"decision": "not_used"})
    assert r.status_code == 200 and r.json()["status"] == "not_used", r.text
    assert credits.balance(db().get(USERS, "cre"), grant=False)["total"] == before and not MAIL
    assert client.post("/api/admin/showcase/e1", headers=boss, json={"decision": "used"}).status_code == 200
    assert client.post("/api/admin/showcase/e1", headers=boss, json={"decision": "used"}).status_code == 409
    assert credits.balance(db().get(USERS, "cre"), grant=False)["total"] == before + 50
    assert len(MAIL) == 1 and MAIL[0]["to"] == "cre@example.com" and "(Pty)" not in MAIL[0]["text"]

    assert client.delete("/api/exports/e1/showcase", headers=h).json()["status"] is None
    assert db().get(SHOWCASE, "e1") is None
    assert client.get("/api/admin/showcase", headers=boss).json()["items"] == []
    assert credits.balance(db().get(USERS, "cre"), grant=False)["total"] == before + 50  # earned credits stay


def test_withdrawing_before_review_takes_it_out_of_the_queue(client):
    h = user(client, "cre")
    export("cre")
    v = client.get("/api/showcase/terms").json()["version"]
    client.post("/api/exports/e1/showcase", headers=h, json={"consent": True, "version": v})
    client.delete("/api/exports/e1/showcase", headers=h)
    boss = user(client, "boss", settings.admin_emails[0])
    assert client.post("/api/admin/showcase/e1", headers=boss, json={"decision": "used"}).status_code == 404


# ---------------------------------------------------------------- 5.3 free tools

def _upload(client, tool="fix-audio-loudness", ip="1.2.3.4", data=b"\0" * 100):
    hdr = {"X-Forwarded-For": ip}
    r = client.post(f"/api/tools/{tool}/runs", headers=hdr, json={"filename": "me.mp4", "size": len(data),
                                                                   "content_type": "video/mp4", "rights": True})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert client.put(r.json()["upload"]["url"], content=data).status_code == 200
    return run, hdr


def test_tools_need_no_account_but_have_daily_limits(client, monkeypatch):
    assert client.get("/api/tools/nope").status_code == 404
    info = client.get("/api/tools/add-captions", headers={"X-Forwarded-For": "1.2.3.4"}).json()
    assert info["left_today"] == 3 and info["max_seconds"] == 60
    r = client.post("/api/tools/add-captions/runs", json={"filename": "a.mp4", "size": 10, "content_type": "video/mp4",
                                                          "rights": False})
    assert r.status_code == 400  # rights first
    for _ in range(3):
        run, hdr = _upload(client)
        s = client.post(f"/api/tools/runs/{run}/start", headers=hdr).json()
        assert s["status"] == "queued"
    job = queued("tool")[0]
    assert job["uid"] == tools.TOOLS_UID and job["priority"] is False  # the free render lane
    assert client.post("/api/tools/fix-audio-loudness/runs", headers={"X-Forwarded-For": "1.2.3.4"},
                       json={"filename": "a.mp4", "size": 10, "content_type": "video/mp4", "rights": True}).status_code == 429
    assert client.get("/api/tools/add-captions", headers={"X-Forwarded-For": "1.2.3.4"}).json()["left_today"] == 0
    # someone else is still fine, until the global cap
    monkeypatch.setattr(settings, "tool_runs_per_day", 4)
    run, hdr = _upload(client, ip="5.6.7.8")
    assert client.post(f"/api/tools/runs/{run}/start", headers=hdr).status_code == 200
    run, hdr = _upload(client, ip="9.9.9.9")
    assert client.post(f"/api/tools/runs/{run}/start", headers=hdr).status_code == 503
    # a run only answers to the address that started it
    assert client.get(f"/api/tools/runs/{run}").status_code == 200
    assert client.post(f"/api/tools/runs/{run}/start", headers={"X-Forwarded-For": "8.8.8.8"}).status_code == 404


@pytest.mark.skipif(not shutil.which(settings.ffmpeg), reason="needs ffmpeg")
def test_a_tool_run_renders_a_watermarked_720p_result_and_cleans_up(client, monkeypatch, tmp_path):
    src = tmp_path / "in.mp4"
    subprocess.run([settings.ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=30:duration=3",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=3", "-shortest", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(src)], check=True)

    def fake_analyze(aid, name, position, path, workdir, progress, canceled):  # skip transcription in tests
        return AssetIndex(asset_id=aid, name=name, position=0, duration=3.0, width=1280, height=720, fps=30,
                          has_audio=True, shots=[Shot(start=0, end=3, score=0.5)]), {}
    monkeypatch.setattr(tools.an, "analyze", fake_analyze)
    run, hdr = _upload(client, data=src.read_bytes())
    client.post(f"/api/tools/runs/{run}/start", headers=hdr)
    jobs.run_one(queued("tool")[0])
    s = client.get(f"/api/tools/runs/{run}").json()
    assert s["status"] == "done", s
    assert min(s["width"], s["height"]) == 720 and s["video"]
    assert client.get(s["video"]).status_code == 200
    assert db().get(PROJECTS, run) is None  # the pseudo project and clip are gone, only the result stays
    assert services.wants_badge(tools.TOOLS_UID)


def test_a_failed_tool_run_says_why(client, monkeypatch):
    run, hdr = _upload(client, tool="add-captions", data=b"not a video at all")
    client.post(f"/api/tools/runs/{run}/start", headers=hdr)
    jobs.run_one(queued("tool")[0])
    s = client.get(f"/api/tools/runs/{run}").json()
    assert s["status"] == "failed" and "video" in s["error"].lower()
    assert db().get(TOOL_RUNS, run)["status"] == "failed"


# ---------------------------------------------------------------- 5.1 publishing

@pytest.fixture
def platforms(monkeypatch):
    for k in ("youtube_client_id", "youtube_client_secret", "tiktok_client_key", "tiktok_client_secret"):
        monkeypatch.setattr(settings, k, "test-" + k)
    seen = {"n": 0}

    def exchange(code):
        seen["n"] += 1
        return publishing.Linked(f"chan-{code}", f"Channel {code}", {"access_token": "at-" + code,
                                                                       "refresh_token": "rt", "expires_at": 9e12})
    uploads = []

    def upload(tokens, account, path, post, progress):
        uploads.append((tokens["access_token"], account["platform"], post["title"], post["hashtags"]))
        return {"post_id": "v1", "url": "https://youtu.be/v1", "note": ""}
    for p in (publishing.YouTube, publishing.TikTok):
        monkeypatch.setattr(p, "exchange", staticmethod(exchange))
        monkeypatch.setattr(p, "upload", staticmethod(upload))
    return uploads


def _connect(client, h, platform, code):
    url = client.post(f"/api/publish/connect/{platform}", headers=h).json()["url"]
    state = url.split("state=")[1].split("&")[0]
    from urllib.parse import unquote
    return client.get(f"/api/publish/callback/{platform}", params={"state": unquote(state), "code": code},
                      follow_redirects=False)


def test_publishing_is_hidden_until_a_platform_is_set_up(client):
    h = user(client, "pub")
    assert client.get("/api/publish/accounts", headers=h).json()["platforms"] == []
    assert client.post("/api/publish/connect/youtube", headers=h).status_code == 404
    feats = " ".join(f for p in client.get("/api/plans").json()["plans"] for f in p["features"]) \
        if client.get("/api/plans").status_code == 200 else ""
    assert "Post straight" not in feats and "AI writes the title" not in feats


def test_free_plan_connects_one_account_and_posts_now(client, platforms):
    h = user(client, "pub")
    export("pub")
    r = _connect(client, h, "youtube", "a")
    assert r.status_code == 302 and "publish=connected" in r.headers["location"]
    (acct,) = db().query(PUBLISH_ACCOUNTS, uid="pub")
    assert "at-a" not in json.dumps(acct) and json.loads(decrypt(acct["tokens"]))["access_token"] == "at-a"
    assert "tokens" not in json.dumps(client.get("/api/publish/accounts", headers=h).json())
    assert client.post("/api/publish/connect/youtube", headers=h).status_code == 403  # one per platform on Free
    # a forged or expired state is refused
    bad = client.get("/api/publish/callback/youtube", params={"state": "pub.youtube.9999999999.x.bad", "code": "z"},
                     follow_redirects=False)
    assert "publish=expired" in bad.headers["location"]

    later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    body = {"account_ids": [acct["id"]], "title": "My garden", "description": "Tour", "hashtags": ["garden", "#diy tips"]}
    assert client.post("/api/exports/e1/publish", headers=h, json={**body, "at": later}).status_code == 403
    assert client.post("/api/exports/e1/publish/suggest", headers=h).status_code == 403
    posts = client.post("/api/exports/e1/publish", headers=h, json=body).json()["posts"]
    assert posts[0]["status"] == "queued"
    jobs.run_one(queued("publish")[0])
    assert platforms == [("at-a", "youtube", "My garden", ["#garden", "#diytips"])]
    p = client.get("/api/publish/posts", headers=h, params={"export_id": "e1"}).json()["posts"][0]
    assert p["status"] == "done" and p["url"] == "https://youtu.be/v1"
    assert client.post("/api/exports/e1/publish", headers=user(client, "x"), json=body).status_code == 404


def test_paid_plans_schedule_and_connect_more_accounts(client, platforms):
    h = user(client, "pro")
    paid("pro")
    export("pro")
    for code in ("a", "b", "c"):
        _connect(client, h, "youtube", code)
    _connect(client, h, "tiktok", "t")
    ids = [a["id"] for a in db().query(PUBLISH_ACCOUNTS, uid="pro")]
    assert len(ids) == 4
    assert client.post("/api/exports/e1/publish", headers=h, json={
        "account_ids": ids[:1], "title": "x", "at": (datetime.now(timezone.utc) + timedelta(days=40)).isoformat()
    }).status_code == 400
    at = datetime.now(timezone.utc) + timedelta(days=3)
    posts = client.post("/api/exports/e1/publish", headers=h, json={"account_ids": ids, "title": "Soon",
                                                                     "at": at.isoformat()}).json()["posts"]
    assert len(posts) == 4 and {p["status"] for p in posts} == {"scheduled"}
    job = db().get(JOBS, posts[0]["id"]) or db().get(JOBS, db().get(PUBLISH_POSTS, posts[0]["id"])["job_id"])
    assert job["not_before"][:16] == at.isoformat()[:16]
    assert client.delete(f"/api/publish/posts/{posts[0]['id']}", headers=h).json()["ok"]
    assert db().get(PUBLISH_POSTS, posts[0]["id"])["status"] == "canceled"
    # disconnecting an account cancels what's scheduled to it
    client.delete(f"/api/publish/accounts/{posts[1]['account_id']}", headers=h)
    assert db().get(PUBLISH_POSTS, posts[1]["id"])["status"] == "canceled"


def test_a_failed_post_says_why(client, platforms, monkeypatch):
    h = user(client, "pub")
    export("pub")
    _connect(client, h, "tiktok", "t")
    (acct,) = db().query(PUBLISH_ACCOUNTS, uid="pub")

    def boom(*a, **k):
        raise publishing.PublishError("TikTok turned the video down (too short).")
    monkeypatch.setattr(publishing.TikTok, "upload", staticmethod(boom))
    client.post("/api/exports/e1/publish", headers=h, json={"account_ids": [acct["id"]], "title": "x"})
    jobs.run_one(queued("publish")[0])
    p = db().query(PUBLISH_POSTS, uid="pub")[0]
    assert p["status"] == "failed" and p["error"] == "TikTok turned the video down (too short)."


def test_account_deletion_removes_publishing_and_showcase(client, platforms):
    h = user(client, "gone")
    export("gone")
    _connect(client, h, "youtube", "a")
    v = client.get("/api/showcase/terms").json()["version"]
    client.post("/api/exports/e1/showcase", headers=h, json={"consent": True, "version": v})
    assert client.post("/api/account/delete", headers=h, json={"confirm": "DELETE"}).status_code == 200
    assert db().query(PUBLISH_ACCOUNTS, uid="gone") == [] and db().get(SHOWCASE, "e1") is None
