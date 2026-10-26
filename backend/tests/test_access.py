"""Access control: user A's projects, clips, versions and exports are invisible to user B."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.db import Asset, Export, PlanVersion, session_scope
from app.main import create_app
from app.security import limiter


@pytest.fixture
def app():
    a = create_app(workers=False)
    with TestClient(a) as c:
        yield a, c
    limiter.reset()


def client_for(app, email):
    c = TestClient(app)
    csrf = c.get("/api/auth/me").json()["csrf"]
    r = c.post("/api/auth/signup", json={"email": email, "password": "correct horse battery"},
               headers={"x-csrf-token": csrf})
    assert r.status_code == 200, r.text
    c.headers["x-csrf-token"] = r.json()["csrf"]
    return c


def test_isolation(app):
    a_app, _ = app
    alice = client_for(a_app, "alice@example.com")
    bob = client_for(a_app, "bob@example.com")
    pid = alice.post("/api/projects", json={"name": "Alice's trip"}).json()["id"]
    with session_scope() as s:
        from app.db import Project
        p = s.get(Project, pid)
        asset = Asset(project_id=pid, user_id=p.user_id, filename="x.mp4", status="ready")
        s.add(asset)
        s.flush()
        s.add(PlanVersion(project_id=pid, number=1, plan={"segments": []}, prompt="hi"))
        e = Export(user_id=p.user_id, project_id=pid, version=1, preset="youtube", status="done")
        s.add(e)
        s.flush()
        aid, eid = asset.id, e.id

    assert alice.get(f"/api/projects/{pid}").status_code == 200
    assert [p["id"] for p in bob.get("/api/projects").json()] == []
    for method, url in [
        ("get", f"/api/projects/{pid}"), ("patch", f"/api/projects/{pid}"), ("delete", f"/api/projects/{pid}"),
        ("post", f"/api/projects/{pid}/chat"), ("get", f"/api/projects/{pid}/versions/1"),
        ("get", f"/api/projects/{pid}/versions/1/preview"), ("post", f"/api/projects/{pid}/export"),
        ("get", f"/api/assets/{aid}"), ("delete", f"/api/assets/{aid}"), ("get", f"/api/assets/{aid}/thumb"),
        ("get", f"/api/assets/{aid}/proxy"), ("get", f"/api/exports/{eid}/file"), ("delete", f"/api/exports/{eid}"),
        ("get", f"/api/projects/{pid}/events"),
    ]:
        kwargs = {}
        if method in ("post", "patch"):
            kwargs["json"] = {"name": "x", "message": "hi", "preset": "youtube"}
        r = getattr(bob, method)(url, **kwargs)
        assert r.status_code == 404, (method, url, r.status_code)
    r = bob.post(f"/api/projects/{pid}/assets", files={"file": ("a.mp4", b"0000", "video/mp4")})
    assert r.status_code == 404
    # still intact for alice
    assert alice.get(f"/api/projects/{pid}").status_code == 200


def test_requires_login_and_csrf(app):
    a_app, c = app
    assert c.get("/api/projects").status_code == 401
    alice = client_for(a_app, "carol@example.com")
    no_csrf = TestClient(a_app, cookies=alice.cookies)
    assert no_csrf.post("/api/projects", json={"name": "x"}).status_code == 403
    assert alice.post("/api/projects", json={"name": "x"}).status_code == 200


def test_login_flow_and_rate_limit(app):
    a_app, _ = app
    client_for(a_app, "dave@example.com")
    c = TestClient(a_app)
    csrf = c.get("/api/auth/me").json()["csrf"]
    h = {"x-csrf-token": csrf}
    assert c.post("/api/auth/login", json={"email": "dave@example.com", "password": "wrong-password"},
                  headers=h).status_code == 401
    r = c.post("/api/auth/login", json={"email": "DAVE@example.com", "password": "correct horse battery"}, headers=h)
    assert r.status_code == 200
    codes = [c.post("/api/auth/login", json={"email": "dave@example.com", "password": "nope-nope"},
                    headers={"x-csrf-token": r.json()["csrf"]}).status_code for _ in range(10)]
    assert 429 in codes


def test_duplicate_signup_and_weak_password(app):
    a_app, _ = app
    client_for(a_app, "erin@example.com")
    c = TestClient(a_app)
    csrf = c.get("/api/auth/me").json()["csrf"]
    r = c.post("/api/auth/signup", json={"email": "erin@example.com", "password": "another good one"},
               headers={"x-csrf-token": csrf})
    assert r.status_code == 409
    r = c.post("/api/auth/signup", json={"email": "frank@example.com", "password": "password"},
               headers={"x-csrf-token": csrf})
    assert r.status_code == 400
