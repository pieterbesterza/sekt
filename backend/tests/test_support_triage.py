"""Admin support tickets: status, re-categorising, notes, close archives and reopen un-archives."""
from __future__ import annotations

from app.config import settings
from app.store import SUPPORT, db
from tests.test_credits import client, fake_ai, me, user  # noqa: F401 - shared fixtures and helpers


def _ticket(c, h):
    r = c.post("/api/support", headers=h, json={"kind": "bug", "subject": "Export stuck",
                                                 "message": "It stops at ninety percent every time."})
    return r.json()["reference"]


def test_triage_flow(client):
    h = user(client, "ann")
    admin = user(client, "boss", settings.admin_emails[0])
    ref = _ticket(client, h)
    url = f"/api/admin/support/{ref}/triage"
    assert client.post(url, headers=h, json={"status": "in_progress"}).status_code == 404  # admins only

    assert client.post(url, headers=admin, json={"status": "in_progress", "kind": "billing"}).status_code == 200
    t = db().get(SUPPORT, ref)
    assert t["status"] == "in_progress" and t["kind"] == "billing" and not t.get("archived_at")
    assert client.post(url, headers=admin, json={"kind": "nope"}).status_code == 422

    assert client.post(url, headers=admin, json={"status": "closed", "note": "Fixed in 1.2"}).status_code == 200
    t = db().get(SUPPORT, ref)
    assert t["archived_at"] and t["notes"][-1]["text"] == "Fixed in 1.2"
    row = next(x for x in client.get("/api/admin/overview", headers=admin).json()["support"] if x["id"] == ref)
    assert row["archived_at"]
    assert client.get("/api/support", headers=h).json()[0]["status"] == "closed"

    assert client.post(url, headers=admin, json={"status": "received"}).status_code == 200
    assert db().get(SUPPORT, ref)["archived_at"] is None
