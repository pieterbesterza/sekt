import json
from types import SimpleNamespace

from app.ai import vision


class FakeClient:
    def __init__(self, payload, stop="end_turn"):
        self.calls = []
        self.payload, self.stop = payload, stop
        self.messages = self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(stop_reason=self.stop, content=[SimpleNamespace(type="text", text=json.dumps(self.payload))],
                               usage=SimpleNamespace(input_tokens=900, output_tokens=200))


def fake_frames(monkeypatch):
    def frame(src, t, out):
        out.write_bytes(b"\xff\xd8jpeg")
        return True
    monkeypatch.setattr(vision, "_frame", frame)


def test_describes_each_shot(monkeypatch, tmp_path, index):
    fake_frames(monkeypatch)
    a = index.get("clip1")
    fake = FakeClient({"summary": "A day at the beach.", "shots": [
        {"n": 1, "desc": "Waves rolling onto an empty beach, wide", "hook": 0.4},
        {"n": 2, "desc": "Dog leaps for a frisbee, slow motion", "hook": 1.7}]})
    monkeypatch.setattr(vision.anthropic, "Anthropic", lambda **kw: fake)
    usage = vision.describe(a, tmp_path / "x.mp4", tmp_path, api_key="sk-ant-test")
    assert a.description == "A day at the beach."
    assert a.shots[0].desc.startswith("Waves") and a.shots[0].hook == 0.4
    assert a.shots[1].hook == 1.0  # clamped
    call = fake.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["output_config"]["format"]["type"] == "json_schema"
    images = [b for b in call["messages"][0]["content"] if b["type"] == "image"]
    assert len(images) == min(len(a.shots), vision.MAX_FRAMES)
    assert usage["input_tokens"] == 900 and usage["cost_usd"] > 0


def test_skips_without_a_key_or_on_errors(monkeypatch, tmp_path, index):
    a = index.get("clip1")
    assert vision.describe(a, tmp_path / "x.mp4", tmp_path, api_key="") == {}
    fake_frames(monkeypatch)
    monkeypatch.setattr(vision.anthropic, "Anthropic", lambda **kw: FakeClient({}, stop="refusal"))
    assert vision.describe(a, tmp_path / "x.mp4", tmp_path, api_key="sk-ant-test") == {}
    assert all(not sh.desc for sh in a.shots)
