"""Google Play Billing: purchases are verified with Google, applied once, tied to the buyer's account."""
from __future__ import annotations

import base64
import json

import pytest

from app.api import play
from app.config import settings
from app.store import CREDITS, SUBSCRIPTIONS, USERS, db
from tests.test_access import as_user, client  # noqa: F401 (fixture)


@pytest.fixture()
def google(monkeypatch):
    """A stand-in for the Play Developer API: tokens -> what Google would say, and the calls we made."""
    state = {"tokens": {}, "calls": []}

    def call(method, path):
        state["calls"].append((method, path))
        if method == "POST":
            return {}
        token = path.rsplit("/tokens/", 1)[1]
        return state["tokens"][token]
    monkeypatch.setattr(play, "_call", call)
    return state


def test_a_credit_pack_is_credited_once_and_consumed(client, google):  # noqa: F811
    h = as_user(client, "pia")
    acct = client.get("/api/billing/play", headers=h).json()["account_id"]
    google["tokens"]["tok-pack-1234567"] = {"purchaseState": 0, "consumptionState": 0, "orderId": "GPA.1",
                                            "obfuscatedExternalAccountId": acct}
    before = client.get("/api/wallet", headers=h).json()["credits"]["total"]
    for _ in range(2):  # the app retries; Google's notification comes too
        r = client.post("/api/billing/play/verify", headers=h, json={"product_id": "credits_m",
                                                                     "purchase_token": "tok-pack-1234567"})
        assert r.status_code == 200 and r.json()["status"] == "credited"
    after = client.get("/api/wallet", headers=h).json()["credits"]["total"]
    assert after - before == 150
    assert ("POST", "purchases/products/credits_m/tokens/tok-pack-1234567:consume") in google["calls"]


def test_someone_elses_purchase_is_refused(client, google):  # noqa: F811
    a, b = as_user(client, "ana"), as_user(client, "ben")
    acct_a = client.get("/api/billing/play", headers=a).json()["account_id"]
    client.get("/api/billing/play", headers=b)
    google["tokens"]["tok-of-ana-123456"] = {"purchaseState": 0, "consumptionState": 0,
                                             "obfuscatedExternalAccountId": acct_a}
    r = client.post("/api/billing/play/verify", headers=b, json={"product_id": "credits_s",
                                                                 "purchase_token": "tok-of-ana-123456"})
    assert r.status_code == 403


def test_subscription_sets_the_plan_and_renewals_follow_google(client, google, monkeypatch):  # noqa: F811
    h = as_user(client, "sam")
    acct = client.get("/api/billing/play", headers=h).json()["account_id"]
    sub = {"subscriptionState": "SUBSCRIPTION_STATE_ACTIVE", "acknowledgementState": "ACKNOWLEDGEMENT_STATE_PENDING",
           "latestOrderId": "GPA.9", "externalAccountIdentifiers": {"obfuscatedExternalAccountId": acct},
           "lineItems": [{"productId": "creator", "expiryTime": "2099-01-01T00:00:00Z",
                          "offerDetails": {"basePlanId": "monthly"}}]}
    google["tokens"]["tok-sub-12345678"] = sub
    r = client.post("/api/billing/play/verify", headers=h, json={"product_id": "creator",
                                                                 "purchase_token": "tok-sub-12345678"})
    assert r.json()["plan"] == "creator"
    assert db().get(USERS, "sam")["plan"] == "creator"
    assert ("POST", "purchases/subscriptions/creator/tokens/tok-sub-12345678:acknowledge") in google["calls"]
    # Google says it lapsed: the notification ends the plan
    monkeypatch.setattr(settings, "play_rtdn_key", "secret-key")
    sub.update(subscriptionState="SUBSCRIPTION_STATE_EXPIRED",
               lineItems=[{"productId": "creator", "expiryTime": "2020-01-01T00:00:00Z"}])
    msg = {"message": {"data": base64.b64encode(json.dumps({"packageName": settings.play_package,
           "subscriptionNotification": {"purchaseToken": "tok-sub-12345678", "notificationType": 13}}).encode()).decode()}}
    assert client.post("/api/billing/play/rtdn?key=wrong", json=msg).status_code == 403
    assert client.post("/api/billing/play/rtdn?key=secret-key", json=msg).status_code == 200
    assert client.get("/api/billing", headers=h).json()["plan"] == "free"


def test_a_refunded_pack_takes_its_credits_back(client, google, monkeypatch):  # noqa: F811
    h = as_user(client, "rae")
    acct = client.get("/api/billing/play", headers=h).json()["account_id"]
    google["tokens"]["tok-refund-12345"] = {"purchaseState": 0, "consumptionState": 1, "obfuscatedExternalAccountId": acct}
    client.post("/api/billing/play/verify", headers=h, json={"product_id": "credits_s", "purchase_token": "tok-refund-12345"})
    monkeypatch.setattr(settings, "play_rtdn_key", "k")
    msg = {"message": {"data": base64.b64encode(json.dumps(
        {"voidedPurchaseNotification": {"purchaseToken": "tok-refund-12345", "orderId": "GPA.2"}}).encode()).decode()}}
    client.post("/api/billing/play/rtdn?key=k", json=msg)
    deltas = [c["delta"] for c in db().query(CREDITS, uid="rae") if c.get("reason") in ("topup_purchase", "refund")]
    assert sorted(deltas) == [-50, 50]
    assert not db().query(SUBSCRIPTIONS, uid="rae")
