"""AI credits: sign-up grant, spending order, charging only for real edits, plan allowances, top-ups, the daily budget."""
from __future__ import annotations

import hashlib
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from app import credits, payfast, services
from app.ai import anthropic_planner as ap
from app.ai.types import PlannerResult
from app.config import PRIVACY_VERSION, TERMS_VERSION, settings
from app.main import create_app
from app.security import limiter
from app.store import ASSETS, CREDITS, USAGE, USERS, SqliteStore, db, now_iso


@pytest.fixture
def client(tmp_path, monkeypatch, index):
    monkeypatch.setattr(settings, "anthropic_key", "sk-ant-test")
    monkeypatch.setattr(payfast, "source_ok", lambda ip: True)
    monkeypatch.setattr(payfast, "server_confirms", lambda pairs: True)
    monkeypatch.setattr(services, "project_index", lambda assets: index)
    monkeypatch.setattr(services, "beats_for", lambda pid, t: [])
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


class FakeAI:
    """Stands in for Claude: returns a fixed plan and token usage."""
    calls = 0
    result = {"ops": [{"op": "assemble", "target_seconds": 10}], "reply": "Done"}

    def __init__(self, key, model, effort="medium", max_tokens=16000, billed_to="user"):
        self.model, self.billed_to, self.max_tokens = model, billed_to, max_tokens
        self.usage = {"model": model, "input_tokens": 3500, "output_tokens": 2500, "cost_usd": 0.032}

    def plan(self, req):
        FakeAI.calls += 1
        return PlannerResult(source="claude", **FakeAI.result)


@pytest.fixture(autouse=True)
def fake_ai(monkeypatch):
    import app.api.editor as editor
    monkeypatch.setattr(editor, "AnthropicPlanner", FakeAI)
    FakeAI.calls = 0
    FakeAI.result = {"ops": [{"op": "assemble", "target_seconds": 10}], "reply": "Done"}


def user(c, uid, email=None, verified=True):
    h = {"Authorization": f"Bearer test:{uid}:{email or uid + '@example.com'}{'' if verified else ':unverified'}"}
    c.get("/api/me", headers=h)
    c.post("/api/consent", headers=h, json={"accept_terms": True, "accept_privacy": True,
                                            "terms_version": TERMS_VERSION, "privacy_version": PRIVACY_VERSION})
    return h


def project(c, h, uid, index):
    pid = c.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    for aid in index.assets:
        db().put(ASSETS, f"{pid}-{aid}", {"uid": uid, "project_id": pid, "filename": f"{aid}.mp4", "status": "ready",
                                          "kind": "video", "original_key": "x", "created_at": now_iso()})
    return pid


def me(c, h):
    return c.get("/api/me", headers=h).json()["user"]


def test_signup_grant_once_and_only_when_verified(client):
    h = user(client, "una", verified=False)
    assert db().get(USERS, "una").get("credits") is None or db().get(USERS, "una")["credits"].get("free", 0) == 0
    h = user(client, "vic")
    assert me(client, h)["credits"]["total"] == settings.signup_credits
    assert me(client, h)["credits"]["total"] == settings.signup_credits  # not granted twice
    assert len(db().query(CREDITS, uid="vic", reason="signup")) == 1


def test_ai_edit_costs_one_credit_and_instant_edits_are_free(client, index):
    h = user(client, "wes")
    pid = project(client, h, "wes", index)
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"}).json()
    d = r["messages"][-1]["data"]
    assert d["kind"] == "edit" and d["credits_used"] == 1 and d["credits_left"] == settings.signup_credits - 1
    assert "cost_usd" not in d  # users never see our token cost
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make it vertical"})  # rules, free
    assert me(client, h)["credits"]["total"] == settings.signup_credits - 1
    usage = db().query(USAGE, uid="wes")
    assert usage and all(u["billed_to"] == "sekt" for u in usage)


def test_questions_and_failed_edits_are_free(client, index):
    h = user(client, "xia")
    pid = project(client, h, "xia", index)
    FakeAI.result = {"question": {"text": "Which part?", "options": ["Start", "End"]}, "reply": "Which part?"}
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    FakeAI.result = {"ops": [{"op": "delete", "segments": [999]}], "reply": "x"}
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    assert FakeAI.calls >= 2
    assert me(client, h)["credits"]["total"] == settings.signup_credits


def test_opus_costs_two_and_running_out_stops_ai_without_calling_it(client, index):
    h = user(client, "yan")
    assert client.patch("/api/settings", headers=h, json={"model": "claude-haiku-5-5"}).status_code == 400
    client.patch("/api/settings", headers=h, json={"model": "claude-opus-5-5"})
    pid = project(client, h, "yan", index)
    for _ in range(2):
        client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    assert me(client, h)["credits"]["total"] == 1  # 5 - 2 - 2
    calls = FakeAI.calls
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"}).json()
    assert r["messages"][-1]["data"]["kind"] == "needs_credits" and FakeAI.calls == calls
    # instant edits still work with no credits
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "add captions"}).json()
    assert r["messages"][-1]["data"].get("kind") == "edit"


def test_spending_order_plan_then_free_then_topup(client):
    h = user(client, "zed")
    me(client, h)
    credits.add("zed", 10, "topup", "test")
    db().update(USERS, "zed", {"plan": "creator", "plan_until": "2999-01-01T00:00:00+00:00"})
    b = me(client, h)["credits"]
    assert (b["plan"], b["free"], b["topup"]) == (150, 5, 10)
    u = db().get(USERS, "zed") | {"id": "zed"}
    credits.spend(u, 152, project_id="p", model="claude-sonnet-5-5", version=1)
    b = me(client, h)["credits"]
    assert (b["plan"], b["free"], b["topup"]) == (0, 3, 10)
    with pytest.raises(credits.OutOfCredits):
        credits.spend(db().get(USERS, "zed") | {"id": "zed"}, 14, project_id="p", model="m", version=1)
    assert me(client, h)["credits"]["total"] == 13  # a failed spend changes nothing


def test_plan_allowance_refills_monthly_and_on_upgrade_and_ends_with_the_plan(client):
    h = user(client, "amy")
    db().update(USERS, "amy", {"plan": "creator", "plan_until": "2999-01-01T00:00:00+00:00"})
    assert me(client, h)["credits"]["plan"] == 150
    u = db().get(USERS, "amy") | {"id": "amy"}
    credits.spend(u, 100, project_id="p", model="m", version=1)
    assert me(client, h)["credits"]["plan"] == 50  # the plan allowance is spent first
    c = db().get(USERS, "amy")["credits"]
    db().update(USERS, "amy", {"credits": c | {"plan_refilled_at": "2020-01-01T00:00:00+00:00"}})
    assert me(client, h)["credits"]["plan"] == 150  # a month later: refilled, unused credits don't roll over
    db().update(USERS, "amy", {"plan": "pro"})
    assert me(client, h)["credits"]["plan"] == 300  # upgrade: bigger allowance straight away
    db().update(USERS, "amy", {"plan_until": "2020-01-01T00:00:00+00:00"})
    assert me(client, h)["credits"]["plan"] == 0


def test_daily_budget_pauses_ai_for_everyone(client, index, monkeypatch):
    h = user(client, "bea")
    pid = project(client, h, "bea", index)
    monkeypatch.setattr(settings, "ai_daily_budget_usd", 0.05)
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"})
    calls = FakeAI.calls
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make something beautiful"}).json()
    assert "short break" in r["messages"][-1]["text"] and FakeAI.calls == calls
    assert me(client, h)["credits"]["total"] == settings.signup_credits - 2


def test_topup_purchase_adds_credits_once(client):
    h = user(client, "boss", settings.admin_emails[0])
    assert client.post("/api/billing/topup", headers=user(client, "cal"), json={"pack": "s"}).status_code == 503
    r = client.post("/api/billing/topup", headers=h, json={"pack": "m"})
    assert r.status_code == 200
    f = r.json()["fields"]
    assert f["amount"] == "219.00" and "subscription_type" not in f
    oid = f["m_payment_id"]
    pairs = [("m_payment_id", oid), ("pf_payment_id", "777"), ("payment_status", "COMPLETE"),
             ("item_name", "SEKT 150 AI credits"), ("amount_gross", "219.00"), ("amount_fee", "-5.04"),
             ("amount_net", "213.96"), ("merchant_id", settings.payfast_merchant_id)]
    s = "&".join(f"{k}={payfast.enc(v)}" for k, v in pairs)
    sig = hashlib.md5((s + "&passphrase=" + payfast.enc(settings.payfast_passphrase)).encode()).hexdigest()
    body = urlencode(pairs + [("signature", sig)])
    hdr = {"Content-Type": "application/x-www-form-urlencoded"}
    before = me(client, h)["credits"]["total"]
    assert client.post("/api/billing/payfast/itn", content=body, headers=hdr).status_code == 200
    assert client.post("/api/billing/payfast/itn", content=body, headers=hdr).status_code == 200  # retry
    assert me(client, h)["credits"]["total"] == before + 150
    assert me(client, h)["credits"]["topup"] == 150
