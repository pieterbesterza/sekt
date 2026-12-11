from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
import sys
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.mkdtemp(prefix="m007-test-")
os.environ["SEKT_DATA"] = _tmp
os.environ["SEKT_PLANNER"] = "rules"
os.environ["SEKT_AUTH"] = "test"
os.environ["SEKT_BACKEND"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import dodo  # noqa: E402
from app.config import settings  # noqa: E402
from app.plan.footage import AssetIndex, FootageIndex, Sentence, Shot, Word  # noqa: E402


def _words(text: str, start: float, gap: float = 0.05, dur: float = 0.3) -> list[Word]:
    out, t = [], start
    for w in text.split():
        out.append(Word(w=w, s=round(t, 3), e=round(t + dur, 3)))
        t += dur + gap
    return out


@pytest.fixture
def index() -> FootageIndex:
    """Three montage clips + one talking head with fillers and a long pause."""
    fi = FootageIndex()
    for i, (dur, score_offset) in enumerate([(12.0, 0.0), (8.0, 0.2), (15.0, -0.1)]):
        shots = []
        t = 0.0
        k = 0
        while t < dur:
            e = min(dur, t + 4.0)
            shots.append(Shot(start=t, end=e, sharpness=100 + k * 10, brightness=0.5, motion=0.3,
                              score=max(0.05, min(0.95, 0.5 + score_offset + (0.1 if k % 2 else -0.1))),
                              faces=0.6 if i == 1 else 0.0, face_x=0.7 if i == 1 else None,
                              face_y=0.4 if i == 1 else None))
            t, k = e, k + 1
        aid = f"clip{i + 1}"
        fi.assets[aid] = AssetIndex(asset_id=aid, name=f"clip{i + 1}.mp4", position=i, duration=dur, width=1920,
                                    height=1080, fps=30, has_audio=True, shots=shots)
    words = _words("Hello everyone um welcome to the show", 0.5)
    words += _words("today we talk about uh gardening", 6.0)  # pause of ~3s before this
    words += _words("let me start again", 9.0)
    words += _words("tomatoes need sun and water", 11.0)
    sentences = [Sentence(s=0.5, e=3.0, text="Hello everyone um welcome to the show"),
                 Sentence(s=6.0, e=8.0, text="today we talk about uh gardening"),
                 Sentence(s=9.0, e=10.4, text="let me start again"),
                 Sentence(s=11.0, e=12.8, text="tomatoes need sun and water")]
    fi.assets["talk"] = AssetIndex(asset_id="talk", name="talk.mp4", position=3, duration=14.0, width=1920,
                                   height=1080, fps=30, has_audio=True, words=words, sentences=sentences,
                                   speech_ratio=0.7, shots=[Shot(start=0, end=14.0, score=0.7, faces=0.9,
                                                                 face_x=0.45, face_y=0.35)])
    return fi


def pytest_configure(config):
    config.addinivalue_line("markers", "outline_default: keep the app's own outline-first default (ai/outline.py)")


@pytest.fixture(autouse=True)
def _outline_only_when_asked(request, monkeypatch):
    """Tests written before story-first planning expect the first AI edit to edit; they get an outline only when the
    request asks for one. Tests of the default itself are marked outline_default."""
    if request.node.get_closest_marker("outline_default"):
        return
    import app.api.editor as editor
    monkeypatch.setattr(editor, "outline_wanted", lambda explicit, **_kw: bool(explicit))


# ---- Dodo Payments, faked (tests/test_billing.py)

PRICES = {"creator:month": 1500, "creator:year": 14400, "pro:month": 2900, "pro:year": 28800,
          "pack:s": 500, "pack:m": 1200, "pack:l": 2900}
WEBHOOK_SECRET = "whsec_" + "dGVzdC1zZWNyZXQtZm9yLXNla3QtZG9kby10ZXN0cw=="


def pid(key: str) -> str:
    return "pdt_" + key.replace(":", "_")


def product(key: str) -> dict:
    return {"product_id": pid(key), "name": f"SEKT {key}", "metadata": {"sekt": key}, "price": PRICES[key],
            "is_recurring": not key.startswith("pack:")}


def zulu(days: float = 0) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class FakeDodo:
    """Dodo's API as SEKT uses it: records every call, keeps subscriptions, can be told to fail."""

    def __init__(self):
        self.checkouts: list[dict] = []
        self.subs: dict[str, dict] = {}
        self.cancelled: list[str] = []
        self.changed: list[tuple[str, str]] = []
        self.refunds: list[str] = []
        self.down = False
        self.card_declined = False

    def _check(self):
        if self.down:
            raise dodo.DodoError("Couldn't reach the payment provider.")

    def list_products(self):
        return [product(k) for k in PRICES]

    def create_checkout(self, product_id, customer, metadata, return_url):
        self._check()
        c = {"session_id": f"cks_{len(self.checkouts) + 1}", "product_id": product_id, "customer": customer,
             "metadata": {k: str(v) for k, v in metadata.items()}, "return_url": return_url}
        c["checkout_url"] = f"https://test.checkout.dodopayments.com/session/{c['session_id']}"
        self.checkouts.append(c)
        return {"session_id": c["session_id"], "checkout_url": c["checkout_url"]}

    def subscription(self, sub_id):
        self._check()
        return dict(self.subs[sub_id])

    def cancel_subscription(self, sub_id):
        self._check()
        self.cancelled.append(sub_id)
        if sub_id in self.subs:
            self.subs[sub_id]["cancel_at_next_billing_date"] = True
        return {}

    def change_subscription(self, sub_id, product_id):
        self._check()
        if self.card_declined:
            e = dodo.DodoError("declined")
            e.status = 422  # type: ignore[attr-defined]
            raise e
        self.changed.append((sub_id, product_id))
        self.subs[sub_id].update(product_id=product_id, next_billing_date=zulu(30))
        return dict(self.subs[sub_id])

    def refund(self, payment_id, reason):
        self._check()
        self.refunds.append(payment_id)
        return {"refund_id": "ref_1"}

    def portal_url(self, customer_id, return_url=""):
        self._check()
        return f"https://test.customer.dodopayments.com/session/{customer_id}"


@pytest.fixture
def fake(monkeypatch):
    f = FakeDodo()
    monkeypatch.setattr(settings, "pay_mode", "sandbox")
    monkeypatch.setattr(settings, "dodo_api_key", "dodo_test_key")
    monkeypatch.setattr(settings, "dodo_webhook_secret", WEBHOOK_SECRET)
    monkeypatch.setattr(dodo, "_products", {"at": 0.0, "by_key": {}, "by_id": {}})
    for name in ("list_products", "create_checkout", "subscription", "cancel_subscription", "change_subscription",
                 "refund", "portal_url"):
        monkeypatch.setattr(dodo, name, getattr(f, name))
    return f
