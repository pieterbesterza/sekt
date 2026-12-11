"""AI voiceover: paid plans only, audio made once per line, a monthly allowance, mixed under the picture."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import services, tts
from app.config import PRIVACY_VERSION, TERMS_VERSION
from app.main import create_app
from app.plan.ops import Context, OpError, apply_ops, parse_ops
from app.plan.schema import EditPlan, Segment
from app.render.builder import RenderSpec, Source, build
from app.security import limiter
from app.store import ASSETS, USERS, SqliteStore, db, now_iso


def plan2() -> EditPlan:
    return EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=1, end=4),
                              Segment(id="s2", asset_id="talk", start=0.5, end=3)], next_id=3)


def test_voiceover_is_for_paid_plans_only(index):
    with pytest.raises(OpError, match="Creator and Pro"):
        apply_ops(plan2(), parse_ops([{"op": "voiceover", "text": "Hello there."}]), Context(index))


def test_lines_follow_each_other_and_ride_with_their_clip(index):
    ctx = Context(index, voice_allowed=True)
    p = apply_ops(plan2(), parse_ops([
        {"op": "voiceover", "text": "First we went to the beach."},
        {"op": "voiceover", "text": "Then the sun came out."},
        {"op": "voiceover", "text": "Look at this.", "segment": "s2", "offset": 0.5}]), ctx)
    a, b, c = p.voiceover
    assert a.start == 0 and b.start > a.start and b.voice == a.voice
    assert c.anchor == "segment" and c.start == pytest.approx(3.5)
    # the clip moves to the front: its line goes with it
    p2 = apply_ops(p, parse_ops([{"op": "move", "segment": "s2", "to_position": 1}]), ctx)
    assert next(v for v in p2.voiceover if v.id == c.id).start == pytest.approx(0.5)
    # rewriting a line forgets its old audio; removing works for anyone, even after a downgrade
    p.voiceover[0].audio = "users/u/projects/p/voice/x.mp3"
    p3 = apply_ops(p, parse_ops([{"op": "voiceover", "id": a.id, "text": "First, the beach."}]), ctx)
    assert p3.voiceover[0].text == "First, the beach." and p3.voiceover[0].audio == ""
    p4 = apply_ops(p, parse_ops([{"op": "remove_voiceover"}]), Context(index))
    assert p4.voiceover == []


def test_the_narrator_is_mixed_in_and_ducks_the_clips(index):
    p = plan2()
    srcs = {aid: Source(path=Path(f"/data/{aid}.mp4"), kind="video", width=a.width, height=a.height, has_audio=True)
            for aid, a in index.assets.items()}
    spec = RenderSpec(voice=[(0.5, Path("/v/a.mp3"), 1.0, True), (2.0, Path("/v/b.mp3"), 1.0, True)])
    cmd = build(p, index, srcs, spec, Path("/out/x.mp4"))
    graph = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "/v/a.mp3" in cmd.args and "/v/b.mp3" in cmd.args
    assert "adelay=500|500" in graph and "[sp][vok]sidechaincompress" in graph and "[aout]" in graph


@pytest.fixture
def client(tmp_path, monkeypatch, index):
    monkeypatch.setattr(services, "project_index", lambda assets: index)
    monkeypatch.setattr(services, "beats_for", lambda pid, t: [])
    calls: list[str] = []
    monkeypatch.setattr(tts, "synthesize", lambda text, voice: calls.append(text) or b"ID3fake-audio")
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        c.calls = calls
        yield c
    limiter.reset()


def _user(c, uid, plan=None):
    h = {"Authorization": f"Bearer test:{uid}:{uid}@example.com"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    if plan:
        until = (datetime.now(timezone.utc) + timedelta(days=30)).isoformat()
        db().update(USERS, uid, {"plan": plan, "plan_until": until})
    return h


def _project(c, h, uid, index):
    pid = c.post("/api/projects", headers=h, json={"name": "VO"}).json()["id"]
    for aid in index.assets:
        db().put(ASSETS, aid, {"uid": uid, "project_id": pid, "filename": f"{aid}.mp4", "status": "ready",
                               "kind": "video", "original_key": "x", "created_at": now_iso()})
    assert c.post(f"/api/projects/{pid}/style", headers=h, json={"style": "talking"}).status_code == 200
    return pid


def test_free_users_are_told_it_comes_with_a_plan(client, index):
    h = _user(client, "free1")
    pid = _project(client, h, "free1", index)
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "voiceover", "text": "Hi"}]})
    assert r.status_code == 402 and "Creator and Pro" in r.json()["detail"]
    assert client.calls == []
    assert client.get("/api/me", headers=h).json()["user"]["voice"]["chars_per_month"] == 0


def test_paid_users_get_audio_once_and_it_counts_against_the_month(client, index):
    h = _user(client, "pay1", plan="creator")
    pid = _project(client, h, "pay1", index)
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "voiceover", "text": "Welcome back."}]})
    assert r.status_code == 200, r.text
    line = client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["voiceover"][0]
    assert line["audio"].startswith(f"users/pay1/projects/{pid}/voice/") and line["duration"] > 0
    assert client.calls == ["Welcome back."]
    # undo and redo, or the same words again, never pay twice
    client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "remove_voiceover"}]})
    client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "voiceover", "text": "Welcome back."}]})
    assert client.calls == ["Welcome back."]
    v = client.get("/api/me", headers=h).json()["user"]["voice"]
    assert v["used"] == len("Welcome back.") and v["chars_per_month"] == 20_000
    # over the allowance: refused, nothing spoken, nothing charged
    db().update(USERS, "pay1", {"voice_usage": {"month": tts.month(), "chars": 19_995}})
    r = client.post(f"/api/projects/{pid}/edit", headers=h,
                    json={"ops": [{"op": "voiceover", "text": "This line is much too long for what is left."}]})
    assert r.status_code == 402 and "left this month" in r.json()["detail"]
    assert db().get(USERS, "pay1")["voice_usage"]["chars"] == 19_995


def test_a_failed_voice_service_gives_the_characters_back(client, index, monkeypatch):
    h = _user(client, "pay2", plan="pro")
    pid = _project(client, h, "pay2", index)

    def boom(text, voice):
        raise RuntimeError("tts down")
    monkeypatch.setattr(tts, "synthesize", boom)
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "voiceover", "text": "Hello."}]})
    assert r.status_code == 503
    assert tts.used_this_month(db().get(USERS, "pay2")) == 0
    assert client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["voiceover"] == []
