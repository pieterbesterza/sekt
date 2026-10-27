"""The Claude planner (SEKT's key, paid with credits), with a fake Anthropic client (no network)."""
from __future__ import annotations

import json
from types import SimpleNamespace

import anthropic
import httpx
import pytest

from app.ai import anthropic_planner as ap
from app.ai.types import PlannerRequest
from app.plan.schema import EditPlan


def fake_response(payload: dict, stop_reason: str = "end_turn"):
    return SimpleNamespace(
        model="claude-opus-5-5", stop_reason=stop_reason,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=json.dumps(payload))],
        usage=SimpleNamespace(input_tokens=1200, output_tokens=300, cache_read_input_tokens=8000,
                              cache_creation_input_tokens=0))


class FakeMessages:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc, self.calls = resp, exc, []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.exc:
            raise self.exc
        return self.resp


def planner_with(resp=None, exc=None, model="claude-opus-5-5"):
    p = ap.AnthropicPlanner("sk-ant-fake", model)
    msgs = FakeMessages(resp, exc)
    p.client = SimpleNamespace(messages=msgs, beta=SimpleNamespace(messages=msgs))
    return p, msgs


def req(index):
    return PlannerRequest(message="make it vertical with captions", plan=EditPlan(), index=index, version=0,
                          versions=[], tracks=[])


def test_parses_ops_and_tracks_usage(index):
    p, msgs = planner_with(fake_response({
        "reply": "Vertical with captions.",
        "ops": [{"op": "reframe", "args": json.dumps({"aspect": "9:16"})},
                {"op": "captions", "args": json.dumps({"enabled": True, "op": "ignored"})}],
        "action": None, "question": None}))
    res = p.plan(req(index))
    assert res.ops == [{"op": "reframe", "aspect": "9:16"}, {"op": "captions", "enabled": True}]
    assert res.reply == "Vertical with captions." and res.source == "claude"
    call = msgs.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["output_config"]["effort"] == "medium"
    assert call["fallbacks"] == "default" and "server-side-fallback-2026-07-01" in call["betas"]
    # footage index sits in the cached prefix, request after it
    blocks = call["messages"][0]["content"]
    assert blocks[0]["cache_control"] == {"type": "ephemeral"} and "FOOTAGE INDEX" in blocks[0]["text"]
    assert "make it vertical" in blocks[1]["text"]
    assert p.usage["cost_usd"] == pytest.approx((1200 * 4 + 300 * 20 + 8000 * 0.2) / 1e6)
    assert call["max_tokens"] == 8000  # a hard cap on what one edit can cost


def test_haiku_has_no_fallback_param(index):
    p, msgs = planner_with(fake_response({"reply": "ok", "ops": [], "action": None, "question": None}),
                           model="claude-haiku-5-5")
    p.plan(req(index))
    assert "fallbacks" not in msgs.calls[0]


def test_action_and_question_passthrough(index):
    p, _ = planner_with(fake_response({"reply": "", "ops": [], "question": None,
                                       "action": {"type": "export", "preset": "shorts", "version": None}}))
    assert p.plan(req(index)).action == {"type": "export", "preset": "shorts"}


def test_bad_args_json_is_a_validation_error(index):
    p, _ = planner_with(fake_response({"reply": "", "ops": [{"op": "reframe", "args": "{not json"}],
                                       "action": None, "question": None}))
    with pytest.raises(ValueError):
        p.plan(req(index))


def test_refusal_returns_polite_reply(index):
    p, _ = planner_with(fake_response({"reply": "x", "ops": [], "action": None, "question": None}, "refusal"))
    res = p.plan(req(index))
    assert res.ops == [] and "can't help" in res.reply


def test_bad_key_becomes_friendly_error(index):
    resp = httpx.Response(401, request=httpx.Request("POST", "https://api.anthropic.com/v1/messages"))
    p, _ = planner_with(exc=anthropic.AuthenticationError("bad key", response=resp, body=None))
    with pytest.raises(ap.PlannerUnavailable, match="rejected"):
        p.plan(req(index))
