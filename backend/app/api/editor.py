"""The editor: chat -> planner -> operations -> new plan version -> preview render. Versions, exports, jobs."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from typing import Literal

from pydantic import BaseModel, Field

from .. import credits, exports, jobs, music, samples, services, taste, tts
from ..plans import limits_for, plan_for
from ..ai import guard, vision
from ..ai.agent import AgentEnv, AgentPlanner, CliClient
from ..ai.anthropic_planner import AnthropicPlanner, PlannerUnavailable
from ..ai.outline import clean_beats
from ..ai.outline import wanted as outline_wanted
from ..ai.planner import SYSTEM, NoPlannerError, plan_request
from ..ai.rules import try_rules
from ..ai.types import PlannerRequest, PlannerResult
from ..config import settings
from ..plan.diff import fmt_t, summarize
from ..plan.lint import lint as lint_plan
from ..plan.ops import (Context, NoVisibleChange, OpError, apply_ops, captions_as_text_ops, no_visible_change,
                        parse_ops)
from ..plan.schema import EditPlan
from ..plan.suggest import suggestions
from ..render.live import live_layout
from ..plan.styles import STYLES, public_styles, style_ops
from ..plan.trends import TRENDS, picked_reference, public_trends
from ..security import client_ip, current_user, limiter
from ..store import EXPORTS, MESSAGES, PROJECTS, VERSIONS, db, new_id, now_iso
from ..storage import storage
from .common import (active_jobs, asset_out, check_job_limits, export_out, job_out, own_export, own_job, own_project,
                     record_usage, version_out)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["editor"])



class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    scope_asset_id: str | None = None
    playhead: float | None = Field(None, ge=0, le=86400)  # where the player is, seconds into the edit
    selected: str | None = Field(None, max_length=16)  # the clip picked on the timeline
    outline: bool | None = None  # story outline first: the composer's toggle; None lets the app decide (ai/outline.py)


class ExportIn(BaseModel):
    preset: str
    version: int | None = None
    # options (exports.py; checked against the plan here, not just hidden in the dialog)
    fps: int | None = Field(None, ge=24, le=60)  # None: keep the source frame rate up to the plan's cap
    hq: bool = False
    codec: Literal["h264", "hevc"] = "h264"
    resolution: Literal["hd", "4k"] = "hd"


NO_CREDITS_REPLY = ("You're out of AI credits. Top up or upgrade your plan to keep editing with AI. Simple commands "
                    "still work: “make it vertical”, “add captions”, “make it 30 seconds”, “undo”.")
PAUSED_REPLY = ("AI editing is taking a short break because of high demand. Simple commands and styles still work, "
                "and AI edits are back within a few hours. No credits were used.")
AI_DOWN_REPLY = ("AI editing isn't available right now. No credits were used. Simple commands and styles still work.")
NO_AI_REPLY = ("AI editing isn't switched on here. Simple commands work: “make it vertical”, “add captions”, “remove "
               "the ums”, “make it 30 seconds”, “warmer”, “undo”, “export for YouTube”.")


def planner_for(u: dict, ip: str = ""):
    """(planner, why_not): SEKT's key for the pool that pays (paid credits first, then sign-up credits)."""
    if settings.anthropic_key:
        credits.balance(u, ip, grant=bool(ip))  # sign-up credits need the client's IP (per-IP limit)
        fund = credits.funding(u)
        if fund is None:
            return None, "no_credits"
        pool, model = fund
        if credits.pool_paused(pool):
            log.warning("ai_pool_paused pool=%s", pool)  # counted by a log-based metric (alert)
            return None, "paused"
        planner = AgentPlanner(credits.key_for(pool), model)
        planner.pool = pool  # type: ignore[attr-defined]
        return planner, None
    if settings.planner == "claude_cli" and settings.backend == "local":
        return AgentPlanner("local-dev", "claude-sonnet-5-5", client=CliClient()), None  # the developer's own CLI
    return None, "no_planner"


def _queue_preview(u: dict, pid: str, number: int) -> dict | None:
    v = services.get_version(pid, number)
    if not v or not EditPlan.model_validate(v["plan"]).segments:
        return None
    h = services.plan_hash(v["plan"], "preview540")
    if v.get("preview_hash") == h and storage.exists(v.get("preview_key", "")):
        return None
    for j in active_jobs(project_id=pid):
        if j["kind"] != "preview":
            continue
        if j["payload"].get("version") == number:
            return j
        if j["status"] == "queued":  # a newer edit supersedes an older queued preview
            jobs.request_cancel(j)
    check_job_limits(u, "preview")
    return jobs.enqueue(uid=u["id"], project_id=pid, kind="preview", payload={"version": number},
                        message="Waiting to render preview")


def _queue_export(u: dict, p: dict, number: int, preset: str, options: dict | None = None) -> dict:
    if preset not in services.EXPORT_PRESETS:
        raise HTTPException(400, "Unknown export preset")
    v = services.get_version(p["id"], number)
    if not v or not EditPlan.model_validate(v["plan"]).segments:
        raise HTTPException(400, "Nothing to export yet. Describe your edit first.")
    plan = EditPlan.model_validate(v["plan"])
    lim = limits_for(u)
    opts = exports.normalize(options)
    why = exports.option_error(opts, lim, plan.total_duration())
    if why:
        raise HTTPException(403, why)
    why = services.export_too_slow(u, p["id"], plan, preset, opts)
    if why:
        raise HTTPException(400, why)
    check_job_limits(u, "export")
    e = db().put(EXPORTS, new_id(), {"uid": u["id"], "project_id": p["id"], "version": number, "preset": preset,
                                     "options": opts, "status": "queued", "created_at": now_iso(), "job_id": ""})
    job = jobs.enqueue(uid=u["id"], project_id=p["id"], kind="export", payload={"export_id": e["id"]},
                       message="Waiting to export", priority=lim.priority)
    db().update(EXPORTS, e["id"], {"job_id": job["id"]})
    db().update(PROJECTS, p["id"], {"export_count": p.get("export_count", 0) + 1, "updated_at": now_iso()})
    e["job_id"] = job["id"]
    return e


def _new_version(u: dict, p: dict, plan: EditPlan, prompt: str, summary: list[str], source: str = "manual") -> dict:
    number = max((v["number"] for v in services.project_versions(p["id"])), default=0) + 1
    v = db().put(VERSIONS, services.version_id(p["id"], number), {
        "uid": u["id"], "project_id": p["id"], "number": number, "parent": p.get("current_version", 0),
        "plan": plan.model_dump(), "prompt": prompt, "summary": summary, "preview_key": "", "preview_hash": "",
        "source": source, "created_at": now_iso()})
    p["current_version"] = number
    db().update(PROJECTS, p["id"], {"current_version": number, "version_count": number, "updated_at": now_iso()})
    prune_versions(u, p["id"], number)
    return v


def prune_versions(u: dict, pid: str, current: int) -> list[int]:
    """Free keeps the last N versions of a project (plans.py versions_kept). The oldest unstarred go first; the
    current version never goes. A pruned version's children hang off its parent, so undo still walks back."""
    keep = limits_for(u).versions_kept
    if keep is None:
        return []
    versions = services.project_versions(pid)
    extra = len(versions) - keep
    if extra <= 0:
        return []
    parent_of = {v["number"]: v.get("parent", 0) for v in versions}
    pool = [v for v in versions if v["number"] != current]
    order = [v for v in pool if not v.get("starred")] + [v for v in pool if v.get("starred")]
    gone: list[int] = []
    for v in order[:extra]:
        n = v["number"]
        up = parent_of.pop(n)
        for child, par in parent_of.items():
            if par == n:
                parent_of[child] = up
                db().update(VERSIONS, services.version_id(pid, child), {"parent": up})
        if v.get("preview_key"):
            try:
                storage.delete_prefix(v["preview_key"])
            except Exception:  # noqa: BLE001 - a leftover preview file isn't worth failing an edit over
                log.exception("couldn't delete a pruned preview")
        db().delete(VERSIONS, v["id"])
        gone.append(n)
    return gone


def _say(u: dict, pid: str, role: str, text: str, data: dict | None = None) -> dict:
    return db().put(MESSAGES, new_id(), {"uid": u["id"], "project_id": pid, "role": role, "text": text,
                                         "data": data or {}, "created_at": now_iso()})


def _trusted_text(u: dict, pid: str, message: str) -> str:
    """What the user themselves has told us: their messages in this project and their brand kit. Only this can put a
    link, email, phone number or handle on screen."""
    said = [m["text"] for m in db().query(MESSAGES, project_id=pid) if m.get("role") == "user"]
    return " ".join([message, *said[-60:], json.dumps(u.get("brand") or {}), str(u.get("email") or "")])


def _fence_tag(pid: str) -> str:
    """Secret and stable per project: footage can't guess it, and the cached prompt prefix stays valid."""
    return hmac.new(settings.app_secret.encode(), f"fence:{pid}".encode(), hashlib.sha256).hexdigest()[:16]


def _make_env(u: dict, pid: str, assets: list[dict], index, base: EditPlan, ctx_for, titles: dict, trusted: str,
              reference: dict | None) -> AgentEnv:
    """The agent's whole world: this project's draft and footage, nothing else."""
    cache: dict = {}

    def sources() -> dict:
        if "s" not in cache:
            cache["s"] = services.render_sources(assets, index, "preview")
        return cache["s"]

    def apply(ops: list[dict]) -> tuple[EditPlan, list[str]]:
        ctx = ctx_for()
        new = apply_ops(base, parse_ops(ops), ctx)
        if not new.segments:
            raise OpError("that edit would leave nothing in the video")
        bad = guard.untrusted_literals(base, new, trusted)
        if bad:
            raise OpError(f"{', '.join(bad[:3])} didn't come from the user. Links, emails, phones and handles need their "
                          "say-so: remove it, or ask them with a question.")
        return new, ctx.notes

    def is_vertical(plan: EditPlan) -> bool:
        return plan.output_aspect(next((a.aspect for a in index.assets.values()), 16 / 9)) < 1

    def stills(plan: EditPlan, times: list[float]) -> list[tuple[float, bytes]]:
        from ..render.stills import still_at
        out = []
        with tempfile.TemporaryDirectory(prefix="sekt-still-") as td:
            for i, t in enumerate(times):
                f = Path(td) / f"s{i}.jpg"
                if still_at(plan, index, sources(), t, f, Path(td)):
                    out.append((t, f.read_bytes()))
        return out

    def frames(aid: str, times: list[float]) -> list[tuple[float, bytes]]:
        src = sources()[aid].path
        out = []
        with tempfile.TemporaryDirectory(prefix="sekt-look-") as td:
            for i, t in enumerate(times):
                f = Path(td) / f"f{i}.jpg"
                if vision._frame(src, max(0.0, t), f):
                    out.append((t, f.read_bytes()))
        return out

    def progress(text: str) -> None:
        db().update(PROJECTS, pid, {"agent_status": {"text": text, "at": now_iso()}})

    def visual():
        """Before the first visual search: index clips analysed before visual search existed, then reload."""
        if cache.get("visual"):
            return None
        cache["visual"] = True
        return services.project_index(assets) if services.visual_missing(assets) else None

    return AgentEnv(apply=apply, summarize=lambda p: summarize(base, p, titles)[:12],
                    lint=lambda p: lint_plan(p, index, is_vertical(p)), stills=stills, frames=frames, reference=reference,
                    progress=progress, visual=visual)


def _filter_reply(res: PlannerResult, trusted: str) -> None:
    """Replies go through a filter even when the model behaved: no leaked prompt, no links the user didn't give."""
    if res.source == "rules":
        return
    show = guard.ReplyFilter(SYSTEM, trusted)
    res.reply = show(res.reply)
    res.suggestions = [show(s, 60) for s in res.suggestions]
    if res.preference:
        res.preference = show(res.preference, 140)
    if res.outline:
        for b in res.outline:
            b["text"] = show(b.get("text", ""), 160)
            if b.get("quote"):
                b["quote"] = show(b["quote"], 240)
    if res.question:
        res.question = {"text": show(res.question.get("text", "")),
                        "options": [show(o, 80) for o in (res.question.get("options") or [])][:4]}


def _msg_out(m: dict) -> dict:
    return {k: m.get(k) for k in ("id", "role", "text", "data", "created_at")}


@router.post("/projects/{pid}/chat")
def chat(pid: str, body: ChatIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"chat:{u['id']}", 40, 600)
    p = own_project(u, pid)
    return _turn(u, p, request, body.message.strip(), scope_asset_id=body.scope_asset_id, playhead=body.playhead,
                 selected=body.selected, outline=body.outline)


class BuildIn(BaseModel):
    beats: list[dict] = Field(min_length=1, max_length=6)


@router.post("/projects/{pid}/outline/{mid}/build")
def build_outline(pid: str, mid: str, body: BuildIn, request: Request, u: dict = Depends(current_user)) -> dict:
    """Cut the video to an outline the user approved (and maybe edited). The outline's credit already paid for this
    build, so it's free; each outline builds once (claimed atomically), and a failed build can be tried again."""
    limiter.hit(f"chat:{u['id']}", 40, 600)
    p = own_project(u, pid)
    index = services.project_index(services.project_assets(pid))
    try:
        beats = clean_beats(body.beats, index, least=1)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    claimed: dict = {}

    def claim(m: dict | None) -> dict | None:
        d = (m or {}).get("data") or {}
        if not m or m.get("project_id") != pid or m.get("uid") != u["id"] or d.get("kind") != "outline":
            raise HTTPException(404, "No such outline")
        if d.get("built"):
            raise HTTPException(409, "This outline has already been built. Ask for changes in the chat.")
        claimed.update(d)
        return {**m, "data": {**d, "built": True, "outline": beats}}

    db().transact_update(MESSAGES, mid, claim)
    out: dict = {}
    try:
        prepaid = {"pool": claimed.get("pool"), "model": claimed.get("model")} if claimed.get("paid") else None
        out = _turn(u, p, request, "Build it", mode="build", beats=beats, prepaid=prepaid, outline_id=mid)
    finally:
        if not out.get("built"):  # nothing was built: the outline can be built again, still prepaid
            db().transact_update(MESSAGES, mid, lambda m: {**m, "data": {**(m.get("data") or {}), "built": False}}
                                 if m else None)
    return out


def _turn(u: dict, p: dict, request: Request, text: str, *, scope_asset_id: str | None = None,
          playhead: float | None = None, selected: str | None = None, outline: bool | None = None,
          mode: str = "edit", beats: list[dict] | None = None, prepaid: dict | None = None,
          outline_id: str | None = None) -> dict:
    """One chat turn: an edit, an outline (story first), or the build of an approved outline."""
    pid = p["id"]
    assets = services.project_assets(pid)
    pending = [a for a in assets if a.get("status") in ("uploading", "uploaded", "analyzing")]
    ready_media = [a for a in assets if a.get("status") == "ready" and a.get("kind") in ("video", "image")]
    user_msg = _say(u, pid, "user", text, {"scope_asset_id": scope_asset_id} if mode != "build"
                    else {"outline_build": outline_id})
    if pending and not ready_media:
        info = f"I'm still analysing your footage ({len(pending)} file(s) to go). I'll be ready in a moment."
        return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", info, {"kind": "info"}))]}

    scope = scope_asset_id if scope_asset_id and any(a["id"] == scope_asset_id for a in assets) else None
    if settings.anthropic_key:
        try:
            services.describe_missing(assets, u["id"])
        except Exception:  # noqa: BLE001 - the edit works without descriptions
            log.exception("vision backfill failed")
    try:
        services.people_missing(assets, text)
    except Exception:  # noqa: BLE001 - the edit works without knowing who's who
        log.exception("people backfill failed")
    index = services.project_index(assets)
    versions = services.project_versions(pid)
    cur_v = next((v for v in versions if v["number"] == p.get("current_version")), None)
    before_v = cur_v
    plan = EditPlan.model_validate(cur_v["plan"]) if cur_v else EditPlan()
    tracks = music.for_ai()  # a balanced sample; the rest are reachable by mood or genre
    track_titles = music.titles()
    for a in assets:
        if a.get("kind") == "audio":
            track_titles[f"asset:{a['id']}"] = f'your track "{a["filename"]}"'
    all_msgs = sorted(db().query(MESSAGES, project_id=pid), key=lambda m: m["created_at"])
    history = [{"role": m["role"], "text": m["text"][:500],  # with what each turn really changed, for "that" and "again"
                **({"did": list(d["summary"])[:6]} if (d := m.get("data") or {}).get("summary") else {})}
               for m in all_msgs[-13:-1]]
    if mode == "edit" and ready_media and try_rules(text, len(plan.segments)) is None:
        first_ai = not any(v.get("source", "claude") == "claude" for v in versions) and \
            not any((m.get("data") or {}).get("kind") == "outline" for m in all_msgs)
        if outline_wanted(outline, first_ai_edit=first_ai, index=index, style=p.get("style"), message=text):
            mode = "outline"
    focus: dict = {}
    if plan.segments:
        if playhead is not None:
            at = min(playhead, plan.total_duration())
            focus = {"playhead": round(at, 2),
                     "clip_at_playhead": next((s.id for s, t0 in reversed(plan.timeline()) if t0 <= at + 1e-6), None)}
        if selected and any(s.id == selected for s in plan.segments):
            focus["selected_clip"] = selected
    holder: dict = {}
    trusted = _trusted_text(u, pid, text)
    reference = picked_reference(p.get("reference"))

    def make_ctx() -> Context:
        return Context(index, beats_for=lambda t: services.beats_for(pid, t), pick_track=music.pick, scope_asset=scope,
                       known_track=lambda t: music.get(t) is not None, reference=reference,
                       voice_allowed=plan_for(u).id != "free")

    def validate(res: PlannerResult) -> None:
        if res.question:
            return
        if mode == "outline":  # the hard gate: an outline turn never edits, whatever the model sent
            res.outline = clean_beats(res.outline, index)
            res.ops, res.action = [], None
            holder.update(plan=plan, notes=[])
            return
        res.outline = None
        ops = parse_ops(res.ops)
        ctx = make_ctx()
        new_plan = apply_ops(plan, ops, ctx) if ops else plan
        if res.source != "rules":  # the hard gates: these hold whatever the model was talked into
            if not guard.action_allowed(res.action, text):
                log.warning("guard: dropped an action the user didn't ask for: %s", res.action)
                res.action = None
            bad = guard.untrusted_literals(plan, new_plan, trusted)
            if bad:
                log.warning("guard: blocked on-screen contact details the user never gave")
                raise OpError(f"{', '.join(bad[:3])} didn't come from you, so I left it out. Type it if you want it on screen.")
        if mode == "build" and not ops:
            raise OpError("building the outline needs an edit")
        act = res.action or {}
        if act.get("type") == "revert" and not any(v["number"] == act.get("version") for v in versions):
            raise OpError(f"there is no version {act.get('version')}")
        if act.get("type") == "export" and act.get("preset") not in services.EXPORT_PRESETS:
            raise OpError("unknown export preset")
        if ops and not new_plan.segments:
            raise OpError("that edit would leave nothing in the video")
        if ops and not res.action and no_visible_change(plan, new_plan, ops, index):
            alt = captions_as_text_ops(ops) if new_plan.texts else []
            if alt and alt != ops:  # no speech: "the captions" are the words on screen
                alt_plan = apply_ops(plan, alt, ctx)
                if not no_visible_change(plan, alt_plan, alt, index):
                    res.ops = [o.model_dump(exclude_none=True) for o in alt]
                    ops, new_plan = alt, alt_plan
            why = no_visible_change(plan, new_plan, ops, index)
            if why:  # the AI may not claim a change that isn't there; the rules fall through to the AI
                raise NoVisibleChange(why)
        holder.update(plan=new_plan, notes=ctx.notes)

    if prepaid and settings.anthropic_key and prepaid.get("pool") in credits.POOL_BUCKETS:
        if credits.pool_paused(prepaid["pool"]):
            planner, why_not = None, "paused"
        else:  # the outline paid for this build: no funding check, no charge
            planner, why_not = AgentPlanner(credits.key_for(prepaid["pool"]), prepaid.get("model") or credits.FREE_MODEL), None
            planner.pool = prepaid["pool"]  # type: ignore[attr-defined]
    else:
        prepaid = None
        planner, why_not = planner_for(u, client_ip(request))
    sample_free = False  # the one free AI edit on a sample project (samples.py): no credits, sign-up credits untouched
    if (not prepaid and mode != "build" and p.get("sample") and settings.anthropic_key and samples.free_edit_open(u)
            and not credits.pool_paused("free")):
        planner, why_not, sample_free = AgentPlanner(credits.key_for("free"), credits.FREE_MODEL), None, True
        planner.pool = "free"  # type: ignore[attr-defined]
    if not ready_media and planner is None:
        info = "Upload some video clips first, then tell me what you'd like."
        return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", info, {"kind": "info"}))]}
    env = _make_env(u, pid, assets, index, plan, make_ctx, track_titles, trusted, reference)
    req = PlannerRequest(
        message=text if mode != "build" else "", plan=plan, index=index, version=p.get("current_version", 0),
        versions=[{"v": v["number"], "prompt": v.get("prompt", "")[:80],
                   "duration": fmt_t(EditPlan.model_validate(v["plan"]).total_duration())} for v in versions],
        tracks=tracks, history=history, scope_asset=scope, env=env, fence=_fence_tag(pid), reference=reference,
        focus=focus or None, voice_allowed=plan_for(u).id != "free", mode=mode, outline=beats,
        taste=taste.for_planner(u))
    try:
        res = plan_request(req, validate, planner)
        _filter_reply(res, trusted)
    except NoPlannerError:
        if why_not == "no_credits":
            reply_text, kind = NO_CREDITS_REPLY, "needs_credits"
        elif why_not == "paused":
            reply_text, kind = PAUSED_REPLY, "error"
        else:
            reply_text, kind = NO_AI_REPLY, "info"
        return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", reply_text, {"kind": kind}))]}
    except PlannerUnavailable as e:  # never show account or billing details to users
        log.error("SEKT anthropic account problem: %s", e)
        return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", AI_DOWN_REPLY, {"kind": "error"}))]}
    except OpError as e:
        if _pays(planner):  # failed edits are on us: usage recorded, no credits taken
            record_usage(u["id"], pid, planner.usage | {"pool": getattr(planner, "pool", "paid")})
        return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", str(e), {"kind": "error"}))]}
    except Exception as e:  # noqa: BLE001 - planner problems shouldn't 500 the UI
        log.exception("planner crashed")
        reply_text = (f"The AI planner isn't responding right now ({str(e)[:120]}). Simple commands like 'make it "
                      "vertical' or 'add captions' still work.")
        return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", reply_text, {"kind": "error"}))]}

    db().update(PROJECTS, pid, {"agent_status": None})
    used_ai = res.source == "claude" and _pays(planner)
    record_usage(u["id"], pid, res.usage | ({"pool": planner.pool} if used_ai else {}))  # type: ignore[union-attr]
    data: dict = {"source": res.source, "planner_seconds": res.seconds}
    if res.suggestions:
        data["suggestions"] = res.suggestions
    if res.question:
        data.update(kind="question", question=res.question)
        reply = _say(u, pid, "assistant", res.reply or res.question.get("text", ""), data)
        return {"messages": [_msg_out(user_msg), _msg_out(reply)]}

    if mode == "outline" and res.outline:
        # one AI edit pays for the outline and its build together; editing the outline is free
        data.update(kind="outline", outline=res.outline, built=False, paid=not used_ai)
        if used_ai and sample_free and samples.claim_free_edit(u["id"]):
            data.update(credits_used=0, free_sample_edit=True, paid=True, pool=planner.pool,  # type: ignore
                        model=planner.model)  # type: ignore[union-attr]
        elif used_ai:
            price = credits.cost_of(planner.model)
            try:
                left = credits.spend(u, price, pool=planner.pool, project_id=pid, model=planner.model,  # type: ignore
                                     version=p.get("current_version"))
                data.update(credits_used=price, credits_left=sum(left[b] for b in credits.BUCKETS), paid=True,
                            pool=planner.pool, model=planner.model)  # type: ignore[union-attr]
            except credits.OutOfCredits:
                log.warning("user %s ran out of credits before the outline was charged", u["id"])
        reply = _say(u, pid, "assistant", res.reply or "Here's the plan. Edit any beat, then press Build it.", data)
        return {"messages": [_msg_out(user_msg), _msg_out(reply)]}

    act = res.action or {}
    lines: list[str] = []
    new_plan: EditPlan | None = holder.get("plan") if res.ops else None
    if new_plan is not None and new_plan.voiceover:
        try:  # the narrator speaks before the version is saved, so a version never points at missing audio
            tts.voice_plan(u["id"], pid, new_plan)
        except tts.VoiceError as e:
            return {"messages": [_msg_out(user_msg), _msg_out(_say(u, pid, "assistant", str(e), {"kind": "error"}))]}
    if new_plan is not None:
        summary = summarize(plan, new_plan, track_titles) + [n[0].upper() + n[1:] for n in holder.get("notes", [])]
        v = _new_version(u, p, new_plan, text if mode != "build" else "Build the outline", summary, source=res.source)
        data.update(kind="edit", version=v["number"], previous=v["parent"], summary=summary)
        if mode == "build":
            data["outline_id"] = outline_id
        lines.append(res.reply or "Done.")
        cur_v = v
    t = act.get("type")
    if t == "undo":
        target = cur_v.get("parent", 0) if cur_v else 0
        if not target:
            lines.append("There's nothing to undo yet.")
        else:
            data.update(kind="undo", version=target, previous=cur_v["number"],
                        summary=[f"Back to v{target} (undid: “{cur_v.get('prompt', '')[:60]}”)"])
            p["current_version"] = target
            lines.append(res.reply or f"Undone. You're back on version {target}.")
    elif t == "redo":
        children = [v for v in versions if v.get("parent") == p.get("current_version")]
        child = max(children, key=lambda v: v["number"], default=None)
        if not child:
            lines.append("There's nothing to redo.")
        else:
            data.update(kind="redo", version=child["number"], previous=p.get("current_version"),
                        summary=[f"Forward to v{child['number']}: “{child.get('prompt', '')[:60]}”"])
            p["current_version"] = child["number"]
            lines.append(res.reply or f"Redone: version {child['number']}.")
    elif t == "revert":
        n = int(act["version"])
        data.update(kind="revert", version=n, previous=p.get("current_version"), summary=[f"Switched to v{n}"])
        p["current_version"] = n
        lines.append(res.reply or f"Switched to version {n}.")
    if t in ("undo", "redo", "revert"):
        db().update(PROJECTS, pid, {"current_version": p["current_version"], "updated_at": now_iso()})
    if t == "export":
        e = _queue_export(u, p, p["current_version"], act["preset"])
        data.update(export_id=e["id"], export_preset=e["preset"], export_job=e["job_id"])
        data.setdefault("kind", "export")
        lines.append((res.reply if not res.ops else "") or
                     f"Exporting version {p['current_version']} for "
                     f"{services.EXPORT_PRESETS[e['preset']]['label']}. It'll appear under Exports when it's done.")
    if not lines:
        lines.append(res.reply or "Done.")
    changed = new_plan is not None or t in ("undo", "redo", "revert", "export")
    if used_ai and changed and sample_free and samples.claim_free_edit(u["id"]):
        data.update(credits_used=0, free_sample_edit=True, credits_left=credits.balance(u, grant=False)["total"])
    elif used_ai and not prepaid and changed:
        price = credits.cost_of(planner.model)
        try:  # only edits that change something cost credits; questions and failures are free
            left = credits.spend(u, price, pool=planner.pool, project_id=pid, model=planner.model,  # type: ignore
                                 version=p.get("current_version"))
            data.update(credits_used=price, credits_left=sum(left[b] for b in credits.BUCKETS))
        except credits.OutOfCredits:
            log.warning("user %s ran out of credits mid-edit", u["id"])
    elif prepaid and new_plan is not None:
        data.update(credits_used=0, included_with_outline=True)
    offer = _taste_signal(u, pid, mode, before_v, new_plan, t, res.preference, text)
    if offer:
        data["remember"] = offer
    preview_job = _queue_preview(u, pid, p.get("current_version", 0))
    if preview_job:
        data["preview_job"] = preview_job["id"]
    reply = _say(u, pid, "assistant", " ".join(dict.fromkeys(lines)), data)
    out = {"messages": [_msg_out(user_msg), _msg_out(reply)], "current_version": p.get("current_version")}
    if mode == "build" and new_plan is not None:
        out["built"] = True
    return out


def _taste_signal(u: dict, pid: str, mode: str, before_v: dict | None, new_plan: EditPlan | None, action: str | None,
                  proposal: str | None, words: str) -> dict | None:
    """A correction of the AI's last choice (a new edit that changes it again, or an undo of it) is counted; the
    second of a kind offers "Remember this?"."""
    if mode != "edit" or not before_v or before_v.get("source") != "claude" or not before_v.get("parent"):
        return None
    try:
        parent = services.get_version(pid, before_v["parent"])
        if not parent:
            return None
        a, b = EditPlan.model_validate(parent["plan"]), EditPlan.model_validate(before_v["plan"])
        if new_plan is not None:
            kinds = taste.corrected(a, b, new_plan)
        elif action == "undo":
            kinds = taste.undone(a, b)
            words = f"not like “{guard.clean(before_v.get('prompt', ''), 80)}” unless I ask"
        else:
            return None
        kind = taste.notice(u, kinds)
        return taste.offer(kind, proposal, words) if kind else None
    except Exception:  # noqa: BLE001 - a courtesy; never break the edit
        log.exception("taste signal failed")
        return None


def _pays(planner) -> bool:
    """Runs on SEKT's key, so it's billed in credits (the developer's local CLI isn't)."""
    return isinstance(planner, AnthropicPlanner) and getattr(planner, "transport", None) is None


@router.get("/styles")
def styles() -> dict:
    return {"styles": public_styles(), "trends": public_trends()}


class TrendIn(BaseModel):
    trend: str


@router.post("/projects/{pid}/trend")
def apply_trend(pid: str, body: TrendIn, u: dict = Depends(current_user)) -> dict:
    """Dress the current edit in a measured trend. No AI involved, so it's free; lands as a normal version."""
    limiter.hit(f"chat:{u['id']}", 40, 600)
    p = own_project(u, pid)
    t = TRENDS.get(body.trend)
    if not t:
        raise HTTPException(400, "Unknown trend")
    assets = services.project_assets(pid)
    index = services.project_index(assets)
    if not index.assets:
        raise HTTPException(400, "Upload some clips first.")
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    old_plan = EditPlan.model_validate(cur["plan"]) if cur else EditPlan()
    ctx = Context(index, beats_for=lambda tr: services.beats_for(pid, tr), pick_track=music.pick)
    try:
        new_plan = apply_ops(old_plan, parse_ops([{"op": "apply_trend", "id": t.id}]), ctx)
    except OpError as e:
        raise HTTPException(400, f"Couldn't apply that look to this footage: {e}") from e
    summary = summarize(old_plan, new_plan, music.titles())
    user_msg = _say(u, pid, "user", f"Trend: {t.name}", {"trend": t.id})
    v = _new_version(u, p, new_plan, f"Trend: {t.name}", summary, source="trend")
    data: dict = {"kind": "edit", "version": v["number"], "previous": v["parent"], "summary": summary, "source": "trend"}
    preview_job = _queue_preview(u, pid, v["number"])
    if preview_job:
        data["preview_job"] = preview_job["id"]
    reply = _say(u, pid, "assistant", f"Here's your edit in the {t.name} look. {t.blurb}", data)
    return {"messages": [_msg_out(user_msg), _msg_out(reply)], "current_version": v["number"]}


class RecutIn(BaseModel):
    aspect: Literal["16:9", "9:16", "1:1", "4:5"]


ASPECT_NAMES = {"16:9": "16:9 (YouTube)", "9:16": "9:16 (TikTok, Reels, Shorts)", "1:1": "1:1 (square)",
                "4:5": "4:5 (Instagram feed)"}


@router.post("/projects/{pid}/recut")
def recut(pid: str, body: RecutIn, u: dict = Depends(current_user)) -> dict:
    """Recut a finished edit for another platform (the dashboard's "Recut for..."). A rule edit: no AI, never
    costs credits, every plan. Lands as a new version, so the old shape is one click away."""
    limiter.hit(f"chat:{u['id']}", 40, 600)
    p = own_project(u, pid)
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    if not cur:
        raise HTTPException(400, "This project has no edit yet. Open it and describe your video first.")
    old_plan = EditPlan.model_validate(cur["plan"])
    if old_plan.reframe.aspect == body.aspect:
        return {"current_version": p["current_version"], "unchanged": True}
    index = services.project_index(services.project_assets(pid))
    ctx = Context(index, beats_for=lambda tr: services.beats_for(pid, tr), pick_track=music.pick)
    try:
        new_plan = apply_ops(old_plan, parse_ops([{"op": "reframe", "aspect": body.aspect}]), ctx)
    except OpError as e:
        raise HTTPException(400, f"Couldn't recut this edit: {e}") from e
    summary = summarize(old_plan, new_plan, music.titles())
    name = ASPECT_NAMES[body.aspect]
    _say(u, pid, "user", f"Recut for {name}", {"recut": body.aspect})
    v = _new_version(u, p, new_plan, f"Recut for {name}", summary, source="recut")
    data: dict = {"kind": "edit", "version": v["number"], "previous": v["parent"], "summary": summary,
                  "source": "recut", "credits_used": 0}
    preview_job = _queue_preview(u, pid, v["number"])
    if preview_job:
        data["preview_job"] = preview_job["id"]
    _say(u, pid, "assistant", f"Recut for {name}. Your earlier cut is still version {v['parent']}.", data)
    return {"current_version": v["number"], "project_id": pid}


class StyleIn(BaseModel):
    style: str


@router.post("/projects/{pid}/style")
def apply_style(pid: str, body: StyleIn, u: dict = Depends(current_user)) -> dict:
    """Start the edit over in a style (UGC, talking head, ...). Lands as a normal version, so it can be undone."""
    limiter.hit(f"chat:{u['id']}", 40, 600)
    p = own_project(u, pid)
    style = STYLES.get(body.style)
    if not style:
        raise HTTPException(400, "Unknown style")
    db().update(PROJECTS, pid, {"style": style.id})
    assets = services.project_assets(pid)
    if not [a for a in assets if a.get("status") == "ready" and a.get("kind") in ("video", "image")]:
        msg = _say(u, pid, "assistant", f"Got it: {style.name}. I'll use this style as soon as your footage is "
                   "analysed. Upload clips if you haven't yet.", {"kind": "info"})
        return {"messages": [_msg_out(msg)], "current_version": p.get("current_version")}
    index = services.project_index(assets)
    ctx = Context(index, beats_for=lambda t: services.beats_for(pid, t), pick_track=music.pick)
    try:
        new_plan = apply_ops(EditPlan(), parse_ops(style_ops(style.id, p.get("name", ""), index)), ctx)
    except OpError as e:
        raise HTTPException(400, f"Couldn't apply that style to this footage: {e}") from e
    if not new_plan.segments:
        raise HTTPException(400, "Couldn't find usable shots for that style in this footage.")
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    old_plan = EditPlan.model_validate(cur["plan"]) if cur else EditPlan()
    titles = music.titles()
    summary = summarize(old_plan, new_plan, titles) + [n[0].upper() + n[1:] for n in ctx.notes]
    user_msg = _say(u, pid, "user", f"Style: {style.name}", {"style": style.id})
    v = _new_version(u, p, new_plan, f"Style: {style.name}", summary, source="style")
    data: dict = {"kind": "edit", "version": v["number"], "previous": v["parent"], "summary": summary,
                  "source": "style", "style": style.id}
    preview_job = _queue_preview(u, pid, v["number"])
    if preview_job:
        data["preview_job"] = preview_job["id"]
    text = f"Here's your {style.name} edit. Tell me what to change, or pick another style to start over (you can " \
           "always undo)."
    total = new_plan.total_duration()
    if style.aspect in ("9:16", "4:5") and total > 90:
        text += (f" It's {fmt_t(total)} long because I kept everything that's said. Say “make it 45 seconds” to "
                 "cut it down for Reels, TikTok or Shorts.")
    reply = _say(u, pid, "assistant", text, data)
    return {"messages": [_msg_out(user_msg), _msg_out(reply)], "current_version": v["number"]}


@router.post("/projects/{pid}/versions/{n}/activate")
def activate_version(pid: str, n: int, u: dict = Depends(current_user)) -> dict:
    p = own_project(u, pid)
    if not services.get_version(pid, n):
        raise HTTPException(404, "No such version")
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    db().update(PROJECTS, pid, {"current_version": n, "updated_at": now_iso()})
    job = _queue_preview(u, pid, n)
    out: dict = {"current_version": n, "preview_job": job["id"] if job else None}
    if cur and cur.get("parent") == n:  # the undo button: maybe the second time they've undone this kind of change
        offer = _taste_signal(u, pid, "edit", cur, None, "undo", None, "")
        if offer:
            msg = _say(u, pid, "assistant", f"You've undone changes to {offer['label'].lower()} twice now. Want me to "
                       "remember how you like it?", {"kind": "remember", "remember": offer})
            out["message"] = _msg_out(msg)
    return out


@router.post("/projects/{pid}/versions/{n}/render")
def render_preview(pid: str, n: int, u: dict = Depends(current_user)) -> dict:
    own_project(u, pid)
    job = _queue_preview(u, pid, n)
    return {"job": job_out(job) if job else None}


@router.get("/projects/{pid}/versions/{n}")
def get_version(pid: str, n: int, u: dict = Depends(current_user)) -> dict:
    own_project(u, pid)
    v = services.get_version(pid, n)
    if not v:
        raise HTTPException(404, "No such version")
    return version_out(v) | {"plan": v["plan"]}


@router.post("/projects/{pid}/export")
def export(pid: str, body: ExportIn, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"export:{u['id']}", 20, 3600)
    p = own_project(u, pid)
    e = _queue_export(u, p, body.version or p.get("current_version", 0), body.preset,
                      {"fps": body.fps, "hq": body.hq, "codec": body.codec, "resolution": body.resolution})
    return export_out(e, p["name"])


@router.get("/projects/{pid}/versions/{n}/handoff/{fmt}")
def handoff_download(pid: str, n: int, fmt: Literal["fcpxml", "xml", "edl", "srt"],
                     u: dict = Depends(current_user)) -> Response:
    """The edit for other editors: FCPXML, Premiere XML and EDL are Pro; the captions as an SRT are free."""
    p = own_project(u, pid)
    if fmt != "srt" and not limits_for(u).handoff:
        raise HTTPException(403, "Editor handoff (Final Cut, Premiere and EDL) is on Pro. Upgrade to Pro to use it.")
    limiter.hit(f"handoff:{u['id']}", 60, 3600)
    try:
        name, mime, text = services.handoff_file(u, p, n, fmt)
    except LookupError:
        raise HTTPException(404, "No such version")
    return Response(text, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.delete("/exports/{eid}")
def delete_export(eid: str, u: dict = Depends(current_user)) -> dict:
    e = own_export(u, eid)
    for k in (e.get("key"), e.get("thumb_key")):
        if k:
            storage.delete_prefix(k)
    db().delete(EXPORTS, eid)
    return {"ok": True}


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: str, u: dict = Depends(current_user)) -> dict:
    return job_out(jobs.request_cancel(own_job(u, jid)))


@router.get("/jobs/{jid}")
def get_job(jid: str, u: dict = Depends(current_user)) -> dict:
    return job_out(own_job(u, jid))


class VersionIn(BaseModel):
    name: str | None = Field(None, max_length=60)
    starred: bool | None = None


@router.patch("/projects/{pid}/versions/{n}")
def update_version(pid: str, n: int, body: VersionIn, u: dict = Depends(current_user)) -> dict:
    """Name or star a version (all plans). Starred versions are the last to go when Free trims its history."""
    own_project(u, pid)
    v = services.get_version(pid, n)
    if not v:
        raise HTTPException(404, "No such version")
    patch: dict = {}
    if body.name is not None:
        patch["name"] = " ".join(body.name.split())
    if body.starred is not None:
        patch["starred"] = body.starred
    if patch:
        db().update(VERSIONS, v["id"], patch)
        v |= patch
    return version_out(v)


@router.get("/projects/{pid}/versions/{n}/live")
def live_preview(pid: str, n: int, u: dict = Depends(current_user)) -> dict:
    """The recipe for the in-browser preview (render/live.py): no render job, no worker time. All plans."""
    own_project(u, pid)
    v = services.get_version(pid, n)
    if not v:
        raise HTTPException(404, "No such version")
    assets = services.project_assets(pid)
    out = live_layout(EditPlan.model_validate(v["plan"]), services.project_index(assets))
    out["proxies"] = {a["id"]: asset_out(a)["proxy"] for a in assets if a.get("kind") == "video"}
    out["stills"] = {a["id"]: asset_out(a)["thumb"] for a in assets if a.get("kind") == "image"}
    if out["music"]:
        out["music"]["url"] = f"/api/music/{out['music']['track']}"
    return out


@router.get("/projects/{pid}/suggestions")
def get_suggestions(pid: str, selected: str | None = None, u: dict = Depends(current_user)) -> dict:
    """Chips under the chat box. A chip only says what it will cost: the endpoint it calls (/edit or /chat) decides."""
    p = own_project(u, pid)
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    if not cur:
        return {"chips": []}
    index = services.project_index(services.project_assets(pid))
    return {"chips": suggestions(EditPlan.model_validate(cur["plan"]), index, selected)}
