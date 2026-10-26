"""Shared helpers: ownership checks (every project/asset/export access goes through these) and serializers."""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import services
from ..config import settings
from ..db import Asset, Export, Job, PlanVersion, Project, User, now
from ..plan.schema import EditPlan
from ..storage import storage


def own_project(s: Session, user: User, project_id: str) -> Project:
    p = s.get(Project, project_id)
    if not p or p.user_id != user.id:
        raise HTTPException(404, "Project not found")  # 404, not 403: don't reveal it exists
    return p


def own_asset(s: Session, user: User, asset_id: str) -> Asset:
    a = s.get(Asset, asset_id)
    if not a or a.user_id != user.id:
        raise HTTPException(404, "Clip not found")
    return a


def own_export(s: Session, user: User, export_id: str) -> Export:
    e = s.get(Export, export_id)
    if not e or e.user_id != user.id:
        raise HTTPException(404, "Export not found")
    return e


def own_job(s: Session, user: User, job_id: str) -> Job:
    j = s.get(Job, job_id)
    if not j or j.user_id != user.id:
        raise HTTPException(404, "Job not found")
    return j


def iso(d: datetime | None) -> str | None:
    return d.isoformat() if d else None


def asset_out(a: Asset) -> dict:
    return {
        "id": a.id, "filename": a.filename, "kind": a.kind, "status": a.status, "error": a.error,
        "duration": a.duration, "width": a.width, "height": a.height, "fps": a.fps, "has_audio": a.has_audio,
        "flags": a.flags or [], "size_bytes": a.size_bytes, "position": a.position,
        "thumb": f"/api/assets/{a.id}/thumb" if storage.exists(services.thumb_key(a)) else None,
        "proxy": f"/api/assets/{a.id}/proxy" if a.status == "ready" and a.kind == "video" else None,
    }


def job_out(j: Job) -> dict:
    return {"id": j.id, "kind": j.kind, "status": j.status, "progress": j.progress, "message": j.message,
            "error": j.error if j.status == "failed" else "", "payload": j.payload, "result": j.result,
            "created_at": iso(j.created_at), "started_at": iso(j.started_at), "finished_at": iso(j.finished_at)}


def version_out(v: PlanVersion, project: Project) -> dict:
    plan = EditPlan.model_validate(v.plan)
    return {"number": v.number, "parent": v.parent, "prompt": v.prompt, "summary": v.summary,
            "duration": plan.total_duration(), "segments": len(plan.segments), "aspect": plan.reframe.aspect,
            "preview": f"/api/projects/{project.id}/versions/{v.number}/preview"
            if v.preview_key and storage.exists(v.preview_key) else None,
            "created_at": iso(v.created_at)}


def export_out(e: Export, project_name: str = "") -> dict:
    return {"id": e.id, "project_id": e.project_id, "project_name": project_name, "version": e.version,
            "preset": e.preset, "preset_label": services.EXPORT_PRESETS.get(e.preset, {}).get("label", e.preset),
            "status": e.status, "duration": e.duration, "width": e.width, "height": e.height,
            "size_bytes": e.size_bytes, "render_seconds": e.render_seconds, "created_at": iso(e.created_at),
            "file": f"/api/exports/{e.id}/file" if e.status == "done" else None,
            "thumb": f"/api/exports/{e.id}/thumb" if e.status == "done" and e.thumb_key else None,
            "job_id": e.job_id}


def check_job_limits(s: Session, user: User, kind: str) -> None:
    active = s.scalar(select(func.count()).select_from(Job).where(
        Job.user_id == user.id, Job.status.in_(("queued", "running")), Job.kind == kind))
    if kind != "analyze" and active >= settings.max_active_jobs_per_user:
        raise HTTPException(429, "You already have several renders running. Wait for them to finish.")
    if kind in ("preview", "export"):
        since = now() - timedelta(days=1)
        done = s.scalars(select(Job).where(Job.user_id == user.id, Job.kind.in_(("preview", "export")),
                                           Job.created_at >= since, Job.status == "done")).all()
        minutes = sum(float((j.result or {}).get("duration", 0)) for j in done) / 60
        if minutes >= settings.max_render_minutes_per_day:
            raise HTTPException(429, f"Daily render limit reached ({settings.max_render_minutes_per_day:.0f} min). "
                                     "Try again tomorrow.")
