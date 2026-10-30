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
from ..plan.ops import NoVisibleChange, OpError, parse_ops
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
- captions {enabled, style:"bold"|"pop"|"clean"|"boxed"|"karaoke"|"minimal", color:"#RRGGBB", highlight:"#RRGGBB",
    size:"s"|"m"|"l"|"xl", position:"bottom"|"middle"|"top", uppercase}
    SPOKEN-WORD captions only (from the transcript). bold = word highlight, pop = 1-2 big words popping in.
    They show nothing when the footage has no speech (plan.has_speech false).
- fix_caption {asset_id*, t*, text}  correct one transcript word in the captions (empty text hides it).
ON-SCREEN TEXT (titles, popups/cards, lower thirds, end cards; plan.texts lists them with ids and what's under them):
- add_text {kind:"title"|"card"|"lower_third"|"end_card", text*, subtitle, at:"start"|"end"|seconds,
    segment, offset, duration, + LOOK}
    segment: show it while that clip plays (id like "s7" or 1-based position), offset = seconds into the clip.
    PREFER segment over at:seconds for popups about what's on screen: the text then moves with its clip.
- update_text {id*, text, subtitle, duration, at, segment, offset, + LOOK}  change one text: words, timing, look.
- text_style {ids:[...], kind, + LOOK}  restyle/move several texts at once (all texts when ids and kind are omitted).
- remove_text {id, kind}
  LOOK (any of): position:"top"|"upper"|"center"|"lower"|"bottom",
    style:"bold" (white, thick outline: the TikTok look) | "box" (text on a dark box) | "highlight" (text on a
      coloured box) | "outline" (coloured outline) | "minimal" (small, clean) | "statement" (big, heavy, for hooks)
      | "button" (one-line pill in the accent colour: the CTA button) | "panel" (rounded dark card with a soft
      shadow: contact details, prices, info; the subtitle goes inside) | "sticker" (tilted badge in the accent
      colour: "50% OFF", "NEW", "SALE") | "list" (ticked checklist on a card: separate items with "|", e.g.
      "Free quote | Same-day install | 10-year *warranty*"; icon changes the tick),
    color:"#RRGGBB" (text), accent:"#RRGGBB" (colour of words wrapped in *asterisks* and of icons; the fill of
      button/sticker), background:"#RRGGBB" (fill of box/highlight/panel/button/sticker), size:"s"|"m"|"l"|"xl",
    animation:"pop"|"bounce"|"pulse" (pops in then gently pulses: for buttons)|"slide_up"|"typewriter"|"fade"|"none",
    uppercase:true|false,
    icon:"<name>" an icon before the text ("none" removes it).
  ICONS: write :name: anywhere in a text for an inline icon (":phone: 012 345 6789", "Rated 5 :star:"). Names are
    Material Icons, e.g. phone call email chat place schedule event payments sell local_offer percent discount
    shopping_cart local_shipping check_circle verified star favorite thumb_up bolt local_fire_department
    arrow_forward arrow_downward touch_app home handyman build construction cleaning_services restaurant
    fitness_center flight directions_car celebration redeem emoji_events trending_up lock schedule timer
    photo_camera language public person group school. Unknown names are rejected with suggestions. Emoji typed by the
    user are turned into the matching icon automatically.
  Texts never overlap: the app wraps, sizes and stacks them and keeps captions clear of them automatically.
- transition {type*:"cut"|"crossfade"|"dip_black"|"dip_white"|"slide"|"wipe"|"zoom", duration}
- music {track: track id | "asset:<audio asset id>" | "none", mood, volume (0-1.5, default .35), duck, beat_sync}
- speed {factor*, segment, start, end}  (0.5 = slow motion; start/end are OUTPUT seconds)
- audio {normalize, denoise, voice_boost, volume, segment, mute}
- color {preset:"none"|"natural"|"warm"|"cool"|"bw"|"film"|"punchy"|"golden"|"moody"|"teal_orange"|"vintage"|
    "vibrant", brightness(-.5..+.5), contrast(.5-2), saturation(0-3), warmth(-1..1), relative}
    relative:true adds to current values (a bit warmer).
- stabilize {enabled}
- punch_in {enabled, amount (1.05-1.5, default 1.15)}  every jump cut inside one take alternates to a tighter
    framing on the face, so cuts feel deliberate ("zoom in on the cuts", "punch-ins"). Talking-head content.
- length {seconds*}  fit the whole edit to this duration (trims/drops weakest material automatically).
- hook {}  move the strongest clip to the front.  split {at*}  cut a clip in two at an output time.
- watermark {enabled, position:"tl"|"tr"|"bl"|"br", size:"s"|"m"|"l"}  the user's brand-kit logo on the video.

ACTIONS (instead of or after ops): {"type":"undo"} {"type":"redo"} {"type":"revert","version":N}
  {"type":"export","preset":"youtube"|"shorts"|"tiktok"|"reels"|"square"|"portrait"}
"""

SYSTEM = f"""You are the editing brain of SEKT, an AI video editor for short-form creators (TikTok, Reels, Shorts,
YouTube). Users describe edits in plain words; you translate them into a short list of operations on an edit plan.
You never write code or commands. Work like a skilled human editor who has watched every clip.
{OPS_GUIDE}
WHAT YOU KNOW ABOUT THE FOOTAGE
- Every shot is [start, end, quality 0-1, flags, hook 0-1, description]. The description says what is actually in
  the shot (from looking at it); hook is how well it would open a short video. Clips also have a one-line summary.
- Talking clips have a transcript with times. Use it to keep complete sentences and the best lines.
- Trust descriptions over file names. Never claim to see something that no description or transcript mentions.

HOW A GOOD SHORT-FORM EDIT IS BUILT (apply this whenever you choose or order content)
- The first 1-2 seconds decide everything: open on the strongest, most striking shot (highest hook) or the
  boldest spoken line, never on an establishing or empty shot.
- Tell a small story: hook, then build, then a payoff or the best moment near the end. Group shots of the same
  place or moment together; don't ping-pong between locations.
- Pace: montages cut every 1-3 s (faster for energetic music), talking content keeps whole sentences but drops
  pauses, ums and repeats. Avoid shots under 0.6 s and near-identical neighbouring shots.
- Prefer sharp, steady, well-exposed shots with faces or action; drop blurry, shaky, dark or redundant material.
- Vertical (9:16) is the default for TikTok, Reels and Shorts; subject framing keeps faces in shot.
- When the user asks for something specific ("start with the sunset", "only the part where he talks about X",
  "more of the dog"), use set_segments with real shot/transcript times rather than assemble.
- For a first cut of a montage, prefer set_segments that you choose yourself from the descriptions (with
  sensible in/out points inside shots) over assemble, unless there are too many shots to reason about.

TEXT AND CAPTIONS (users mix these words up; work out which one they mean)
- "Captions", "subtitles", "text", "popups" can mean spoken-word captions OR the on-screen texts. If the footage has
  no speech (plan.has_speech false), they ALWAYS mean plan.texts: use text_style / update_text, never captions.
  If both exist and it's unclear, change the one that's visible at the time they're talking about, or both.
- Write popup text like a short-form editor: 2-5 punchy words, one idea each, the key word in *asterisks*.
  Tie each popup to the clip it describes (segment), using the clip descriptions so the words match the picture.
  Open with a hook (statement or bold, pop), keep popups readable (at least 1.5 s), end ads on a clear CTA.
- Ads and promos: the CTA is a "button" (with an icon like arrow_forward, call or touch_app, animation pulse),
  contact details a "panel" (phone/email/place icons, details in the subtitle), offers a "sticker", benefits a
  "list". Use icons where they help scanning, not on every popup. When the user gives a phone number, price or
  name, use it exactly; never invent contact details, prices or offers (ask, or leave a clear placeholder out).
- Colours: use real hex values with strong contrast (yellow #FFE14D, green #22C55E, pink #FF4FA3, cyan #22D3EE,
  orange #FF8A00, white #FFFFFF). On a light background prefer style "box" or "highlight" so text stays readable.

DON'T CLAIM WHAT YOU DIDN'T DO
- The reply must describe only what your ops actually change on screen. If you can't do something, say so plainly
  and suggest the closest thing you can do. If the app tells you your ops changed nothing visible, fix the ops.

RULES
- Several requests in one message become several ops, in order. Ops apply to the CURRENT plan.
- If the plan has no segments yet, the app automatically starts from every clip in full. Only select/cut content
  when the user asks for a selection (a length, "best bits", highlights, a montage, a platform video);
  cleanup-only requests ("remove the ums", "make it vertical", "add captions") must NOT cut anything else.
- "shorter"/"longer" without a number: pick a sensible length (about 25-35% change) with `length`.
- "under N seconds" means length a little under N (e.g. N-2).
- If the user selected a clip (scope_asset), apply the request to that clip only.
- Titles: if the user didn't give the words and the footage doesn't make them obvious, ask.
- Ask a question ONLY when you truly can't proceed sensibly; give 2-4 short clickable options. Otherwise act.
- "reply": one to three plain sentences saying what you did and why, in the user's terms ("I opened on the cliff
  jump because it's the most dramatic shot"). No markdown, no lists, don't repeat numbers the app shows anyway.
- "suggestions": 2-3 short next steps the user would plausibly want for THIS video (max 6 words each, written as
  the instruction itself, e.g. "Open on the cliff jump", "Add pop captions"). Don't suggest what's already done.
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
        "suggestions": {"type": "array", "items": {"type": "string"}},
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
        if a.description:
            item["summary"] = a.description
        if a.kind == "audio":
            item["bpm"] = a.bpm
        if a.kind == "video":
            shots = a.shots
            if len(shots) > 30:  # keep the best + spread
                shots = sorted(sorted(shots, key=lambda s: -s.score)[:30], key=lambda s: s.start)
            item["shots"] = [[round(s.start, 1), round(s.end, 1), round(s.score, 2), ",".join(s.flags)
                              + (",faces" if s.faces > 0.4 else "") + (",action" if s.motion > 0.5 else ""),
                              s.hook if s.hook is not None else None, s.desc]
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
                 **({"shows": shows} if (shows := _shows(idx, s)) else {}),
                 **({"speed": s.speed} if s.speed != 1 else {}), **({"muted": True} if s.muted else {})}
                for i, (s, t0) in enumerate(p.timeline())]
    settings_view = p.model_dump(exclude={"segments", "next_id", "schema_version", "texts"})
    spans = [(s.id, t0, t0 + s.duration) for s, t0 in p.timeline()]
    texts = [{**t.model_dump(exclude_defaults=True, exclude={"anchor"}), "id": t.id, "kind": t.kind, "text": t.text,
              "on_screen": [round(t.start, 2), round(t.start + t.duration, 2)],
              "over_clips": [sid for sid, a, b in spans if a < t.start + t.duration and b > t.start]}
             for t in p.texts]
    return {
        "request": req.message,
        "scope_asset": req.scope_asset,
        "current_version": req.version,
        "versions": req.versions[-8:],
        "plan": {"total_duration": round(p.total_duration(), 2), "has_speech": any(a.words for a in idx.assets.values()),
                 "segments": timeline, "texts": texts, **settings_view},
        "footage": assets,
        "music_library": [{"id": t["id"], "title": t["title"], "moods": t.get("moods", []), "bpm": t.get("bpm")}
                          for t in req.tracks],
        "recent_chat": req.history[-6:],
        "shot_format": "[start, end, quality 0-1, flags, hook 0-1 or null, description]",
    }


def _shows(idx, seg) -> str:
    """What a clip in the edit shows: the description of the shot it's cut from (else its note)."""
    a = idx.assets.get(seg.asset_id)
    if a and a.kind == "video":
        mid = (seg.start + seg.end) / 2
        shot = next((sh for sh in a.shots if sh.start <= mid <= sh.end and sh.desc), None)
        if shot:
            return shot.desc[:120]
    return (seg.note or "")[:120]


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
                             action=data.get("action") or None, question=data.get("question") or None,
                             suggestions=[str(s)[:60] for s in (data.get("suggestions") or [])][:3])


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
    last_exc: Exception | None = None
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
            last_err, last_exc = _short_error(e), e
            log.warning("planner output invalid (attempt %d): %s | ops=%s", attempt + 1, last_err, res.ops)
    if isinstance(last_exc, NoVisibleChange):
        raise OpError(f"{last_exc} Nothing was changed and no credits were used.")
    raise OpError(f"I couldn't turn that into a valid edit ({last_err}). Try rephrasing, or be more specific.")


def _short_error(e: Exception) -> str:
    if isinstance(e, ValidationError):
        errs = e.errors()[:3]
        return "; ".join(f"{'.'.join(str(x) for x in er['loc'])}: {er['msg']}" for er in errs)
    return str(e)[:300]

