"""Dashboard, projects and uploads."""
from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import jobs, music, samples, services
from ..config import TERMS_VERSION, settings
from ..media import fetch
from ..media import ffmpeg as ff
from ..plan.schema import EditPlan
from ..plan.styles import STYLES
from ..plan.trends import style_view
from ..plans import limits_for
from ..security import client_ip, current_user, limiter
from ..store import ASSETS, EXPORTS, MESSAGES, PROJECTS, db, new_id, newest, now_iso
from ..storage import ORIGINAL_PREFIXES, asset_prefix, original_key, storage
from .account import delete_project_data
from .common import (active_jobs, asset_out, media_url, export_out, job_out, own_asset, own_project, today, user_storage_bytes,
                     version_out)
from .media import local_upload_url

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["projects"])
SAFE_NAME = re.compile(r"[^\w.\- ()]+")
ALLOWED_TYPES = re.compile(r"^(video|audio|image)/[\w.+-]+$")


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    style: str | None = Field(None, max_length=30)


def project_card(p: dict, assets: list[dict] | None = None) -> dict:
    assets = services.project_assets(p["id"]) if assets is None else assets
    thumb = next((asset_out(a)["thumb"] for a in assets
                  if a.get("status") == "ready" and a.get("kind") in ("video", "image")), None)
    duration, aspect = 0.0, None
    if p.get("current_version"):
        v = services.get_version(p["id"], p["current_version"])
        if v:
            plan = EditPlan.model_validate(v["plan"])
            duration, aspect = plan.total_duration(), plan.reframe.aspect
            poster = (v.get("preview_key") or "").replace(".mp4", ".jpg")
            if poster and storage.exists(poster):  # the edit itself says more than its first raw clip
                thumb = media_url("vposter", v["id"], v["uid"])
    return {"id": p["id"], "name": p["name"], "created_at": p["created_at"], "updated_at": p.get("updated_at"),
            "clips": len(assets), "ready": sum(1 for a in assets if a.get("status") == "ready"),
            "analyzing": sum(1 for a in assets if a.get("status") in ("uploading", "uploaded", "analyzing")),
            "versions": p.get("version_count", 0), "current_version": p.get("current_version", 0),
            "duration": duration, "exports": p.get("export_count", 0), "thumb": thumb, "style": p.get("style"),
            "aspect": aspect, "sample": bool(p.get("sample")),
            "raw_seconds": round(sum(a.get("duration", 0) for a in assets if a.get("kind") == "video"), 1)}


@router.get("/dashboard")
def dashboard(u: dict = Depends(current_user)) -> dict:
    projects = newest(db().query(PROJECTS, uid=u["id"]), key="updated_at")
    names = {p["id"]: p["name"] for p in projects}
    every_export = db().query(EXPORTS, uid=u["id"])
    exports = newest(every_export, limit=24)
    done = [e for e in exports if e["status"] == "done"]
    cards = [project_card(p) for p in projects]
    month = now_iso()[:7]
    return {
        "videos_this_month": sum(1 for e in every_export if e.get("status") == "done"
                                 and (e.get("finished_at") or e.get("created_at") or "")[:7] == month),
        "make_another": make_another(u, projects),
        "stats": {
            "projects": len(projects), "clips": sum(c["clips"] for c in cards),
            "raw_minutes": round(sum(c["raw_seconds"] for c in cards) / 60, 1), "exports": len(done),
            "exported_minutes": round(sum(e.get("duration", 0) for e in done) / 60, 1),
            "storage_bytes": user_storage_bytes(u["id"]), "storage_limit": limits_for(u).storage_bytes,
            "avg_render_seconds": round(sum(e.get("render_seconds", 0) for e in done) / len(done), 1) if done else 0,
        },
        "projects": cards,
        "exports": [export_out(e, names.get(e["project_id"], "")) for e in exports],
        "jobs": [job_out(j) for j in active_jobs(uid=u["id"])],
        "system": {"ffmpeg": ff.available(),
                   "planner": "credits" if settings.anthropic_key else settings.planner,
                   "music_tracks": len(music.load()),
                   "backend": settings.backend},
    }


def make_another(u: dict, projects: list[dict]) -> dict | None:
    """The "Make another" card: a new project in the style of their last real video; the brand kit is the
    account's, so it comes along on its own."""
    last = next((p for p in projects if p.get("current_version") and not p.get("sample")), None)
    if not last:
        return None
    styled = next((p for p in projects if p.get("style") in STYLES and not p.get("sample")), None)
    style = STYLES[styled["style"]] if styled else None
    b = u.get("brand") or {}
    return {"from": last["name"], "style": style.id if style else None, "style_name": style.name if style else None,
            "brand": bool(b.get("logo_at") or b.get("color"))}


@router.get("/projects")
def list_projects(u: dict = Depends(current_user)) -> list[dict]:
    return [project_card(p) for p in newest(db().query(PROJECTS, uid=u["id"]), key="updated_at")]


def _room_for_project(u: dict) -> None:
    limiter.hit(f"newproj:{u['id']}", 30, 3600)
    if len(db().query(PROJECTS, uid=u["id"])) >= 50:
        raise HTTPException(400, "Accounts can have up to 50 projects. Delete one to make room.")


@router.post("/projects/sample")
def create_sample_project(u: dict = Depends(current_user)) -> dict:
    """One tap: a project with SEKT's sample footage, already analysed. Every plan; no upload, no wait."""
    _room_for_project(u)
    lim = limits_for(u)
    need = sum(a.get("size_bytes", 0) for a in samples.template_assets())
    if user_storage_bytes(u["id"]) + need > lim.storage_bytes:
        raise HTTPException(400, "Your storage is full. Delete a project to make room for the sample footage.")
    try:
        p = samples.clone(u, lim.original_retention_days)
    except samples.SampleUnavailable:
        raise HTTPException(503, "The sample footage isn't available right now. Upload a few clips of your own "
                                 "instead.") from None
    return project_card(p)


@router.post("/projects")
def create_project(body: ProjectIn, u: dict = Depends(current_user)) -> dict:
    _room_for_project(u)
    p = db().put(PROJECTS, new_id(), {"uid": u["id"], "name": body.name.strip(), "created_at": now_iso(),
                                      "updated_at": now_iso(), "current_version": 0, "version_count": 0,
                                      "export_count": 0, "style": body.style if body.style in STYLES else None})
    return project_card(p, [])


@router.get("/projects/{pid}")
def get_project(pid: str, u: dict = Depends(current_user)) -> dict:
    p = own_project(u, pid)
    lim = limits_for(u)
    assets = services.project_assets(pid)
    versions = services.project_versions(pid)
    current = next((v for v in versions if v["number"] == p.get("current_version")), None)
    plan = EditPlan.model_validate(current["plan"]) if current else EditPlan()
    thumbs = {a["id"]: asset_out(a)["thumb"] for a in assets}
    names = {a["id"]: a["filename"] for a in assets}
    timeline = [{"id": seg.id, "asset_id": seg.asset_id, "clip": names.get(seg.asset_id, "deleted clip"),
                 "start": seg.start, "end": seg.end, "speed": seg.speed, "muted": seg.muted, "volume": seg.volume, "note": seg.note, "hold": seg.hold,
                 "out_start": round(t0, 3), "duration": round(seg.duration, 3), "thumb": thumbs.get(seg.asset_id)}
                for seg, t0 in plan.timeline()]
    exports = newest(db().query(EXPORTS, project_id=pid))
    return {
        "project": project_card(p, assets), "assets": [asset_out(a) for a in assets],
        "versions": [version_out(v) for v in versions], "current_version": p.get("current_version", 0),
        "plan": plan.model_dump(), "timeline": timeline, "total_duration": plan.total_duration(),
        "messages": [{k: m.get(k) for k in ("id", "role", "text", "data", "created_at")}
                     for m in sorted(db().query(MESSAGES, project_id=pid), key=lambda m: m["created_at"])[-200:]],
        "jobs": [job_out(j) for j in active_jobs(project_id=pid)],
        "exports": [export_out(e, p["name"]) for e in exports],
        "presets": [{"id": k, **v} for k, v in services.EXPORT_PRESETS.items()],
        "music": [{"id": t["id"], "title": t["title"], "moods": t.get("moods", []), "bpm": t.get("bpm"),
                   "genre": t.get("genre"), "energy": t.get("energy"), "duration": t.get("duration"),
                   "url": f"/api/music/{t['id']}"} for t in music.load()],
        "reference": bool(p.get("reference")),
        "reference_style": style_view(p["reference"]) if p.get("reference") else None,
        "limits": {"max_upload_mb": lim.max_upload_bytes // 1024**2,
                   "max_asset_minutes": lim.max_asset_seconds / 60,
                   "raw_minutes_per_day": lim.raw_minutes_per_day,
                   "original_retention_days": lim.original_retention_days,
                   "versions_kept": lim.versions_kept},
    }


@router.get("/projects/{pid}/status")
def project_status(pid: str, u: dict = Depends(current_user)) -> dict:
    """Cheap poll target: active jobs only (the UI reloads the full project when something finishes)."""
    p = own_project(u, pid)
    return {"jobs": [job_out(j) for j in active_jobs(project_id=pid)], "last_job_at": p.get("last_job_at"),
            "current_version": p.get("current_version", 0), "agent_status": p.get("agent_status")}


@router.patch("/projects/{pid}")
def rename_project(pid: str, body: ProjectIn, u: dict = Depends(current_user)) -> dict:
    p = own_project(u, pid)
    db().update(PROJECTS, pid, {"name": body.name.strip(), "updated_at": now_iso()})
    p["name"] = body.name.strip()
    return project_card(p)


@router.delete("/projects/{pid}")
def delete_project(pid: str, u: dict = Depends(current_user)) -> dict:
    own_project(u, pid)
    delete_project_data(u["id"], pid)
    return {"ok": True}


# ------------------------------------------------------------------ uploads: init -> PUT to storage -> complete

class UploadInit(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0)
    content_type: str = Field(max_length=100)
    rights_confirmed: bool
    role: Literal["footage", "reference"] = "footage"  # reference: studied for its style, then deleted


@router.post("/projects/{pid}/assets/init")
def upload_init(pid: str, body: UploadInit, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"upload:{u['id']}", 120, 3600)
    own_project(u, pid)
    if not body.rights_confirmed:
        raise HTTPException(400, "Please confirm you have the rights to this footage and consent from the people "
                                 "in it.")
    lim = limits_for(u)
    if body.size > lim.max_upload_bytes:
        raise HTTPException(413, f"File too large (limit {lim.max_upload_bytes // 1024**2} MB per file)")
    ctype = body.content_type or "application/octet-stream"
    if not ALLOWED_TYPES.match(ctype):
        raise HTTPException(415, "Only video, audio and image files can be uploaded.")
    existing = services.project_assets(pid)
    if len(existing) >= settings.max_assets_per_project:
        raise HTTPException(400, f"A project can hold up to {settings.max_assets_per_project} files")
    if user_storage_bytes(u["id"]) + body.size > lim.storage_bytes:
        raise HTTPException(400, f"Your storage ({lim.storage_bytes / 1024**3:.0f} GB) is full. "
                                 "Delete a project to make room.")
    name = SAFE_NAME.sub("_", body.filename.split("/")[-1].split("\\")[-1])[:200] or "upload"
    aid = new_id()
    a = db().put(ASSETS, aid, {
        "uid": u["id"], "project_id": pid, "position": len(existing), "filename": name,
        "kind": "audio" if ctype.startswith("audio/") else "image" if ctype.startswith("image/") else "video",
        "size_bytes": body.size, "content_type": ctype, "status": "uploading", "error": "", "duration": 0,
        "width": 0, "height": 0, "fps": 0, "has_audio": False, "flags": [], "created_at": now_iso(),
        "original_key": original_key(u["id"], aid, Path(name).suffix, lim.original_retention_days),
        "rights": {"confirmed": True, "at": now_iso(), "ip": client_ip(request), "terms_version": TERMS_VERSION},
        "role": body.role,
    })
    db().update(PROJECTS, pid, {"updated_at": now_iso()})
    headers = {"Content-Type": ctype}
    if storage.direct_upload:
        url = storage.signed_put(a["original_key"], ctype, max_bytes=body.size)  # exactly the size declared
        headers["x-goog-content-length-range"] = f"0,{body.size}"
    else:
        url = local_upload_url(aid, u["id"])
    origin = request.headers.get("origin")
    try:  # optional: older clients and local runs use the single PUT above
        resumable = storage.resumable_session(a["original_key"], ctype, body.size,
                                              origin if origin in settings.public_origins else None)
    except Exception:
        log.warning("resumable upload session failed for %s", aid, exc_info=True)
        resumable = None
    return {"asset": asset_out(a), "upload": {"method": "PUT", "url": url, "headers": headers,
                                              "direct": storage.direct_upload, "resumable": resumable}}


@router.post("/assets/{aid}/complete")
def upload_complete(aid: str, u: dict = Depends(current_user)) -> dict:
    if not db().get(ASSETS, aid):
        # the clip (or its project) was deleted while the bytes were still on their way: drop what just landed
        for pre in ORIGINAL_PREFIXES:
            for key, _ in storage.list_sizes(f"{pre}/{u['id']}"):
                if key.rsplit("/", 1)[-1].split(".", 1)[0] == aid:
                    storage.delete_prefix(key)
    a = own_asset(u, aid)
    if a["status"] != "uploading":
        return {"asset": asset_out(a)}
    key = a["original_key"]

    def reject(msg: str, code: int = 415):
        storage.delete_prefix(key)
        db().delete(ASSETS, aid)
        raise HTTPException(code, msg)

    if not storage.exists(key):
        reject("The upload didn't arrive. Please try again.", 400)
    size = storage.size(key)
    lim = limits_for(u)
    if size > lim.max_upload_bytes:
        reject(f"File too large (limit {lim.max_upload_bytes // 1024**2} MB)", 413)
    try:  # identify by content, never by extension
        pr = ff.probe(storage.local_path(key))
        if pr.kind == "video" and (pr.width < 64 or pr.height < 64):
            raise ff.FFmpegError("video is too small")
        # 8K video / 200-megapixel photos at most: bigger frames are decompression bombs, not footage
        if pr.width * pr.height > (210_000_000 if pr.kind == "image" else 8192 * 8192):
            raise ff.FFmpegError("resolution is too large")
        if pr.kind != "image" and pr.duration > lim.max_asset_seconds:
            raise ff.FFmpegError(f"longer than your plan's limit of {lim.max_asset_seconds / 60:.0f} minutes")
        if pr.kind != "image" and pr.duration < 0.3:
            raise ff.FFmpegError("shorter than 0.3 seconds")
    except ff.FFmpegError as e:
        reject(f"{a['filename']}: not a usable video, audio or image file ({e})")
    # raw-footage allowance per day (and per month on paid plans); keeps SEKT inside the free compute tier.
    # Only video counts: music and photos are cheap to analyse (beats only / one frame) and never transcribed.
    day = today()
    mine = [x for x in db().query(ASSETS, uid=u["id"])
            if x.get("status") != "uploading" and x["id"] != aid and x.get("kind", "video") == "video"
            and not x.get("sample")]  # SEKT's sample footage is on us
    used = sum(x.get("duration", 0) for x in mine if (x.get("created_at") or "").startswith(day))
    if pr.kind == "video" and (used + pr.duration) / 60 > lim.raw_minutes_per_day:
        reject(f"That would go over today's allowance of {lim.raw_minutes_per_day:.0f} minutes of raw "
               "footage. It resets at midnight UTC.", 429)
    if pr.kind == "video" and lim.raw_minutes_per_month is not None:
        month_used = sum(x.get("duration", 0) for x in mine if (x.get("created_at") or "").startswith(day[:7]))
        if (month_used + pr.duration) / 60 > lim.raw_minutes_per_month:
            reject(f"That would go over this month's allowance of {lim.raw_minutes_per_month:.0f} minutes of raw "
                   "footage.", 429)
    from datetime import datetime, timedelta, timezone
    expires = (datetime.now(timezone.utc) + timedelta(days=lim.original_retention_days)).date().isoformat()
    fields = {"status": "uploaded", "size_bytes": size, "kind": pr.kind, "duration": pr.duration,
              "width": pr.width, "height": pr.height, "has_audio": pr.has_audio, "fps": pr.fps,
              "original_expires": expires}
    db().update(ASSETS, aid, fields)
    a.update(fields)
    job = jobs.enqueue(uid=u["id"], project_id=a["project_id"], payload={"asset_id": aid},
                       kind="reference" if a.get("role") == "reference" else "analyze",
                       message="Waiting to analyse")
    return {"asset": asset_out(a), "job": job_out(job)}


class ReferenceLink(BaseModel):
    url: str = Field(min_length=4, max_length=2000)
    rights_confirmed: bool


@router.post("/projects/{pid}/reference-link")
def reference_link(pid: str, body: ReferenceLink, request: Request, u: dict = Depends(current_user)) -> dict:
    """Study a video from a link instead of an upload. The worker fetches it, so this only checks and queues."""
    limiter.hit(f"reflink:{u['id']}", 30, 86400)
    own_project(u, pid)
    if not body.rights_confirmed:
        raise HTTPException(400, "Please confirm you're allowed to have SEKT study this video.")
    try:
        url, site = fetch.clean_link(body.url)
    except fetch.LinkError as e:
        raise HTTPException(400, str(e)) from None
    if any(j["kind"] == "reference" for j in active_jobs(project_id=pid)):
        raise HTTPException(409, "SEKT is already studying a video here. Give it a moment.")
    lim = limits_for(u)
    job = jobs.enqueue(uid=u["id"], project_id=pid, kind="reference", message=f"Getting the video from {site}", payload={
        "link": url, "site": site, "max_seconds": lim.max_asset_seconds, "max_bytes": lim.max_upload_bytes,
        "rights": {"confirmed": True, "at": now_iso(), "ip": client_ip(request), "terms_version": TERMS_VERSION}})
    return {"job": job_out(job)}


class ReferencePicks(BaseModel):
    picked: list[str] = Field(min_length=1, max_length=20)


@router.post("/projects/{pid}/reference/picks")
def reference_picks(pid: str, body: ReferencePicks, u: dict = Depends(current_user)) -> dict:
    """Which parts of the studied video to copy. Every later “match the reference” keeps to these."""
    p = own_project(u, pid)
    dna = p.get("reference")
    if not dna:
        raise HTTPException(409, "Study a video first.")
    known = {f["id"] for f in style_view(dna)["features"]}
    if not set(body.picked) <= known:
        raise HTTPException(400, "Those choices don't match this video. Please reopen the list.")
    db().update(PROJECTS, pid, {"reference": {**dna, "picked": sorted(set(body.picked))}, "updated_at": now_iso()})
    return {"ok": True}


@router.delete("/assets/{aid}")
def delete_asset(aid: str, u: dict = Depends(current_user)) -> dict:
    a = own_asset(u, aid)
    for j in active_jobs(project_id=a["project_id"]):
        if (j.get("payload") or {}).get("asset_id") == aid:
            jobs.request_cancel(j)
    db().delete(ASSETS, aid)
    storage.delete_prefix(asset_prefix(u["id"], aid))
    if a.get("original_key"):
        storage.delete_prefix(a["original_key"])
    return {"ok": True}


@router.get("/assets/{aid}")
def asset_detail(aid: str, u: dict = Depends(current_user)) -> dict:
    a = own_asset(u, aid)
    out = asset_out(a)
    idx = services.load_asset_index(a)
    if idx:
        out.update(sentences=[s.model_dump() for s in idx.sentences], language=idx.language,
                   speech_ratio=idx.speech_ratio, bpm=idx.bpm,
                   shots=[{"start": sh.start, "end": sh.end, "score": sh.score, "flags": sh.flags} for sh in idx.shots])
    return out
