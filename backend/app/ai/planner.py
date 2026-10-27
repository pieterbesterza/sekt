"""Planner: prompt + current plan + footage index -> validated operations.

Providers sit behind the `Planner` protocol:
  - rules       : instant, offline fast path (ai/rules.py)
  - claude_cli  : `claude -p` on the developer's own subscription. DEV ONLY: not for serving other people.
  - (later) anthropic_api / vertex_gemini for the hosted product, after the owner approves the cost.
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
from typing import Any

from pydantic import ValidationError

from ..config import settings
from ..plan.ops import OpError, parse_ops
from .rules import try_rules
from .types import PlannerRequest, PlannerResult

log = logging.getLogger(__name__)

OPS_GUIDE = """
OPERATIONS (return only these; every field shown is optional unless marked *):
- assemble {target_seconds, strategy:"best"|"chronological", pace:"fast"|"medium"|"slow", asset_ids:[...]}
    Auto-picks the best moments across clips (sharp, steady, well-exposed, faces) and orders them.
    Use for "make a video from these", "best bits", "highlight reel". For talking-head clips it keeps sentences in order.
- set_segments {segments*:[{asset_id*, start*, end*, note}]}  Explicit cut list in SOURCE seconds. Use when the user
    asks for specific content ("keep only the part about X", "start with the sunset shot"). Use transcript/shot times.
- select_best {min_score}  drop weak/blurry/shaky/dark shots already in the edit.
- trim {segment*, start_delta, end_delta}  segment = id like "s3" or 1-based position. start_delta>0 cuts the start;
    end_delta<0 cuts the end (output seconds).
- cut_range {start*, end*} / keep_range {start*, end*}  OUTPUT timeline seconds.
- cut_source {asset_id*, start*, end*}  remove a source time range wherever it's used.
- cut_text {text*, asset_id, all}  remove words/sentences by quoting them from the transcript exactly.
- remove_fillers {enabled}   remove um/uh (persists for later edits).
- remove_silences {enabled, min_pause}  remove pauses longer than min_pause s (persists).
- reorder {order*:[segment refs]} | move {segment*, to_position*} | swap {a*, b*}
- replace {segment*, asset_id*, start*, end*} | insert {position*, asset_id*, start*, end*} | duplicate {segment*}
- delete {segments*:[refs]}
- reframe {aspect*:"16:9"|"9:16"|"1:1"|"4:5"|"source", mode:"subject"|"center"|"fit"}  subject follows faces;
    fit = whole frame on a blurred background.
- captions {enabled, style:"bold"|"clean"|"boxed"|"karaoke"|"minimal", color:"#RRGGBB", highlight:"#RRGGBB",
    size:"s"|"m"|"l"|"xl", position:"bottom"|"middle"|"top", uppercase}   (bold = TikTok-style word highlight)
- add_text {kind:"title"|"lower_third"|"end_card"|"card", text*, subtitle, at:"start"|"end"|seconds, duration}
- update_text {id*, text, subtitle, duration} | remove_text {id, kind}
- transition {type*:"cut"|"crossfade"|"dip_black"|"dip_white"|"slide"|"wipe"|"zoom", duration}
- music {track: track id | "asset:<audio asset id>" | "none", mood, volume (0-1.5, default .35), duck, beat_sync}
- speed {factor*, segment, start, end}  (0.5 = slow motion; start/end are OUTPUT seconds)
- audio {normalize, denoise, voice_boost, volume, segment, mute}
- color {preset:"none"|"natural"|"warm"|"cool"|"bw"|"film"|"punchy"|"golden"|"moody", brightness(-.5..+.5),
    contrast(.5-2), saturation(0-3), warmth(-1..1), relative}  relative:true adds to current values (a bit warmer).
- stabilize {enabled}
- length {seconds*}  fit the whole edit to this duration (trims/drops weakest material automatically).

ACTIONS (instead of or after ops): {"type":"undo"} {"type":"redo"} {"type":"revert","version":N}
  {"type":"export","preset":"youtube"|"shorts"|"tiktok"|"reels"|"square"|"portrait"}
"""

SYSTEM = f"""You are the editing brain of an AI video editor. Users describe edits in plain words; you translate
them into a short list of operations on an edit plan. You never write code or commands.
{OPS_GUIDE}
RULES
- Several requests in one message become several ops, in order. Ops apply to the CURRENT plan.
- If the plan has no segments yet, the app automatically starts from every clip in full. Only use assemble when
  the user asks for a selection (a length, "best bits", highlights, a montage); cleanup-only requests ("remove the
  ums", "make it vertical", "add captions") must NOT assemble, so nothing the user didn't ask to cut is lost.
- "shorter"/"longer" without a number: pick a sensible length (about 25-35% change) with `length`.
- "under N seconds" means length a little under N (e.g. N-2).
- For talking-head footage, content choices must use the transcript times; keep whole sentences.
- If the user selected a clip (scope_asset), apply the request to that clip only.
- Titles: if the user didn't give the words and the footage doesn't make them obvious, ask.
- Ask a question ONLY when you truly can't proceed sensibly; give 2-4 short clickable options. Otherwise act.
- "reply": one or two friendly sentences saying what you did (no markdown, no lists). Don't repeat numbers the app
  will show anyway.
- Never invent asset ids, segment ids or text ids: use only the ids given.
"""

RESULT_SCHEMA = {
    "type": "object",
    "properties": {
        "reply": {"type": "string"},
        "ops": {"type": "array", "items": {"type": "object", "properties": {"op": {"type": "string"}},
                                           "required": ["op"]}},
        "action": {"type": ["object", "null"]},
        "question": {"type": ["object", "null"], "properties": {
            "text": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}},
    },
    "required": ["reply", "ops"],
}


def compact_context(req: PlannerRequest) -> dict[str, Any]:
    idx = req.index
    assets = []
    budget_sentences = 220
    for a in sorted(idx.assets.values(), key=lambda x: x.position):
        item: dict[str, Any] = {"asset_id": a.asset_id, "name": a.name, "kind": a.kind, "duration": round(a.duration, 1),
                                "size": f"{a.width}x{a.height}", "flags": a.flags}
        if a.kind == "audio":
            item["bpm"] = a.bpm
        if a.kind == "video":
            shots = a.shots
            if len(shots) > 30:  # keep the best + spread
                shots = sorted(sorted(shots, key=lambda s: -s.score)[:30], key=lambda s: s.start)
            item["shots"] = [[round(s.start, 1), round(s.end, 1), round(s.score, 2), ",".join(s.flags)
                              + (",faces" if s.faces > 0.4 else "") + (",action" if s.motion > 0.5 else "")]
                             for s in shots]
        if a.sentences:
            sents = a.sentences[:budget_sentences]
            budget_sentences -= len(sents)
            item["transcript"] = [[round(s.s, 2), round(s.e, 2), s.text] for s in sents]
            if len(a.sentences) > len(sents):
                item["transcript_truncated"] = True
        assets.append(item)
    p = req.plan
    timeline = [{"id": s.id, "pos": i + 1, "asset_id": s.asset_id,
                 "clip": idx.assets[s.asset_id].name if s.asset_id in idx.assets else "?",
                 "src": [round(s.start, 2), round(s.end, 2)], "out_start": round(t0, 2), "dur": round(s.duration, 2),
                 **({"speed": s.speed} if s.speed != 1 else {}), **({"muted": True} if s.muted else {})}
                for i, (s, t0) in enumerate(p.timeline())]
    settings_view = p.model_dump(exclude={"segments", "next_id", "schema_version"})
    return {
        "request": req.message,
        "scope_asset": req.scope_asset,
        "current_version": req.version,
        "versions": req.versions[-8:],
        "plan": {"total_duration": round(p.total_duration(), 2), "segments": timeline, **settings_view},
        "footage": assets,
        "music_library": [{"id": t["id"], "title": t["title"], "moods": t.get("moods", []), "bpm": t.get("bpm")}
                          for t in req.tracks],
        "recent_chat": req.history[-6:],
        "shot_format": "[start, end, score 0-1, flags]",
    }


class ClaudeCLIPlanner:
    """Uses the local `claude` CLI (the developer's subscription). Development only."""
    name = "claude_cli"

    def __init__(self, model: str | None = None, timeout: int = 150) -> None:
        self.model = model or settings.planner_model
        self.timeout = timeout

    def _call(self, prompt: str) -> dict:
        cmd = ["claude", "-p", "--output-format", "json", "--tools", "", "--no-session-persistence", "--safe-mode",
               "--model", self.model, "--system-prompt", SYSTEM, "--json-schema", json.dumps(RESULT_SCHEMA)]
        r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=self.timeout,
                           cwd=str(settings.data_dir), check=False)
        if r.returncode != 0 and not r.stdout:
            raise RuntimeError(f"planner failed: {r.stderr.strip()[:300]}")
        out = json.loads(r.stdout)
        if out.get("is_error"):
            raise RuntimeError(f"planner error: {str(out.get('result'))[:300]}")
        data = out.get("structured_output")
        if data is None:
            data = json.loads(out.get("result") or "{}")
        return data

    def plan(self, req: PlannerRequest) -> PlannerResult:
        ctx = compact_context(req)
        prompt = "CONTEXT (JSON):\n" + json.dumps(ctx, separators=(",", ":"))
        if req.error:
            prompt += f"\n\nYour previous answer was invalid: {req.error}\nReturn corrected JSON."
        data = self._call(prompt)
        return PlannerResult(reply=str(data.get("reply", ""))[:600], ops=list(data.get("ops") or []),
                             action=data.get("action") or None, question=data.get("question") or None)


class NoPlannerError(Exception):
    """No AI planner is available (no credits, AI paused, or AI not configured)."""


def plan_request(req: PlannerRequest, validate, planner=None) -> PlannerResult:
    """Fast path first; else the LLM with one retry on invalid output. `validate(result)` raises on bad ops.

    `planner` is the user's provider (AnthropicPlanner with their key, or the local CLI in development). Token usage
    from every attempt is summed into result.usage."""
    t0 = time.monotonic()
    fast = try_rules(req.message, len(req.plan.segments))
    if fast is not None:
        try:
            validate(fast)
            fast.seconds = round(time.monotonic() - t0, 3)
            return fast
        except (ValidationError, OpError, KeyError, ValueError) as e:
            log.info("rules result invalid (%s); falling back to LLM", e)
    if planner is None:
        raise NoPlannerError()
    last_err = None
    usage: dict = {}
    for attempt in range(2):
        if attempt:
            req.error = last_err
        res = planner.plan(req)
        for k, v in (getattr(planner, "usage", None) or {}).items():
            usage[k] = (usage.get(k, 0) + v) if isinstance(v, (int, float)) else v
        res.usage = usage
        try:
            if res.question:
                res.ops = []
            validate(res)
            res.seconds = round(time.monotonic() - t0, 2)
            return res
        except (ValidationError, OpError, KeyError, ValueError) as e:
            last_err = _short_error(e)
            log.warning("planner output invalid (attempt %d): %s | ops=%s", attempt + 1, last_err, res.ops)
    raise OpError(f"I couldn't turn that into a valid edit ({last_err}). Try rephrasing, or be more specific.")


def _short_error(e: Exception) -> str:
    if isinstance(e, ValidationError):
        errs = e.errors()[:3]
        return "; ".join(f"{'.'.join(str(x) for x in er['loc'])}: {er['msg']}" for er in errs)
    return str(e)[:300]

