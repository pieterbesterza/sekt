"""Regression tests for the Google sign-in outage of 2026-10-27: a data file was left out of the deployed image, so
/api/me failed with 500 right after sign-in and people were bounced back to the sign-in page."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import credits
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import SqliteStore

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "anthropic_key", "sk-ant-test")
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def signed_up(c: TestClient, uid: str) -> dict:
    h = {"Authorization": f"Bearer test:{uid}:{uid}@example.com"}
    assert c.get("/api/me", headers=h).status_code == 200
    r = c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                                 "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    assert r.status_code == 200, r.text
    return h


@pytest.mark.skipif(not shutil.which("gcloud"), reason="needs the gcloud CLI")
def test_deploy_upload_contains_every_app_file():
    """What Cloud Build receives (.gcloudignore applied) must include every file the backend ships with."""
    uploaded = set(subprocess.run(["gcloud", "meta", "list-files-for-upload", "."], cwd=ROOT, capture_output=True,
                                  text=True, check=True).stdout.split())
    shipped = subprocess.run(["git", "ls-files", "backend/app", "assets"], cwd=ROOT, capture_output=True,
                             text=True, check=True).stdout.split()
    missing = [f for f in shipped if f not in uploaded and not f.endswith(".md")]
    assert not missing, f"left out of the deploy: {missing}"
    assert not any(f.startswith((".private/", "data/", "samples/")) for f in uploaded)  # secrets and footage stay home


def test_sign_in_survives_a_missing_data_file(client, monkeypatch):
    monkeypatch.setattr(credits, "DISPOSABLE_LIST", Path("/nonexistent/disposable_domains.txt"))
    credits._disposable.cache_clear()
    try:
        h = signed_up(client, "gone")
        assert client.get("/api/me", headers=h).json()["user"]["credits"]["total"] == settings.signup_credits
        assert client.get("/api/health").status_code == 500  # but the health check reports it
    finally:
        credits._disposable.cache_clear()


def test_sign_in_survives_a_credits_failure(client, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("database hiccup")
    monkeypatch.setattr(credits, "balance", boom)
    h = signed_up(client, "oops")
    r = client.get("/api/me", headers=h)
    assert r.status_code == 200 and r.json()["user"]["consent_ok"] and r.json()["user"]["credits"] is None


def test_health_is_ok_when_all_files_are_present(client):
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["missing_files"] == []
