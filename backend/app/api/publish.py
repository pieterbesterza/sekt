"""Publishing API (prompt 05, 5.1): connect accounts, post an export now or later, AI-written copy.

Plan rules (plans.py, checked here): Free posts now, one account per platform. Creator and Pro schedule up to 30
days ahead, connect up to 5 accounts per platform and get an AI-written title, description and hashtags at no
credit cost. The free plan's export keeps its "Made with SEKT" mark wherever it's posted.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from .. import jobs, publishing
from ..config import settings
from ..crypto import encrypt, sign, verify
from ..plans import limits_for, plan_for
from ..security import audit, client_ip, current_user, limiter
from ..store import EXPORTS, JOBS, PROJECTS, PUBLISH_ACCOUNTS, PUBLISH_POSTS, USAGE, db, new_id, newest, now_iso
from .common import own_export

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["publish"])

SCHEDULE_DAYS = 30
TAG = re.compile(r"[^\w]+", re.UNICODE)


def _account_out(a: dict) -> dict:
    return {"id": a["id"], "platform": a["platform"], "name": a["name"], "created_at": a["created_at"],
            "label": publishing.PROVIDERS[a["platform"]].label}


@router.get("/publish/accounts")
def accounts(u: dict = Depends(current_user)) -> dict:
    lim = limits_for(u)
    on = publishing.enabled()
    return {"platforms": [{"id": k, "label": publishing.PROVIDERS[k].label} for k in on],
            "accounts": [_account_out(a) for a in db().query(PUBLISH_ACCOUNTS, uid=u["id"]) if a["platform"] in on],
            "limits": {"accounts_per_platform": lim.publish_accounts, "schedule": lim.publish_schedule,
                       "ai_copy": lim.publish_ai_copy, "schedule_days": SCHEDULE_DAYS}}


@router.post("/publish/connect/{platform}")
def connect(platform: str, u: dict = Depends(current_user)) -> dict:
    """The browser goes to the platform's sign-in page; it comes back to /callback with a signed state."""
    prov = publishing.PROVIDERS.get(platform)
    if not prov or not prov.enabled():
        raise HTTPException(404, "Posting there isn't available yet.")
    limiter.hit(f"pubconnect:{u['id']}", 20, 3600)
    have = [a for a in db().query(PUBLISH_ACCOUNTS, uid=u["id"]) if a["platform"] == platform]
    cap = limits_for(u).publish_accounts
    if len(have) >= cap:
        raise HTTPException(403, f"Your plan connects {cap} {prov.label} account{'s' if cap > 1 else ''}. "
                                 + ("Disconnect one first." if cap > 1 else "Creator and Pro connect up to 5."))
    exp = str(int(time.time()) + 900)
    nonce = secrets.token_urlsafe(8)
    state = ".".join([u["id"], platform, exp, nonce, sign("publish-state", u["id"], platform, exp, nonce)])
    return {"url": prov.authorize_url(state)}


def _back(result: str, platform: str) -> RedirectResponse:
    return RedirectResponse(f"{settings.site_url}/settings?publish={result}&platform={platform}#publishing",
                            status_code=302)


@router.get("/publish/callback/{platform}", include_in_schema=False)
def callback(platform: str, request: Request, state: str = "", code: str = "", error: str = ""):
    """Where the platform sends people back. No session here (it's a top-level redirect), so the signed state
    says who started it, and it only lives 15 minutes."""
    prov = publishing.PROVIDERS.get(platform)
    if not prov or not prov.enabled():
        return _back("off", platform)
    parts = state.split(".")
    if len(parts) != 5 or parts[1] != platform or not parts[2].isdigit() or int(parts[2]) < time.time() \
            or not verify(parts[4], "publish-state", *parts[:4]):
        return _back("expired", platform)
    uid = parts[0]
    if error or not code:
        return _back("denied", platform)
    limiter.hit(f"pubcallback:{client_ip(request)}", 30, 3600)
    try:
        linked = prov.exchange(code)
    except publishing.PublishError as e:
        log.warning("publish connect %s failed for %s: %s", platform, uid, e)
        return _back("failed", platform)
    except Exception:  # noqa: BLE001 - never show a stack trace on a redirect page
        log.exception("publish connect %s crashed for %s", platform, uid)
        return _back("failed", platform)
    from ..store import USERS
    user = db().get(USERS, uid)
    if not user:
        return _back("failed", platform)
    have = [a for a in db().query(PUBLISH_ACCOUNTS, uid=uid) if a["platform"] == platform]
    same = next((a for a in have if a["external_id"] == linked.external_id), None)
    if same:  # reconnecting refreshes the tokens
        db().update(PUBLISH_ACCOUNTS, same["id"], {"name": linked.name, "tokens": encrypt(json.dumps(linked.tokens)),
                                                   "updated_at": now_iso()})
        return _back("connected", platform)
    if len(have) >= limits_for(user).publish_accounts:
        return _back("limit", platform)
    aid = new_id()
    db().put(PUBLISH_ACCOUNTS, aid, {"uid": uid, "platform": platform, "external_id": linked.external_id,
                                     "name": linked.name[:120], "tokens": encrypt(json.dumps(linked.tokens)),
                                     "created_at": now_iso(), "updated_at": now_iso()})
    audit(uid, "publish.connected", {"platform": platform, "account": aid}, client_ip(request))
    return _back("connected", platform)


@router.delete("/publish/accounts/{aid}")
def disconnect(aid: str, request: Request, u: dict = Depends(current_user)) -> dict:
    a = db().get(PUBLISH_ACCOUNTS, aid)
    if not a or a["uid"] != u["id"]:
        raise HTTPException(404, "Account not found")
    for p in db().query(PUBLISH_POSTS, account_id=aid):  # scheduled posts to it won't go out
        if p["status"] in ("scheduled", "queued"):
            _cancel(p)
    db().delete(PUBLISH_ACCOUNTS, aid)
    audit(u["id"], "publish.disconnected", {"platform": a["platform"]}, client_ip(request))
    return {"ok": True}


# ---------------------------------------------------------------- posting

class PublishIn(BaseModel):
    account_ids: list[str] = Field(min_length=1, max_length=15)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=4000)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    at: datetime | None = None  # None: now


def _tags(raw: list[str]) -> list[str]:
    out: list[str] = []
    for h in raw:
        t = TAG.sub("", h)[:60]
        if t and f"#{t}" not in out:
            out.append(f"#{t}")
    return out[:30]


def _post_out(p: dict) -> dict:
    j = db().get(JOBS, p["job_id"]) if p.get("job_id") and p["status"] in ("queued", "uploading") else None
    return {k: p.get(k) for k in ("id", "export_id", "account_id", "platform", "account_name", "title", "status",
                                  "at", "url", "note", "error", "created_at", "finished_at")} | {
        "progress": (j or {}).get("progress", 0.0)}


@router.post("/exports/{eid}/publish")
def publish(eid: str, body: PublishIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"publish:{u['id']}", 30, 3600)
    e = own_export(u, eid)
    if e.get("status") != "done":
        raise HTTPException(400, "The export isn't finished yet.")
    lim = limits_for(u)
    when = None
    if body.at is not None:
        at = body.at if body.at.tzinfo else body.at.replace(tzinfo=timezone.utc)
        now = datetime.now(timezone.utc)
        if at > now + timedelta(minutes=2):
            if not lim.publish_schedule:
                raise HTTPException(403, "Scheduling posts is part of Creator and Pro. Free posts right away.")
            if at > now + timedelta(days=SCHEDULE_DAYS):
                raise HTTPException(400, f"Schedule up to {SCHEDULE_DAYS} days ahead.")
            when = at
    on = publishing.enabled()
    accts = []
    for aid in dict.fromkeys(body.account_ids):
        a = db().get(PUBLISH_ACCOUNTS, aid)
        if not a or a["uid"] != u["id"] or a["platform"] not in on:
            raise HTTPException(404, "One of those accounts isn't connected.")
        accts.append(a)
    tags = _tags(body.hashtags)
    paid = plan_for(u).id != "free"
    out = []
    for a in accts:
        pid = new_id()
        post = db().put(PUBLISH_POSTS, pid, {
            "uid": u["id"], "export_id": eid, "project_id": e["project_id"], "account_id": a["id"],
            "platform": a["platform"], "account_name": a["name"], "title": body.title.strip(),
            "description": body.description.strip(), "hashtags": tags,
            "status": "scheduled" if when else "queued", "at": (when or datetime.now(timezone.utc)).isoformat(),
            "url": "", "note": "", "error": "", "created_at": now_iso(), "finished_at": None, "job_id": None})
        job = jobs.enqueue(uid=u["id"], project_id=e["project_id"], kind="publish", payload={"post_id": pid},
                           message=f"Posting to {publishing.PROVIDERS[a['platform']].label}", priority=paid,
                           not_before=when)
        db().update(PUBLISH_POSTS, pid, {"job_id": job["id"]})
        post["job_id"] = job["id"]
        out.append(_post_out(post))
    audit(u["id"], "publish.requested", {"export": eid, "platforms": [a["platform"] for a in accts],
                                         "scheduled": bool(when)}, client_ip(request))
    return {"posts": out}


@router.get("/publish/posts")
def posts(export_id: str | None = None, u: dict = Depends(current_user)) -> dict:
    rows = db().query(PUBLISH_POSTS, uid=u["id"], **({"export_id": export_id} if export_id else {}))
    return {"posts": [_post_out(p) for p in newest(rows, limit=100)]}


def _cancel(p: dict) -> None:
    db().update(PUBLISH_POSTS, p["id"], {"status": "canceled", "finished_at": now_iso()})
    j = db().get(JOBS, p["job_id"]) if p.get("job_id") else None
    if j and j.get("status") == "queued":
        jobs.request_cancel(j)


@router.delete("/publish/posts/{pid}")
def cancel_post(pid: str, u: dict = Depends(current_user)) -> dict:
    p = db().get(PUBLISH_POSTS, pid)
    if not p or p["uid"] != u["id"]:
        raise HTTPException(404, "Post not found")
    if p["status"] not in ("scheduled", "queued"):
        raise HTTPException(409, "This post already went out (or is going out now).")
    _cancel(p)
    return {"ok": True}


# ---------------------------------------------------------------- AI-written copy (Creator and Pro, no credit)

COPY_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["title", "description", "hashtags"],
    "properties": {"title": {"type": "string"}, "description": {"type": "string"},
                   "hashtags": {"type": "array", "items": {"type": "string"}}}}
COPY_PROMPT = """Write the post for a short video someone made. Return JSON with:
- title: under 70 characters, specific and curiosity-raising, no clickbait, no emojis at the start, no quote marks
- description: 1 to 3 short sentences in the same voice as the speaker, plain English
- hashtags: 3 to 6 relevant hashtags without spaces, each starting with #, most specific first

Video project name: "{name}"
Format: {preset}, {duration} seconds
{speech}"""


def _spoken(e: dict) -> str:
    """What's said in the exported edit: the words inside its segments (the analysis we already have)."""
    from .. import services
    from ..plan.schema import EditPlan
    from ..store import VERSIONS
    v = db().get(VERSIONS, services.version_id(e["project_id"], e.get("version") or 0))
    if not v or not v.get("plan"):
        return ""
    plan = EditPlan.model_validate(v["plan"])
    index = services.project_index(services.project_assets(e["project_id"]))
    words: list[str] = []
    for s in plan.segments:
        a = index.assets.get(s.asset_id)
        if a:
            words += [w.w for w in a.words if s.start <= w.s < s.end]
        if len(words) > 400:
            break
    return " ".join(words)[:2500]


@router.post("/exports/{eid}/publish/suggest")
def suggest(eid: str, u: dict = Depends(current_user)) -> dict:
    if not limits_for(u).publish_ai_copy:
        raise HTTPException(403, "AI-written titles and hashtags are part of Creator and Pro.")
    limiter.hit(f"pubsuggest:{u['id']}", 20, 3600)
    e = own_export(u, eid)
    from .. import credits
    from ..ai import guard, vision
    if credits.pool_paused("paid") or not credits.key_for("paid"):
        raise HTTPException(503, "The AI is resting for today. Write it yourself this time.")
    import anthropic
    p = db().get(PROJECTS, e["project_id"]) or {}
    said = guard.clean(_spoken(e), 2500).replace('"', "'")
    from .. import services
    prompt = COPY_PROMPT.format(name=guard.clean(p.get("name", "Video"), 120).replace('"', "'"),
                                preset=services.EXPORT_PRESETS.get(e["preset"], {}).get("label", e["preset"]),
                                duration=round(e.get("duration", 0)),
                                speech=f'What is said in it: "{said}"' if said else "There's no speech in it.")
    try:
        resp = anthropic.Anthropic(api_key=credits.key_for("paid"), max_retries=2, timeout=45).messages.create(
            model=vision.MODEL, max_tokens=800, messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": COPY_SCHEMA}})
        data = json.loads(next(b.text for b in resp.content if b.type == "text"))
    except (anthropic.APIError, StopIteration, json.JSONDecodeError) as err:
        log.warning("publish copy failed for %s: %s", eid, err)
        raise HTTPException(502, "The AI couldn't write this one. Try again.") from err
    us = resp.usage
    cost = round(((us.input_tokens or 0) * 0.10 + (us.output_tokens or 0) * 0.50) / 1e6, 5)
    db().put(USAGE, new_id(), {"uid": u["id"], "project_id": e["project_id"], "day": now_iso()[:10],
                               "created_at": now_iso(), "pool": "paid", "kind": "publish_copy", "model": vision.MODEL,
                               "input_tokens": us.input_tokens or 0, "output_tokens": us.output_tokens or 0,
                               "cost_usd": cost})
    return {"title": guard.clean(data.get("title", ""), 100), "description": guard.clean(data.get("description", ""), 1000),
            "hashtags": _tags(data.get("hashtags", []))[:8]}
