"""Access control, consent gate, uploads, encrypted keys, legal forms and account deletion (API level)."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import ASSETS, EXPORTS, USERS, VERSIONS, SqliteStore, db, now_iso


@pytest.fixture
def client(tmp_path):
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def as_user(c: TestClient, uid: str, verified: bool = True, consent: bool = True) -> dict:
    h = {"Authorization": f"Bearer test:{uid}:{uid}@example.com{'' if verified else ':unverified'}"}
    assert c.get("/api/me", headers=h).status_code == 200
    if consent:
        r = c.post("/api/consent", headers=h, json={"accept_terms": True,
                                                    "accept_privacy": True, "terms_version": TERMS_VERSION,
                                                    "privacy_version": PRIVACY_VERSION})
        assert r.status_code == 200, r.text
    return h


def tiny_video(path: Path) -> Path:
    subprocess.run([settings.ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=30",
                    "-f", "lavfi", "-i", "sine=frequency=440", "-t", "2", "-c:v", "libx264", "-c:a", "aac",
                    "-shortest", str(path)], check=True)
    return path


def test_isolation(client):
    alice, bob = as_user(client, "alice"), as_user(client, "bob")
    pid = client.post("/api/projects", headers=alice, json={"name": "Alice's trip"}).json()["id"]
    a = db().put(ASSETS, "asset1", {"uid": "alice", "project_id": pid, "filename": "x.mp4", "status": "ready",
                                    "original_key": "originals/alice/asset1.mp4", "created_at": now_iso()})
    db().put(VERSIONS, f"{pid}_1", {"uid": "alice", "project_id": pid, "number": 1, "plan": {"segments": []},
                                    "prompt": "hi", "created_at": now_iso()})
    e = db().put(EXPORTS, "exp1", {"uid": "alice", "project_id": pid, "version": 1, "preset": "youtube",
                                   "status": "done", "created_at": now_iso()})
    assert client.get(f"/api/projects/{pid}", headers=alice).status_code == 200
    assert client.get("/api/projects", headers=bob).json() == []
    for method, url, body in [
        ("get", f"/api/projects/{pid}", None), ("patch", f"/api/projects/{pid}", {"name": "x"}),
        ("delete", f"/api/projects/{pid}", None), ("post", f"/api/projects/{pid}/chat", {"message": "hi"}),
        ("get", f"/api/projects/{pid}/versions/1", None), ("get", f"/api/projects/{pid}/status", None),
        ("post", f"/api/projects/{pid}/export", {"preset": "youtube"}),
        ("post", f"/api/projects/{pid}/assets/init",
         {"filename": "a.mp4", "size": 10, "content_type": "video/mp4", "rights_confirmed": True}),
        ("get", f"/api/assets/{a['id']}", None), ("delete", f"/api/assets/{a['id']}", None),
        ("post", f"/api/assets/{a['id']}/complete", None), ("delete", f"/api/exports/{e['id']}", None),
    ]:
        r = getattr(client, method)(url, headers=bob, **({"json": body} if body is not None else {}))
        assert r.status_code == 404, (method, url, r.status_code, r.text)
    # a media link minted for alice's export can't be re-pointed at bob or tampered with
    from app.api.common import media_url
    link = media_url("xfile", "exp1", "alice")
    assert client.get(link.replace("u=alice", "u=bob")).status_code == 403
    assert client.get(link.replace("exp1", "exp2")).status_code == 403
    assert client.get(f"/api/projects/{pid}", headers=alice).status_code == 200


def test_requires_sign_in_consent_and_verified_email(client):
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/projects", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    h = as_user(client, "carol", consent=False)
    assert client.get("/api/projects", headers=h).status_code == 428  # must accept terms first
    r = client.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": False,
                                                     "terms_version": TERMS_VERSION,
                                                     "privacy_version": PRIVACY_VERSION})
    assert r.status_code == 400  # both documents are mandatory
    h = as_user(client, "carol")
    assert client.get("/api/projects", headers=h).status_code == 200
    unverified = as_user(client, "dave", verified=False)
    assert client.get("/api/projects", headers=unverified).status_code == 403
    db().update(USERS, "carol", {"suspended": True})
    assert client.get("/api/projects", headers=h).status_code == 403


def test_upload_flow_checks_content_rights_and_quota(client, tmp_path):
    h = as_user(client, "erin")
    pid = client.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    init = {"filename": "clip.mp4", "size": 1000, "content_type": "video/mp4", "rights_confirmed": False}
    assert client.post(f"/api/projects/{pid}/assets/init", headers=h, json=init).status_code == 400
    init["rights_confirmed"] = True
    assert client.post(f"/api/projects/{pid}/assets/init", headers=h,
                       json=init | {"content_type": "application/x-sh"}).status_code == 415
    r = client.post(f"/api/projects/{pid}/assets/init", headers=h, json=init).json()
    aid, url = r["asset"]["id"], r["upload"]["url"]
    assert client.put(url, content=tiny_video(tmp_path / "v.mp4").read_bytes()).status_code == 200
    assert client.put(url.replace("sig=", "sig=0"), content=b"x").status_code == 403
    done = client.post(f"/api/assets/{aid}/complete", headers=h).json()
    assert done["asset"]["status"] == "uploaded" and done["job"]["kind"] == "analyze"
    stored = db().get(ASSETS, aid)
    assert stored["rights"]["confirmed"] and stored["rights"]["terms_version"] == TERMS_VERSION
    # a file that isn't media is rejected by content, not extension
    r = client.post(f"/api/projects/{pid}/assets/init", headers=h, json=init | {"filename": "fake.mp4"}).json()
    client.put(r["upload"]["url"], content=b"#!/bin/sh\necho not a video\n" * 10)
    assert client.post(f"/api/assets/{r['asset']['id']}/complete", headers=h).status_code == 415
    assert db().get(ASSETS, r["asset"]["id"]) is None


def test_upload_offers_a_resumable_session_only_for_known_origins(client, monkeypatch):
    from app.storage import storage
    seen = []
    monkeypatch.setattr(storage, "resumable_session",
                        lambda key, ctype, size, origin: seen.append((size, origin)) or "https://upload/session")
    h = as_user(client, "fay")
    pid = client.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    init = {"filename": "clip.mp4", "size": 1000, "content_type": "video/mp4", "rights_confirmed": True}
    good = settings.public_origins[0]
    r = client.post(f"/api/projects/{pid}/assets/init", headers=h | {"Origin": good}, json=init).json()
    assert r["upload"]["resumable"] == "https://upload/session" and r["upload"]["url"]  # old clients keep the PUT
    client.post(f"/api/projects/{pid}/assets/init", headers=h | {"Origin": "https://evil.example"}, json=init)
    assert seen == [(1000, good), (1000, None)]  # the session is held to the declared size; no CORS for strangers


def test_music_does_not_use_the_daily_footage_allowance(client, tmp_path, monkeypatch):
    import dataclasses
    from app.api import projects as projects_api
    h = as_user(client, "faye")
    pid = client.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    real = projects_api.limits_for
    monkeypatch.setattr(projects_api, "limits_for",  # under a second of footage a day
                        lambda u: dataclasses.replace(real(u), raw_minutes_per_day=0.01))
    song = tmp_path / "song.wav"
    import subprocess
    subprocess.run([settings.ffmpeg, "-loglevel", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    str(song)], check=True)
    init = {"filename": "song.wav", "size": song.stat().st_size, "content_type": "audio/wav", "rights_confirmed": True}
    r = client.post(f"/api/projects/{pid}/assets/init", headers=h, json=init).json()
    assert r["asset"]["kind"] == "audio"  # known from the start, so it lands in Music, not among the clips
    client.put(r["upload"]["url"], content=song.read_bytes())
    assert client.post(f"/api/assets/{r['asset']['id']}/complete", headers=h).status_code == 200
    # the same allowance still stops video
    v = tiny_video(tmp_path / "v.mp4")
    r = client.post(f"/api/projects/{pid}/assets/init", headers=h,
                    json=init | {"filename": "v.mp4", "size": v.stat().st_size, "content_type": "video/mp4"}).json()
    client.put(r["upload"]["url"], content=v.read_bytes())
    assert client.post(f"/api/assets/{r['asset']['id']}/complete", headers=h).status_code == 429


def test_chat_without_ai_explains_simple_commands(client):
    h = as_user(client, "gina")
    pid = client.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    db().put(ASSETS, "a1", {"uid": "gina", "project_id": pid, "filename": "x.mp4", "status": "ready",
                            "kind": "video", "original_key": "x", "created_at": now_iso()})
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"}).json()
    assert r["messages"][-1]["data"]["kind"] == "info"
    assert "make it vertical" in r["messages"][-1]["text"]


def test_media_links_expire(client):
    from app.api.common import media_url
    link = media_url("xfile", "e1", "u1", ttl=-5)
    assert client.get(link).status_code == 403


def test_takedown_and_report_forms(client):
    notice = {"complainant_name": "Jane Rights", "complainant_email": "jane@example.com",
              "complainant_address": "1 Main Road, Cape Town", "work_description": "My song 'Example' (2024)",
              "infringing_material": "Export id abc123", "remedial_action": "Remove the video",
              "good_faith": True, "accurate_under_penalty": True, "signature": "Jane Rights"}
    r = client.post("/api/legal/takedown", json=notice).json()
    assert r["ok"] and len(r["reference"]) == 10
    assert client.post("/api/legal/takedown", json=notice | {"complainant_email": "nope"}).status_code == 422
    assert client.post("/api/legal/report", json={"reason": "csam", "details": "found something"}).json()["ok"]


def test_account_deletion_removes_everything(client):
    h = as_user(client, "hank")
    pid = client.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    assert client.post("/api/account/delete", headers=h, json={"confirm": "nope"}).status_code == 400
    assert client.post("/api/account/delete", headers=h, json={"confirm": "DELETE"}).json()["ok"]
    assert db().get(USERS, "hank") is None
    from app.store import PROJECTS
    assert db().get(PROJECTS, pid) is None


def test_admin_is_hidden_from_regular_users(client):
    h = as_user(client, "ivan")
    assert client.get("/api/admin/overview", headers=h).status_code == 404
    admin_email = settings.admin_emails[0]
    ah = {"Authorization": f"Bearer test:boss:{admin_email}"}
    client.get("/api/me", headers=ah)
    client.post("/api/consent", headers=ah, json={"accept_terms": True,
                                                  "accept_privacy": True, "terms_version": TERMS_VERSION,
                                                  "privacy_version": PRIVACY_VERSION})
    assert client.get("/api/admin/overview", headers=ah).status_code == 200


def _last_code(to: str) -> str:
    from app import mailer
    msg = next(m for m in reversed(mailer.OUTBOX) if m["To"] == to)
    return msg["Subject"].split()[0]


def test_email_code_verification(client):
    h = as_user(client, "vera", verified=False)
    assert client.get("/api/me", headers=h).json()["user"]["verify_mode"] == "code"
    assert client.get("/api/projects", headers=h).status_code == 403
    r = client.post("/api/verify/send", headers=h, json={})
    assert r.status_code == 200 and r.json()["sent"]
    code = _last_code("vera@example.com")
    assert len(code) == 6 and code.isdigit()
    # a page reload doesn't send another email; an immediate resend is throttled
    assert client.post("/api/verify/send", headers=h, json={}).json()["sent"] is False
    assert client.post("/api/verify/send", headers=h, json={"resend": True}).status_code == 429
    wrong = "000000" if code != "000000" else "111111"
    r = client.post("/api/verify/check", headers=h, json={"code": wrong})
    assert r.status_code == 400 and "4 tries left" in r.json()["detail"]
    r = client.post("/api/verify/check", headers=h, json={"code": code[:3] + " " + code[3:]})
    assert r.status_code == 200 and r.json()["user"]["email_verified"]
    # still verified on the next request even though the (test) token says unverified
    assert client.get("/api/projects", headers=h).status_code == 200
    assert db().get("email_codes", "vera") is None


def test_email_code_locks_after_five_wrong_tries(client):
    h = as_user(client, "walt", verified=False)
    client.post("/api/verify/send", headers=h, json={})
    code = _last_code("walt@example.com")
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        assert client.post("/api/verify/check", headers=h, json={"code": wrong}).status_code == 400
    r = client.post("/api/verify/check", headers=h, json={"code": code})
    assert r.status_code == 400 and "new code" in r.json()["detail"]


def test_code_is_bound_to_the_email_address(client):
    h = as_user(client, "xena", verified=False)
    client.post("/api/verify/send", headers=h, json={})
    code = _last_code("xena@example.com")
    other = {"Authorization": "Bearer test:xena:new-address@example.com:unverified"}
    assert client.post("/api/verify/check", headers=other, json={"code": code}).status_code == 400


def test_plans_are_listed_but_not_buyable(client):
    r = client.get("/api/plans").json()
    assert [p["id"] for p in r["plans"]] == ["free", "creator", "pro"] and r["billing_enabled"] is False
    assert r["plans"][1]["price_month"] == 15 and r["plans"][2]["price_month"] == 29 and "price_zar_month" not in r["plans"][1]
    h = as_user(client, "yuri")
    assert client.post("/api/billing/checkout", headers=h, json={"plan": "pro"}).status_code == 503
    db().update(USERS, "yuri", {"plan": "pro"})  # a paid plan without a payment behind it does nothing
    assert client.get("/api/me", headers=h).json()["user"]["plan"] == "free"


def test_apply_style_creates_an_undoable_version(client, monkeypatch, index):
    from app import services
    h = as_user(client, "stella")
    assert len(client.get("/api/styles").json()["styles"]) == 9
    pid = client.post("/api/projects", headers=h, json={"name": "Launch", "style": "product"}).json()["id"]
    assert client.get(f"/api/projects/{pid}", headers=h).json()["project"]["style"] == "product"
    # no footage yet: the choice is remembered, nothing breaks
    r = client.post(f"/api/projects/{pid}/style", headers=h, json={"style": "ugc"})
    assert r.status_code == 200 and "as soon as your footage" in r.json()["messages"][-1]["text"]
    assert client.post(f"/api/projects/{pid}/style", headers=h, json={"style": "nope"}).status_code == 400
    for aid in index.assets:
        db().put(ASSETS, aid, {"uid": "stella", "project_id": pid, "filename": f"{aid}.mp4", "status": "ready",
                               "kind": "video", "original_key": "x", "created_at": now_iso()})
    monkeypatch.setattr(services, "project_index", lambda assets: index)
    monkeypatch.setattr(services, "beats_for", lambda pid, t: [])
    r = client.post(f"/api/projects/{pid}/style", headers=h, json={"style": "cinematic"}).json()
    assert r["current_version"] == 1 and r["messages"][-1]["data"]["style"] == "cinematic"
    r = client.post(f"/api/projects/{pid}/style", headers=h, json={"style": "talking"}).json()
    assert r["current_version"] == 2 and r["messages"][-1]["data"]["previous"] == 1


def test_consent_reports_a_new_account_only_once(client):
    h = {"Authorization": "Bearer test:nina:nina@example.com"}
    client.get("/api/me", headers=h)
    body = {"accept_terms": True, "accept_privacy": True, "terms_version": TERMS_VERSION,
            "privacy_version": PRIVACY_VERSION}
    assert client.post("/api/consent", headers=h, json=body).json()["new_account"] is True
    assert client.post("/api/consent", headers=h, json=body).json()["new_account"] is False  # re-acceptance


def test_display_name_can_be_changed(client):
    from tests.test_credits import user
    h = user(client, "nia")
    r = client.patch("/api/settings", headers=h, json={"name": "  Nia \n  Okafor\t"})
    assert r.status_code == 200 and r.json()["user"]["name"] == "Nia Okafor"
    assert client.get("/api/me", headers=h).json()["user"]["name"] == "Nia Okafor"  # kept on the next sign-in
    assert client.patch("/api/settings", headers=h, json={"name": "   "}).status_code == 400
    assert client.patch("/api/settings", headers=h, json={"name": "x" * 61}).status_code == 400
    assert client.patch("/api/settings", headers=h, json={"model": "claude-sonnet-5-5"}).json()["user"]["name"] == "Nia Okafor"


def test_changing_the_model_keeps_the_credits_in_the_reply(client, monkeypatch):
    from tests.test_credits import user
    monkeypatch.setattr(settings, "anthropic_key", "sk-test")
    h = user(client, "oli")
    r = client.patch("/api/settings", headers=h, json={"model": "claude-opus-5-5"}).json()["user"]
    assert r["settings"]["model"] == "claude-opus-5-5"
    assert r["credits"] and r["credits"]["total"] == settings.signup_credits


def test_push_tokens_are_kept_per_device_and_capped(client):
    h = as_user(client, "gil")
    for i in range(7):
        assert client.post("/api/account/push-token", headers=h, json={"token": f"device-token-{i:02d}-xxxxxxxxxxxx"}).status_code == 200
    client.post("/api/account/push-token", headers=h, json={"token": "device-token-03-xxxxxxxxxxxx"})  # seen again
    tokens = db().get(USERS, "gil")["push_tokens"]
    assert len(tokens) == 5 and tokens[-1] == "device-token-03-xxxxxxxxxxxx" and len(set(tokens)) == 5
    from app import push
    assert push.notify("gil", "Your video is ready", "test") == 0  # local runs never call Firebase
    assert "push_tokens" not in client.get("/api/me", headers=h).json()["user"]


def test_the_first_video_guide_is_remembered_on_the_account(client):
    from tests.test_credits import user
    h = user(client, "guide")
    assert client.get("/api/me", headers=h).json()["user"]["settings"]["tutorial"] is None
    assert client.patch("/api/settings", headers=h, json={"tutorial": "active"}).json()["user"]["settings"]["tutorial"] == "active"
    assert client.patch("/api/settings", headers=h, json={"tutorial": "skipped"}).json()["user"]["settings"]["tutorial"] == "skipped"
    assert client.patch("/api/settings", headers=h, json={"tutorial": "hacked"}).status_code == 422


def test_every_job_kind_has_a_lane():
    """A handler without a lane fails at enqueue with a 500, after the upload has finished."""
    from app import jobs, services  # noqa: F401 - services registers the handlers
    assert set(jobs.HANDLERS) <= set(jobs.LANES)
