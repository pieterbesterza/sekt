"""The editor: chat -> planner -> operations -> new plan version -> preview render. Versions, exports, jobs."""
from __future__ import annotations

import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from .. import jobs, music, services
from ..ai.planner import plan_request
from ..ai.types import PlannerRequest, PlannerResult
from ..db import Export, Job, Message, PlanVersion, Project, User, get_session, session_scope
from ..plan.diff import fmt_t, summarize
from ..plan.ops import Context, OpError, apply_ops, parse_ops
from ..plan.schema import EditPlan
from ..security import current_user, limiter
from ..storage import storage
from .common import check_job_limits, export_out, job_out, own_job, own_project, version_out

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["editor"])


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    scope_asset_id: str | None = None


class ExportIn(BaseModel):
    preset: str
    version: int | None = None


def _current(p: Project) -> tuple[PlanVersion | None, EditPlan]:
    v = next((v for v in p.versions if v.number == p.current_version), None)
    return v, (EditPlan.model_validate(v.plan) if v else EditPlan())


def _queue_preview(s: Session, user: User, p: Project, number: int) -> Job | None:
    v = next((v for v in p.versions if v.number == number), None)
    if not v or not EditPlan.model_validate(v.plan).segments:
        return None
    h = services.plan_hash(v.plan, "preview540")
    if v.preview_hash == h and storage.exists(v.preview_key):
        return None
    existing = s.scalars(select(Job).where(Job.project_id == p.id, Job.kind == "preview",
                                           Job.status.in_(("queued", "running")))).all()
    for j in existing:
        if j.payload.get("version") == number:
            return j
        if j.status == "queued":  # a newer edit supersedes an older queued preview
            j.status, j.message = "canceled", "Superseded"
    check_job_limits(s, user, "preview")
    return jobs.enqueue(s, user_id=user.id, project_id=p.id, kind="preview", payload={"version": number},
                        message="Waiting to render preview")


def _queue_export(s: Session, user: User, p: Project, number: int, preset: str) -> Export:
    if preset not in services.EXPORT_PRESETS:
        raise HTTPException(400, "Unknown export preset")
    v = next((v for v in p.versions if v.number == number), None)
    if not v or not EditPlan.model_validate(v.plan).segments:
        raise HTTPException(400, "Nothing to export yet. Describe your edit first.")
    check_job_limits(s, user, "export")
    e = Export(user_id=user.id, project_id=p.id, version=number, preset=preset)
    s.add(e)
    s.flush()
    job = jobs.enqueue(s, user_id=user.id, project_id=p.id, kind="export", payload={"export_id": e.id},
                       message="Waiting to export")
    e.job_id = job.id
    return e


def _new_version(s: Session, p: Project, plan: EditPlan, prompt: str, summary: list[str]) -> PlanVersion:
    number = (max((v.number for v in p.versions), default=0)) + 1
    v = PlanVersion(project_id=p.id, number=number, parent=p.current_version, plan=plan.model_dump(), prompt=prompt,
                    summary=summary)
    s.add(v)
    p.versions.append(v)
    p.current_version = number
    s.flush()
    return v


def _say(s: Session, p: Project, role: str, text: str, data: dict | None = None) -> Message:
    m = Message(project_id=p.id, role=role, text=text, data=data or {})
    s.add(m)
    s.flush()
    return m


def _msg_out(m: Message) -> dict:
    return {"id": m.id, "role": m.role, "text": m.text, "data": m.data,
            "created_at": m.created_at.isoformat() if m.created_at else None}


@router.post("/projects/{pid}/chat")
def chat(pid: str, body: ChatIn, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    limiter.hit(f"chat:{user.id}", 40, 600)
    p = own_project(s, user, pid)
    pending = [a for a in p.assets if a.status in ("uploaded", "analyzing")]
    ready_media = [a for a in p.assets if a.status == "ready" and a.kind in ("video", "image")]
    user_msg = _say(s, p, "user", body.message.strip(), {"scope_asset_id": body.scope_asset_id})
    s.commit()  # don't hold a write lock while the planner thinks (workers write progress meanwhile)
    if not ready_media:
        text = (f"I'm still analysing your footage ({len(pending)} file(s) to go). I'll be ready in a moment."
                if pending else "Upload some video clips first, then tell me what you'd like.")
        reply = _say(s, p, "assistant", text, {"kind": "info"})
        return {"messages": [_msg_out(user_msg), _msg_out(reply)]}

    scope = body.scope_asset_id if body.scope_asset_id and any(a.id == body.scope_asset_id for a in p.assets) else None
    index = services.project_index(s, p)
    cur_v, plan = _current(p)
    tracks = music.load()
    track_titles = music.titles()
    titles = {a.id: a.filename for a in p.assets}
    for a in p.assets:
        if a.kind == "audio":
            track_titles[f"asset:{a.id}"] = f'your track "{a.filename}"'
    history = [{"role": m.role, "text": m.text[:300]} for m in p.messages[-8:-1]]
    ctx_holder: dict = {}

    def beats(track: str) -> list[float]:
        return services.beats_for(s, p, track)

    def validate(res: PlannerResult) -> None:
        if res.question:
            return
        ops = parse_ops(res.ops)
        ctx = Context(index, beats_for=beats, pick_track=music.pick, scope_asset=scope)
        base = plan
        new_plan = apply_ops(base, ops, ctx) if ops else base
        act = res.action or {}
        if act.get("type") == "revert" and not any(v.number == act.get("version") for v in p.versions):
            raise OpError(f"there is no version {act.get('version')}")
        if act.get("type") == "export" and act.get("preset") not in services.EXPORT_PRESETS:
            raise OpError("unknown export preset")
        if ops and not new_plan.segments:
            raise OpError("that edit would leave nothing in the video")
        ctx_holder.update(plan=new_plan, notes=ctx.notes, ops=ops)

    versions_brief = [{"v": v.number, "prompt": v.prompt[:80],
                       "duration": fmt_t(EditPlan.model_validate(v.plan).total_duration())} for v in p.versions]
    req = PlannerRequest(message=body.message.strip(), plan=plan, index=index, version=p.current_version,
                         versions=versions_brief, tracks=tracks, history=history, scope_asset=scope)
    try:
        res = plan_request(req, validate)
    except OpError as e:
        reply = _say(s, p, "assistant", str(e), {"kind": "error"})
        return {"messages": [_msg_out(user_msg), _msg_out(reply)]}
    except Exception as e:  # noqa: BLE001 - planner process problems shouldn't 500 the UI
        log.exception("planner crashed")
        reply = _say(s, p, "assistant", f"The AI planner isn't responding right now ({str(e)[:120]}). "
                     "Simple commands like 'make it vertical' or 'add captions' still work.", {"kind": "error"})
        return {"messages": [_msg_out(user_msg), _msg_out(reply)]}

    data: dict = {"source": res.source, "planner_seconds": res.seconds}
    if res.question:
        data.update(kind="question", question=res.question)
        reply = _say(s, p, "assistant", res.reply or res.question.get("text", ""), data)
        return {"messages": [_msg_out(user_msg), _msg_out(reply)]}

    act = res.action or {}
    lines: list[str] = []
    new_plan: EditPlan | None = ctx_holder.get("plan") if res.ops else None
    if new_plan is not None:
        summary = summarize(plan, new_plan, track_titles) + [n[0].upper() + n[1:] for n in ctx_holder.get("notes", [])]
        v = _new_version(s, p, new_plan, body.message.strip(), summary)
        data.update(kind="edit", version=v.number, previous=v.parent, summary=summary)
        lines.append(res.reply or "Done.")
    t = act.get("type")
    if t == "undo":
        target = cur_v.parent if cur_v else 0
        if not target:
            lines.append("There's nothing to undo yet.")
        else:
            p.current_version = target
            data.update(kind="undo", version=target, previous=cur_v.number if cur_v else 0,
                        summary=[f"Back to v{target}" + (f" (undid: “{cur_v.prompt[:60]}”)" if cur_v else "")])
            lines.append(res.reply or f"Undone. You're back on version {target}.")
    elif t == "redo":
        child = max((v for v in p.versions if v.parent == p.current_version), key=lambda v: v.number, default=None)
        if not child:
            lines.append("There's nothing to redo.")
        else:
            data.update(kind="redo", version=child.number, previous=p.current_version,
                        summary=[f"Forward to v{child.number}: “{child.prompt[:60]}”"])
            p.current_version = child.number
            lines.append(res.reply or f"Redone: version {child.number}.")
    elif t == "revert":
        n = int(act["version"])
        data.update(kind="revert", version=n, previous=p.current_version, summary=[f"Switched to v{n}"])
        p.current_version = n
        lines.append(res.reply or f"Switched to version {n}.")
    elif t == "export":
        e = _queue_export(s, user, p, p.current_version, act["preset"])
        data.update(export_id=e.id, export_preset=e.preset, export_job=e.job_id)
        if "kind" not in data:
            data["kind"] = "export"
        lines.append((res.reply if not res.ops else "") or
                     f"Exporting version {p.current_version} for {services.EXPORT_PRESETS[e.preset]['label']}. "
                     "It'll appear under Exports when it's done.")
    if not lines:
        lines.append(res.reply or "Done.")
    preview_job = _queue_preview(s, user, p, p.current_version)
    if preview_job:
        data["preview_job"] = preview_job.id
    reply = _say(s, p, "assistant", " ".join(dict.fromkeys(lines)), data)
    return {"messages": [_msg_out(user_msg), _msg_out(reply)], "current_version": p.current_version}


@router.post("/projects/{pid}/versions/{n}/activate")
def activate_version(pid: str, n: int, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    if not any(v.number == n for v in p.versions):
        raise HTTPException(404, "No such version")
    p.current_version = n
    job = _queue_preview(s, user, p, n)
    return {"current_version": n, "preview_job": job.id if job else None}


@router.post("/projects/{pid}/versions/{n}/render")
def render_preview(pid: str, n: int, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    job = _queue_preview(s, user, p, n)
    return {"job": job_out(job) if job else None}


@router.get("/projects/{pid}/versions/{n}")
def get_version(pid: str, n: int, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    v = next((v for v in p.versions if v.number == n), None)
    if not v:
        raise HTTPException(404, "No such version")
    return version_out(v, p) | {"plan": v.plan}


@router.post("/projects/{pid}/export")
def export(pid: str, body: ExportIn, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    e = _queue_export(s, user, p, body.version or p.current_version, body.preset)
    return export_out(e, p.name)


@router.delete("/exports/{eid}")
def delete_export(eid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    e = s.get(Export, eid)
    if not e or e.user_id != user.id:
        raise HTTPException(404, "Export not found")
    for k in (e.key, e.thumb_key):
        if k:
            storage.delete_prefix(k)
    s.delete(e)
    return {"ok": True}


@router.post("/jobs/{jid}/cancel")
def cancel_job(jid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    j = own_job(s, user, jid)
    if j.status == "queued":
        j.status, j.message = "canceled", "Canceled"
        jobs._on_fail(j, "canceled")
    elif j.status == "running":
        j.cancel_requested = True
    return job_out(j)


@router.get("/jobs/{jid}")
def get_job(jid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    return job_out(own_job(s, user, jid))


def _snapshot(user_id: str, pid: str) -> dict:
    with session_scope() as s:
        p = s.get(Project, pid)
        if not p or p.user_id != user_id:
            return {"gone": True}
        active = s.scalars(select(Job).where(Job.project_id == pid, Job.status.in_(("queued", "running")))).all()
        last = s.scalar(select(func.max(Job.finished_at)).where(Job.project_id == pid))
        return {"jobs": [job_out(j) for j in active], "last_finished": last.isoformat() if last else None,
                "assets": {a.id: a.status for a in p.assets}, "current_version": p.current_version}


@router.get("/projects/{pid}/events")
async def events(pid: str, request: Request, user: User = Depends(current_user)) -> StreamingResponse:
    """Server-sent events: job progress and status changes for one project."""
    uid = user.id
    with session_scope() as s:
        p = s.get(Project, pid)
        if not p or p.user_id != uid:
            raise HTTPException(404, "Project not found")

    async def gen():
        last = None
        idle = 0
        while True:
            if await request.is_disconnected():
                break
            snap = await run_in_threadpool(_snapshot, uid, pid)
            payload = json.dumps(snap, separators=(",", ":"))
            if payload != last:
                yield f"data: {payload}\n\n"
                last = payload
                idle = 0
            else:
                idle += 1
                if idle % 30 == 0:
                    yield ": ping\n\n"
            if snap.get("gone"):
                break
            await asyncio.sleep(0.6 if snap.get("jobs") else 1.5)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
