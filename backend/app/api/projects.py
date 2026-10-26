"""Projects, uploads, files, dashboard."""
from __future__ import annotations

import logging
import re
import shutil

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import jobs, music, services
from ..config import settings
from ..db import Asset, Export, Job, PlanVersion, Project, User, get_session
from ..media import ffmpeg as ff
from ..plan.schema import EditPlan
from ..security import client_ip, current_user, limiter
from ..storage import TooLarge, asset_prefix, project_prefix, storage
from .common import (asset_out, export_out, iso, job_out, own_asset, own_export, own_project, version_out)

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["projects"])


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)


def project_card(s: Session, p: Project) -> dict:
    thumb = None
    for a in p.assets:
        if a.status == "ready" and a.kind in ("video", "image") and storage.exists(services.thumb_key(a)):
            thumb = f"/api/assets/{a.id}/thumb"
            break
    duration = 0.0
    if p.current_version:
        v = next((v for v in p.versions if v.number == p.current_version), None)
        if v:
            duration = EditPlan.model_validate(v.plan).total_duration()
    exports = s.scalar(select(func.count()).select_from(Export).where(Export.project_id == p.id,
                                                                      Export.status == "done"))
    return {"id": p.id, "name": p.name, "created_at": iso(p.created_at), "updated_at": iso(p.updated_at),
            "clips": len(p.assets), "ready": sum(1 for a in p.assets if a.status == "ready"),
            "analyzing": sum(1 for a in p.assets if a.status in ("uploaded", "analyzing")),
            "versions": len(p.versions), "current_version": p.current_version, "duration": duration,
            "exports": exports, "thumb": thumb,
            "raw_seconds": round(sum(a.duration for a in p.assets if a.kind == "video"), 1)}


@router.get("/dashboard")
def dashboard(user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    projects = s.scalars(select(Project).where(Project.user_id == user.id).order_by(Project.updated_at.desc())).all()
    exports = s.scalars(select(Export).where(Export.user_id == user.id).order_by(Export.created_at.desc())
                        .limit(24)).all()
    names = {p.id: p.name for p in projects}
    done = [e for e in exports if e.status == "done"]
    active = s.scalars(select(Job).where(Job.user_id == user.id, Job.status.in_(("queued", "running")))).all()
    raw = sum(a.duration for p in projects for a in p.assets if a.kind == "video")
    return {
        "stats": {
            "projects": len(projects), "clips": sum(len(p.assets) for p in projects),
            "raw_minutes": round(raw / 60, 1), "exports": len(done),
            "exported_minutes": round(sum(e.duration for e in done) / 60, 1),
            "storage_bytes": storage.usage(f"users/{user.id}"),
            "storage_limit": settings.max_user_storage_bytes,
            "avg_render_seconds": round(sum(e.render_seconds for e in done) / len(done), 1) if done else 0,
        },
        "projects": [project_card(s, p) for p in projects],
        "exports": [export_out(e, names.get(e.project_id, "")) for e in exports],
        "jobs": [job_out(j) for j in active],
        "system": {"ffmpeg": ff.available(), "planner": settings.planner,
                   "music_tracks": len(music.load())},
    }


@router.get("/projects")
def list_projects(user: User = Depends(current_user), s: Session = Depends(get_session)) -> list[dict]:
    ps = s.scalars(select(Project).where(Project.user_id == user.id).order_by(Project.updated_at.desc())).all()
    return [project_card(s, p) for p in ps]


@router.post("/projects")
def create_project(body: ProjectIn, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    count = s.scalar(select(func.count()).select_from(Project).where(Project.user_id == user.id))
    if count >= 200:
        raise HTTPException(400, "Project limit reached")
    p = Project(user_id=user.id, name=body.name.strip())
    s.add(p)
    s.flush()
    return project_card(s, p)


@router.get("/projects/{pid}")
def get_project(pid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    current = next((v for v in p.versions if v.number == p.current_version), None)
    plan = EditPlan.model_validate(current.plan) if current else EditPlan()
    names = {a.id: a.filename for a in p.assets}
    timeline = [{"id": seg.id, "asset_id": seg.asset_id, "clip": names.get(seg.asset_id, "deleted clip"),
                 "start": seg.start, "end": seg.end, "speed": seg.speed, "muted": seg.muted, "note": seg.note,
                 "out_start": round(t0, 3), "duration": round(seg.duration, 3),
                 "thumb": f"/api/assets/{seg.asset_id}/thumb"} for seg, t0 in plan.timeline()]
    jobs_q = s.scalars(select(Job).where(Job.project_id == p.id).order_by(Job.created_at.desc()).limit(30)).all()
    exports = s.scalars(select(Export).where(Export.project_id == p.id).order_by(Export.created_at.desc())).all()
    return {
        "project": project_card(s, p),
        "assets": [asset_out(a) for a in p.assets],
        "versions": [version_out(v, p) for v in p.versions],
        "current_version": p.current_version,
        "plan": plan.model_dump(),
        "timeline": timeline,
        "total_duration": plan.total_duration(),
        "messages": [{"id": m.id, "role": m.role, "text": m.text, "data": m.data, "created_at": iso(m.created_at)}
                     for m in p.messages[-200:]],
        "jobs": [job_out(j) for j in jobs_q],
        "exports": [export_out(e, p.name) for e in exports],
        "presets": [{"id": k, **v} for k, v in services.EXPORT_PRESETS.items()],
        "music": [{"id": t["id"], "title": t["title"], "moods": t.get("moods", []), "bpm": t.get("bpm")}
                  for t in music.load()],
    }


@router.patch("/projects/{pid}")
def rename_project(pid: str, body: ProjectIn, user: User = Depends(current_user),
                   s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    p.name = body.name.strip()
    return project_card(s, p)


@router.delete("/projects/{pid}")
def delete_project(pid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    p = own_project(s, user, pid)
    for j in s.scalars(select(Job).where(Job.project_id == p.id, Job.status.in_(("queued", "running")))).all():
        j.cancel_requested = True
        if j.status == "queued":
            j.status = "canceled"
    asset_ids = [a.id for a in p.assets]
    s.delete(p)
    s.flush()
    for aid in asset_ids:
        storage.delete_prefix(asset_prefix(user.id, aid))
    storage.delete_prefix(project_prefix(user.id, pid))
    return {"ok": True}


# ------------------------------------------------------------------ uploads

SAFE_NAME = re.compile(r"[^\w.\- ()]+")


@router.post("/projects/{pid}/assets")
def upload_asset(pid: str, file: UploadFile, request: Request, user: User = Depends(current_user),
                 s: Session = Depends(get_session)) -> dict:
    declared = int(request.headers.get("content-length") or 0)
    if declared > settings.max_upload_bytes + 1024 * 1024:
        raise HTTPException(413, f"File too large (max {settings.max_upload_bytes // 1024**2} MB)")
    limiter.hit(f"upload:{user.id}", 120, 3600)
    limiter.hit(f"upload-ip:{client_ip(request)}", 240, 3600)
    p = own_project(s, user, pid)
    if len(p.assets) >= settings.max_assets_per_project:
        raise HTTPException(400, f"A project can hold up to {settings.max_assets_per_project} files")
    if storage.usage(f"users/{user.id}") > settings.max_user_storage_bytes:
        raise HTTPException(400, "Your storage is full. Delete a project to make room.")
    name = SAFE_NAME.sub("_", (file.filename or "upload").split("/")[-1].split("\\")[-1])[:200] or "upload"
    a = Asset(project_id=p.id, user_id=user.id, filename=name, position=len(p.assets), status="uploaded")
    s.add(a)
    s.flush()
    key = services.original_key(a)
    try:
        size = storage.write_stream(key, file.file, settings.max_upload_bytes)
    except TooLarge:
        s.delete(a)
        storage.delete_prefix(asset_prefix(user.id, a.id))
        raise HTTPException(413, f"File too large (max {settings.max_upload_bytes // 1024**2} MB)")
    # identify by content, never by extension
    try:
        pr = ff.probe(storage.local_path(key))
        if pr.kind == "video" and (pr.width < 64 or pr.height < 64):
            raise ff.FFmpegError("video is too small")
        if pr.kind != "image" and pr.duration > settings.max_asset_seconds:
            raise ff.FFmpegError(f"longer than {settings.max_asset_seconds / 60:.0f} minutes")
        if pr.kind != "image" and pr.duration < 0.3:
            raise ff.FFmpegError("shorter than 0.3 seconds")
    except ff.FFmpegError as e:
        s.delete(a)
        storage.delete_prefix(asset_prefix(user.id, a.id))
        raise HTTPException(415, f"{name}: not a usable video, audio or image file ({e})")
    a.size_bytes, a.kind, a.duration = size, pr.kind, pr.duration
    a.width, a.height, a.has_audio, a.fps = pr.width, pr.height, pr.has_audio, pr.fps
    job = jobs.enqueue(s, user_id=user.id, project_id=p.id, kind="analyze", payload={"asset_id": a.id},
                       message="Waiting to analyse")
    p.updated_at = a.created_at
    return {"asset": asset_out(a), "job": job_out(job)}


@router.delete("/assets/{aid}")
def delete_asset(aid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    a = own_asset(s, user, aid)
    for j in s.scalars(select(Job).where(Job.kind == "analyze", Job.status.in_(("queued", "running")))).all():
        if (j.payload or {}).get("asset_id") == a.id:
            j.cancel_requested = True
    s.delete(a)
    storage.delete_prefix(asset_prefix(user.id, aid))
    return {"ok": True}


@router.get("/assets/{aid}")
def asset_detail(aid: str, user: User = Depends(current_user), s: Session = Depends(get_session)) -> dict:
    a = own_asset(s, user, aid)
    idx = services.load_asset_index(a)
    out = asset_out(a)
    if idx:
        out["sentences"] = [s_.model_dump() for s_ in idx.sentences]
        out["shots"] = [{"start": sh.start, "end": sh.end, "score": sh.score, "flags": sh.flags} for sh in idx.shots]
        out["language"] = idx.language
        out["speech_ratio"] = idx.speech_ratio
        out["bpm"] = idx.bpm
    return out


# ------------------------------------------------------------------ files (all access-checked)

def _send(path_key: str, media: str, download_name: str | None = None) -> FileResponse:
    if not path_key or not storage.exists(path_key):
        raise HTTPException(404, "Not ready yet")
    headers = {"Cache-Control": "private, max-age=3600"}
    return FileResponse(storage.local_path(path_key), media_type=media, headers=headers,
                        filename=download_name, content_disposition_type="attachment" if download_name else "inline")


@router.get("/assets/{aid}/thumb")
def asset_thumb(aid: str, user: User = Depends(current_user), s: Session = Depends(get_session)):
    return _send(services.thumb_key(own_asset(s, user, aid)), "image/jpeg")


@router.get("/assets/{aid}/proxy")
def asset_proxy(aid: str, user: User = Depends(current_user), s: Session = Depends(get_session)):
    return _send(services.proxy_key(own_asset(s, user, aid)), "video/mp4")


@router.get("/projects/{pid}/versions/{n}/preview")
def version_preview(pid: str, n: int, user: User = Depends(current_user), s: Session = Depends(get_session)):
    p = own_project(s, user, pid)
    v = s.scalars(select(PlanVersion).where(PlanVersion.project_id == p.id, PlanVersion.number == n)).first()
    if not v:
        raise HTTPException(404, "No such version")
    return _send(v.preview_key, "video/mp4")


@router.get("/exports/{eid}/file")
def export_file(eid: str, user: User = Depends(current_user), s: Session = Depends(get_session)):
    e = own_export(s, user, eid)
    p = s.get(Project, e.project_id)
    stem = re.sub(r"[^\w\-]+", "-", (p.name if p else "video")).strip("-")[:60] or "video"
    return _send(e.key, "video/mp4", f"{stem}-v{e.version}-{e.preset}.mp4")


@router.get("/exports/{eid}/watch")
def export_watch(eid: str, user: User = Depends(current_user), s: Session = Depends(get_session)):
    return _send(own_export(s, user, eid).key, "video/mp4")


@router.get("/exports/{eid}/thumb")
def export_thumb(eid: str, user: User = Depends(current_user), s: Session = Depends(get_session)):
    return _send(own_export(s, user, eid).thumb_key, "image/jpeg")


@router.get("/music/{track_id}")
def music_file(track_id: str, user: User = Depends(current_user)):
    path = music.path_for(track_id)
    if not path:
        raise HTTPException(404, "No such track")
    return FileResponse(path, media_type="audio/wav")


def disk_free() -> int:
    return shutil.disk_usage(settings.data_dir).free
