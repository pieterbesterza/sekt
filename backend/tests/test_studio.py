"""Hands-on editing, transcript, brand kit and share links (API level)."""
from __future__ import annotations

import subprocess

import pytest
from fastapi.testclient import TestClient

from app import services
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import ASSETS, EXPORTS, SqliteStore, db, now_iso


@pytest.fixture
def client(tmp_path, monkeypatch, index):
    monkeypatch.setattr(services, "project_index", lambda assets: index)
    monkeypatch.setattr(services, "beats_for", lambda pid, t: [])
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def user(c, uid):
    h = {"Authorization": f"Bearer test:{uid}:{uid}@example.com"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    return h


def edited_project(c, h, uid, index):
    pid = c.post("/api/projects", headers=h, json={"name": "Clip test"}).json()["id"]
    for aid in index.assets:
        db().put(ASSETS, aid, {"uid": uid, "project_id": pid, "filename": f"{aid}.mp4", "status": "ready",
                               "kind": "video", "original_key": "x", "created_at": now_iso()})
    assert c.post(f"/api/projects/{pid}/style", headers=h, json={"style": "talking"}).status_code == 200
    return pid


def test_direct_edits_make_free_undoable_versions(client, index):
    h = user(client, "ed")
    pid = edited_project(client, h, "ed", index)
    n_before = len(client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["segments"])
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "split", "at": 1.0}],
                                                                  "label": "Split clip 1"})
    assert r.status_code == 200, r.text
    assert r.json()["current_version"] == 2 and r.json()["messages"][0]["data"]["source"] == "manual"
    st = client.get(f"/api/projects/{pid}", headers=h).json()
    assert len(st["plan"]["segments"]) == n_before + 1
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "delete", "segments": [1]}]})
    assert r.status_code == 200 and r.json()["current_version"] == 3
    # only editing ops are allowed here, and impossible edits explain themselves
    assert client.post(f"/api/projects/{pid}/edit", headers=h,
                       json={"ops": [{"op": "assemble", "target_seconds": 9}]}).status_code == 400
    assert client.post(f"/api/projects/{pid}/edit", headers=h,
                       json={"ops": [{"op": "split", "at": 9999}]}).status_code == 400


def test_transcript_and_caption_fixes(client, index):
    h = user(client, "tx")
    pid = edited_project(client, h, "tx", index)
    words = client.get(f"/api/projects/{pid}/transcript", headers=h).json()["words"]
    assert words and {"text", "start", "end", "asset_id", "t"} <= set(words[0])
    w = words[0]
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={
        "ops": [{"op": "fix_caption", "asset_id": w["asset_id"], "t": w["t"], "text": "Howdy"}], "label": "Fixed"})
    assert r.status_code == 200
    again = client.get(f"/api/projects/{pid}/transcript", headers=h).json()["words"]
    assert again[0]["text"] == "Howdy" and again[0]["fixed"]
    # text-based cutting: removing a word's span shortens the video
    total = client.get(f"/api/projects/{pid}", headers=h).json()["total_duration"]
    cut = {"op": "cut_range", "start": again[1]["start"], "end": again[2]["end"]}
    assert client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [cut]}).status_code == 200
    assert client.get(f"/api/projects/{pid}", headers=h).json()["total_duration"] < total


def test_brand_logo_and_colour(client, tmp_path):
    h = user(client, "br")
    png = tmp_path / "logo.png"
    subprocess.run([settings.ffmpeg, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x88C5EC:s=400x120",
                    "-frames:v", "1", str(png)], check=True)
    r = client.post("/api/brand/logo", headers=h, files={"file": ("logo.png", png.read_bytes(), "image/png")})
    assert r.status_code == 200 and r.json()["logo"].startswith("/api/m/blogo/br?")
    assert client.get(r.json()["logo"]).status_code == 200  # the signed link serves it
    bad = client.post("/api/brand/logo", headers=h, files={"file": ("x.png", b"not an image", "image/png")})
    assert bad.status_code == 415
    assert client.put("/api/brand", headers=h, json={"color": "#88c5ec"}).json()["color"] == "#88C5EC"
    assert client.put("/api/brand", headers=h, json={"color": "blue"}).status_code == 422
    assert client.delete("/api/brand/logo", headers=h).json()["logo"] is None


def test_share_links_can_be_watched_and_revoked(client):
    h = user(client, "sh")
    db().put(EXPORTS, "e1", {"uid": "sh", "project_id": "p1", "version": 1, "preset": "tiktok", "status": "done",
                             "key": "x.mp4", "created_at": now_iso(), "job_id": ""})
    assert client.post("/api/exports/e1/share", headers=user(client, "other")).status_code == 404  # not yours
    token = client.post("/api/exports/e1/share", headers=h).json()["token"]
    assert client.post("/api/exports/e1/share", headers=h).json()["token"] == token  # same link again
    pub = client.get(f"/api/share/{token}")  # no sign-in needed
    assert pub.status_code == 200 and pub.json()["video"].startswith("/api/m/xwatch/e1?")
    client.delete("/api/exports/e1/share", headers=h)
    assert client.get(f"/api/share/{token}").status_code == 404
    assert client.get("/api/share/nonsense-token").status_code == 404


def test_storage_breakdown_and_clearing(client, index):
    h = user(client, "st")
    pid = edited_project(client, h, "st", index)
    from app.storage import project_prefix, storage
    pre = project_prefix("st", pid)
    storage.local_path(f"{pre}/previews/old.mp4").write_bytes(b"x" * 1000)
    storage.local_path(f"{pre}/exports/e9.mp4").write_bytes(b"y" * 500)
    storage.local_path("originals/st/a1.mp4").write_bytes(b"z" * 200)
    db().put(EXPORTS, "e9", {"uid": "st", "project_id": pid, "version": 1, "preset": "tiktok", "status": "done",
                             "key": f"{pre}/exports/e9.mp4", "created_at": now_iso(), "job_id": ""})
    s = client.get("/api/storage", headers=h).json()
    row = next(r for r in s["projects"] if r["id"] == pid)
    assert row["previews"] >= 1000 and row["exports"] == 500 and s["used"] >= 1700
    r = client.post("/api/storage/clear-previews", headers=h).json()
    assert r["freed"] >= 1000 and not storage.exists(f"{pre}/previews/old.mp4")
    r = client.post(f"/api/projects/{pid}/clear-exports", headers=h).json()
    assert r["freed"] == 500 and db().get(EXPORTS, "e9") is None
    assert client.post(f"/api/projects/{pid}/clear-exports", headers=user(client, "other2")).status_code == 404


def test_unused_files_are_shown_and_cleared(client, index):
    h = user(client, "un")
    pid = edited_project(client, h, "un", index)
    from app.storage import storage
    kept = [k for k, _ in storage.list_sizes("users/un")]
    storage.local_path("originals/un/gone1.mp4").write_bytes(b"z" * 300)  # upload landed after its clip was deleted
    storage.local_path("users/un/assets/gone2/proxy.mp4").write_bytes(b"z" * 200)
    storage.local_path("users/un/projects/oldproj/previews/p.mp4").write_bytes(b"z" * 100)
    storage.local_path("originals/un/gone3.mp4").write_bytes(b"z" * 50)
    s = client.get("/api/storage", headers=h).json()
    assert s["unused"] == 650
    r = client.post("/api/assets/gone3/complete", headers=h)  # a late upload cleans up after itself
    assert r.status_code == 404 and not storage.exists("originals/un/gone3.mp4")
    r = client.post("/api/storage/clear-unused", headers=h).json()
    assert r["freed"] == 600 and r["unused"] == 0
    assert not storage.exists("originals/un/gone1.mp4") and not storage.exists("users/un/assets/gone2/proxy.mp4")
    assert all(storage.exists(k) for k in kept)  # the live project's files stay
    assert any(row["id"] == pid for row in r["projects"])


def test_music_can_be_picked_by_hand(client, index):
    h = user(client, "mu")
    pid = edited_project(client, h, "mu", index)
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "music", "track": "none"}]})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["music"]["track"] is None


def test_support_requests_are_stored(client):
    h = user(client, "sp")
    r = client.post("/api/support", headers=h, json={"kind": "suggestion", "subject": "Dark mode toggle",
                                                     "message": "Would love a lighter theme for daytime."})
    assert r.status_code == 200 and r.json()["reference"]
    assert client.get("/api/support", headers=h).json()[0]["subject"] == "Dark mode toggle"
    assert client.post("/api/support", headers=h, json={"kind": "spam", "subject": "x", "message": "y"}).status_code == 422
    assert client.post("/api/support", json={"kind": "support", "subject": "Help me", "message": "a long message"}).status_code == 401
