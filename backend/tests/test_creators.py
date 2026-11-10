"""Creator program: apply once, nothing granted until an admin approves, credits in two parts, no double grants."""
from __future__ import annotations

from app.config import settings
from app.store import CREATORS, db
from tests.test_credits import client, fake_ai, me, user  # noqa: F401 - shared fixtures and helpers

FORM = {"platform": "tiktok", "channel_url": "https://www.tiktok.com/@kim", "followers": 12_000, "niche": "Fitness",
        "country": "Canada", "idea": "A day of gym clips cut into a 30 second Reel with SEKT, showing the prompt.",
        "agree": True}


def review(c, admin, uid, action, credits=0):
    return c.post(f"/api/admin/creators/{uid}/review", headers=admin, json={"action": action, "credits": credits})


def test_apply_approve_post_complete(client):
    h = user(client, "kim")
    admin = user(client, "boss", settings.admin_emails[0])
    start = me(client, h)["credits"]["total"]
    assert client.get("/api/creators/me", headers=h).json()["application"] is None
    assert client.post("/api/creators/apply", headers=h, json=FORM).status_code == 200
    assert client.post("/api/creators/apply", headers=h, json=FORM).status_code == 409  # once
    assert me(client, h)["credits"]["total"] == start  # nothing until approved
    assert client.post("/api/creators/video", headers=h, json={"url": "https://x.com/v"}).status_code == 409

    row = client.get("/api/admin/overview", headers=admin).json()["creators"][0]
    assert row["tier"] == "Established" and row["suggested"]["starter"] == 50
    assert review(client, admin, "kim", "approve", 50).status_code == 200
    assert review(client, admin, "kim", "approve", 50).status_code == 409  # a double click doesn't grant twice
    assert me(client, h)["credits"]["topup"] == 50

    assert client.post("/api/creators/video", headers=h, json={"url": "https://www.tiktok.com/@kim/video/1"}).status_code == 200
    assert review(client, admin, "kim", "complete", 200).status_code == 200
    assert review(client, admin, "kim", "complete", 200).status_code == 409
    assert me(client, h)["credits"]["total"] == start + 250
    assert client.get("/api/creators/me", headers=h).json()["application"]["status"] == "completed"


def test_small_accounts_bad_forms_and_non_admins_are_refused(client):
    h = user(client, "lou")
    assert client.post("/api/creators/apply", headers=h, json={**FORM, "followers": 400}).status_code == 400
    assert client.post("/api/creators/apply", headers=h, json={**FORM, "agree": False}).status_code == 400
    assert client.post("/api/creators/apply", headers=h, json={**FORM, "channel_url": "not a link"}).status_code == 422
    assert db().get(CREATORS, "lou") is None
    assert client.post("/api/creators/apply", headers=h, json=FORM).status_code == 200
    assert review(client, h, "lou", "approve", 2000).status_code == 404  # only admins
    admin = user(client, "boss", settings.admin_emails[0])
    assert review(client, admin, "lou", "approve", 5000).status_code == 422  # over the per-step guard


def test_rejected_creators_wait_before_applying_again(client):
    h = user(client, "max")
    admin = user(client, "boss", settings.admin_emails[0])
    client.post("/api/creators/apply", headers=h, json=FORM)
    assert review(client, admin, "max", "reject").status_code == 200
    assert me(client, h)["credits"]["topup"] == 0
    assert client.post("/api/creators/apply", headers=h, json=FORM).status_code == 409
    db().update(CREATORS, "max", {"decided_at": "2020-01-01T00:00:00+00:00"})
    assert client.post("/api/creators/apply", headers=h, json=FORM).status_code == 200


def test_soft_delete_hides_from_creator_restore_brings_it_back(client):
    h = user(client, "nia")
    admin = user(client, "boss", settings.admin_emails[0])
    client.post("/api/creators/apply", headers=h, json=FORM)
    assert review(client, admin, "nia", "approve", 50).status_code == 200

    # delete soft-removes it: gone from the creator's view, in the Deleted group for the admin, nothing refunded
    assert review(client, admin, "nia", "delete").status_code == 200
    assert client.get("/api/creators/me", headers=h).json()["application"] is None
    row = client.get("/api/admin/overview", headers=admin).json()["creators"][0]
    assert row["status"] == "deleted" and row["prev_status"] == "approved"
    assert me(client, h)["credits"]["topup"] == 50  # the starter credits already granted stay put
    assert review(client, admin, "nia", "delete").status_code == 409  # not twice

    # restore puts it back exactly where it was
    assert review(client, admin, "nia", "restore").status_code == 200
    assert client.get("/api/creators/me", headers=h).json()["application"]["status"] == "approved"
    assert review(client, admin, "nia", "restore").status_code == 409  # only from deleted


def test_deleted_creator_can_apply_again_at_once(client):
    h = user(client, "omar")
    admin = user(client, "boss", settings.admin_emails[0])
    client.post("/api/creators/apply", headers=h, json=FORM)
    assert review(client, admin, "omar", "delete").status_code == 200
    # unlike a rejection (which waits 60 days), a deleted application doesn't block a fresh one
    assert client.post("/api/creators/apply", headers=h, json=FORM).status_code == 200
    assert client.get("/api/creators/me", headers=h).json()["application"]["status"] == "pending"


def test_program_is_public(client):
    p = client.get("/api/creators/program").json()
    assert p["min_followers"] == 1000 and [t["total"] for t in p["tiers"]] == [100, 250, 500]
