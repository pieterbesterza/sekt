"""Planner on the Claude API: SEKT's own key (paid for with credits) or, when enabled, a user's own key.

- Structured output (output_config.format json_schema) so the reply is always parseable JSON. Operation arguments
  travel as a JSON *string* per op, since strict schemas can't describe open-ended objects; pydantic validates them.
- The big, stable context (system prompt + footage index) sits in a cached prefix; the plan and the request
  come after it, so follow-up prompts on the same footage read the footage from cache.
- Refusal fallbacks are enabled so a safety decline is retried on a fallback model where appropriate.
"""
from __future__ import annotations

import json
import logging

import anthropic

from .planner import SYSTEM, compact_context
from .types import PlannerRequest, PlannerResult

log = logging.getLogger(__name__)

MODELS = {
    # id: (label, input $/MTok, output $/MTok, cache-read $/MTok) - Anthropic list prices, cached 2026-10-06
    "claude-opus-5-5": ("Opus 5.5 · best", 4.00, 20.00, 0.20),
    "claude-sonnet-5-5": ("Sonnet 5.5 · balanced", 2.00, 10.00, 0.20),
    "claude-haiku-5-5": ("Haiku 5.5 · cheapest", 0.10, 0.50, 0.01),
}
FALLBACK_MODELS = {"claude-opus-5-5", "claude-sonnet-5-5"}

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "ops": {"type": "array", "items": {
            "type": "object",
            "properties": {"op": {"type": "string"},
                           "args": {"type": "string", "description": "JSON object with the op's arguments"}},
            "required": ["op", "args"], "additionalProperties": False}},
        "action": {"anyOf": [{"type": "null"}, {
            "type": "object",
            "properties": {"type": {"type": "string", "enum": ["undo", "redo", "revert", "export"]},
                           "version": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
                           "preset": {"anyOf": [{"type": "string"}, {"type": "null"}]}},
            "required": ["type", "version", "preset"], "additionalProperties": False}]},
        "question": {"anyOf": [{"type": "null"}, {
            "type": "object",
            "properties": {"text": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}},
            "required": ["text", "options"], "additionalProperties": False}]},
    },
    "required": ["reply", "ops", "action", "question"],
    "additionalProperties": False,
}

FORMAT_NOTE = ("\nOUTPUT FORMAT: each op is {\"op\": <name>, \"args\": <a JSON-encoded object of that op's fields, "
               "without the op name>}. Example: {\"op\": \"reframe\", \"args\": \"{\\\"aspect\\\": \\\"9:16\\\"}\"}. "
               "Use null for action/question when not needed.")


class PlannerKeyError(Exception):
    """The user's key is missing/invalid/out of credit: show them a clear message."""


def estimate_cost(model: str, usage: dict) -> float:
    _label, p_in, p_out, p_cache = MODELS.get(model, MODELS["claude-opus-5-5"])
    cache_write = usage.get("cache_creation_input_tokens", 0) * p_in * 1.25
    return round((usage.get("input_tokens", 0) * p_in + usage.get("output_tokens", 0) * p_out
                  + usage.get("cache_read_input_tokens", 0) * p_cache + cache_write) / 1e6, 5)


def validate_key(api_key: str) -> None:
    """Cheap check that a key works (lists models; no tokens are spent)."""
    try:
        anthropic.Anthropic(api_key=api_key, max_retries=1, timeout=20).models.list(limit=1)
    except anthropic.AuthenticationError as e:
        raise PlannerKeyError("Anthropic rejected that key. Check you copied the whole key (it starts with "
                              "sk-ant-).") from e
    except anthropic.PermissionDeniedError as e:
        raise PlannerKeyError("That key doesn't have permission to use the API.") from e
    except anthropic.APIConnectionError as e:
        raise PlannerKeyError("Couldn't reach Anthropic to check the key. Try again in a moment.") from e


class AnthropicPlanner:
    name = "anthropic"

    def __init__(self, api_key: str, model: str, effort: str = "medium", max_tokens: int = 16000,
                 billed_to: str = "user") -> None:
        self.client = anthropic.Anthropic(api_key=api_key, max_retries=2, timeout=110)
        self.max_tokens = max_tokens
        self.billed_to = billed_to  # "sekt" when it runs on SEKT's key and is paid for with credits
        self.model = model if model in MODELS else "claude-opus-5-5"
        self.effort = effort if effort in ("low", "medium", "high") else "medium"
        self.usage: dict = {}

    def plan(self, req: PlannerRequest) -> PlannerResult:
        ctx = compact_context(req)
        footage = ctx.pop("footage")
        music_lib = ctx.pop("music_library")
        stable = json.dumps({"footage": footage, "music_library": music_lib,
                             "shot_format": ctx.pop("shot_format")}, separators=(",", ":"))
        request = "CURRENT STATE AND REQUEST (JSON):\n" + json.dumps(ctx, separators=(",", ":"))
        if req.error:
            request += f"\n\nYour previous answer was invalid: {req.error}\nReturn corrected JSON."
        kwargs: dict = dict(
            model=self.model, max_tokens=self.max_tokens,
            system=[{"type": "text", "text": SYSTEM + FORMAT_NOTE}],
            messages=[{"role": "user", "content": [
                {"type": "text", "text": "FOOTAGE INDEX (JSON):\n" + stable, "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": request},
            ]}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": RESULT_SCHEMA}},
        )
        try:
            if self.model in FALLBACK_MODELS:
                resp = self.client.beta.messages.create(betas=["server-side-fallback-2026-07-01"],
                                                        fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except anthropic.AuthenticationError as e:
            raise PlannerKeyError("Your Anthropic API key was rejected. Update it in Settings.") from e
        except anthropic.PermissionDeniedError as e:
            raise PlannerKeyError("Your Anthropic key isn't allowed to use this model. Pick another model in "
                                  "Settings.") from e
        except anthropic.RateLimitError as e:
            raise PlannerKeyError("Anthropic says your key is rate-limited or out of credit. Check your Anthropic "
                                  "console, then try again.") from e
        except anthropic.BadRequestError as e:
            msg = str(getattr(e, "message", e))
            if "credit" in msg.lower() or "billing" in msg.lower():
                raise PlannerKeyError("Your Anthropic account is out of credit. Top up in the Anthropic console.") \
                    from e
            raise
        u = resp.usage
        self.usage = {"model": getattr(resp, "model", self.model),
                      "input_tokens": u.input_tokens or 0, "output_tokens": u.output_tokens or 0,
                      "cache_read_input_tokens": getattr(u, "cache_read_input_tokens", 0) or 0,
                      "cache_creation_input_tokens": getattr(u, "cache_creation_input_tokens", 0) or 0}
        self.usage["cost_usd"] = estimate_cost(self.model, self.usage)
        if resp.stop_reason == "refusal":
            return PlannerResult(reply="I can't help with that request.", source="claude")
        text = next((b.text for b in resp.content if b.type == "text"), "{}")
        data = json.loads(text)
        ops = []
        for item in data.get("ops") or []:
            try:
                args = json.loads(item.get("args") or "{}")
            except json.JSONDecodeError as e:
                raise ValueError(f"op {item.get('op')}: args were not valid JSON") from e
            if not isinstance(args, dict):
                raise ValueError(f"op {item.get('op')}: args must be a JSON object")
            args.pop("op", None)
            ops.append({"op": item.get("op"), **args})
        action = data.get("action")
        if action:
            action = {k: v for k, v in action.items() if v is not None}
        return PlannerResult(reply=str(data.get("reply", ""))[:600], ops=ops, action=action or None,
                             question=data.get("question") or None, source="claude")
