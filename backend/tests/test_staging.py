"""The staging copy can never take real payments, and no test-upgrade route exists anywhere."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import SqliteStore


def _client(tmp_path, staging: bool, monkeypatch):
    monkeypatch.setattr(settings, "staging", staging)
    return TestClient(create_app(workers=False, store=SqliteStore(tmp_path / "t.db")))


def _user(c, uid="stg1"):
    h = {"Authorization": f"Bearer test:{uid}:{uid}@example.com"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    return h


@pytest.mark.parametrize("staging", [False, True])
def test_there_is_no_free_upgrade_route(tmp_path, monkeypatch, staging):
    with _client(tmp_path, staging, monkeypatch) as c:
        h = _user(c)
        for path in ("/api/staging/upgrade", "/api/staging/renew", "/api/staging/topup", "/api/staging/reset"):
            assert c.post(path, headers=h, json={"plan": "creator", "pack": "s"}).status_code == 404
    limiter.reset()


def test_staging_refuses_live_payments():
    from app.config import Settings
    with pytest.raises(RuntimeError):
        Settings(staging=True, pay_mode="live")
