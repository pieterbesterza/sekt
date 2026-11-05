"""Hands-on editing and creator tools: direct edits from the timeline and transcript (free, each a version), the
transcript of the current edit, the brand kit (logo + colour), share links for client review and storage clean-up.
"""
from __future__ import annotations

import logging
import secrets
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field, field_validator

from .. import music, services
from ..config import settings
from ..plan.diff import summarize
from ..plan.ops import Context, OpError, apply_ops, parse_ops
from ..plan.schema import EditPlan
from ..render.captions import output_word_refs
from ..security import audit, client_ip, current_user, limiter
from ..plans import limits_for
from ..store import ASSETS, EXPORTS, PROJECTS, SHARES, USERS, VERSIONS, db, now_iso
from ..storage import ORIGINAL_PREFIXES, project_prefix, storage
from .referrals import code_for
from .common import media_url, own_export, own_project
from .editor import _msg_out, _new_version, _queue_preview, _say

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["studio"])

# ---------------------------------------------------------------- direct edits (timeline, transcript)

MANUAL_OPS = {"trim", "move", "swap", "delete", "duplicate", "split", "cut_range", "fix_caption", "watermark",
              "captions", "music", "color", "transition", "speed", "reorder", "hook", "remove_text", "add_text", "update_text",
              "freeze", "spotlight"}


class EditIn(BaseModel):
    ops: list[dict] = Field(min_length=1, max_length=20)
    label: str = Field("Edited by hand", max_length=120)


@router.post("/projects/{pid}/edit")
def direct_edit(pid: str, body: EditIn, u: dict = Depends(current_user)) -> dict:
    """Apply edits made with the mouse (no AI, no credits). Every change is a new version, so it can be undone."""
    limiter.hit(f"edit:{u['id']}", 120, 600)
    p = own_project(u, pid)
    if any(o.get("op") not in MANUAL_OPS for o in body.ops):
        raise HTTPException(400, "That edit isn't available here.")
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    if not cur:
        raise HTTPException(400, "Make a first edit (pick a style or ask in the chat) before editing by hand.")
    index = services.project_index(services.project_assets(pid))
    plan = EditPlan.model_validate(cur["plan"])
    ctx = Context(index, beats_for=lambda t: services.beats_for(pid, t), pick_track=music.pick)
    try:
        new_plan = apply_ops(plan, parse_ops(body.ops), ctx)
    except (OpError, ValueError) as e:
        raise HTTPException(400, f"Couldn't make that edit: {str(e)[:200]}") from e
    if not new_plan.segments:
        raise HTTPException(400, "That would leave nothing in the video.")
    summary = summarize(plan, new_plan, music.titles()) + [n[0].upper() + n[1:] for n in ctx.notes]
    v = _new_version(u, p, new_plan, body.label, summary or ["Small change"])
    data: dict = {"kind": "edit", "version": v["number"], "previous": v["parent"], "summary": summary,
                  "source": "manual"}
    job = _queue_preview(u, pid, v["number"])
    if job:
        data["preview_job"] = job["id"]
    msg = _say(u, pid, "assistant", f"{body.label}.", data)
    return {"messages": [_msg_out(msg)], "current_version": v["number"]}


@router.get("/projects/{pid}/transcript")
def transcript(pid: str, u: dict = Depends(current_user)) -> dict:
    """Every word spoken in the current edit, with its place in the output (for text-based editing)."""
    p = own_project(u, pid)
    cur = services.get_version(pid, p.get("current_version", 0)) if p.get("current_version") else None
    if not cur:
        return {"words": [], "version": 0}
    index = services.project_index(services.project_assets(pid))
    words = output_word_refs(EditPlan.model_validate(cur["plan"]), index)
    return {"words": words, "version": cur["number"]}


# ---------------------------------------------------------------- brand kit

class BrandIn(BaseModel):
    color: str | None = None

    @field_validator("color")
    @classmethod
    def _hex(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not (len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
            raise ValueError("colour must be #RRGGBB")
        return v.upper()


def brand_key(uid: str) -> str:
    return f"users/{uid}/brand/logo.png"


def brand_out(u: dict) -> dict:
    b = u.get("brand") or {}
    return {"color": b.get("color"), "logo": media_url("blogo", u["id"], u["id"]) if b.get("logo_at") else None,
            "logo_at": b.get("logo_at")}


@router.get("/brand")
def get_brand(u: dict = Depends(current_user)) -> dict:
    return brand_out(u)


@router.put("/brand")
def set_brand(body: BrandIn, u: dict = Depends(current_user)) -> dict:
    b = dict(u.get("brand") or {})
    b["color"] = body.color
    db().update(USERS, u["id"], {"brand": b})
    u["brand"] = b
    return brand_out(u)


@router.post("/brand/logo")
async def upload_logo(request: Request, file: UploadFile = File(...), u: dict = Depends(current_user)) -> dict:
    """A PNG/JPG/WebP logo, up to 3 MB. Re-encoded to a PNG (max 800 px) by ffmpeg, which also proves it's an image."""
    limiter.hit(f"logo:{u['id']}", 20, 3600)
    data = await file.read(3 * 1024 * 1024 + 1)
    if len(data) > 3 * 1024 * 1024:
        raise HTTPException(413, "Logos can be up to 3 MB.")
    with tempfile.TemporaryDirectory() as tmp:
        src, out = Path(tmp) / "in", Path(tmp) / "logo.png"
        src.write_bytes(data)
        # max_pixels: a few-MB "decompression bomb" claiming e.g. 30000x30000 would otherwise take GBs to decode
        r = subprocess.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                            "-protocol_whitelist", "file", "-max_pixels", "25000000", "-i", str(src),
                            "-frames:v", "1", "-vf", "scale='min(800,iw)':-2:flags=lanczos,format=rgba", str(out)],
                           capture_output=True, timeout=30)
        if r.returncode or not out.exists():
            raise HTTPException(415, "That file isn't an image we can use. Try a PNG with a transparent background.")
        dest = storage.local_path(brand_key(u["id"]))
        dest.write_bytes(out.read_bytes())
    b = dict(u.get("brand") or {})
    b["logo_at"] = now_iso()
    db().update(USERS, u["id"], {"brand": b})
    u["brand"] = b
    audit(u["id"], "brand.logo_uploaded", {}, client_ip(request))
    return brand_out(u)


@router.delete("/brand/logo")
def delete_logo(u: dict = Depends(current_user)) -> dict:
    storage.delete_prefix(brand_key(u["id"]))
    b = dict(u.get("brand") or {})
    b.pop("logo_at", None)
    db().update(USERS, u["id"], {"brand": b})
    u["brand"] = b
    return brand_out(u)


# ---------------------------------------------------------------- share links

SHARE_DAYS = 30


@router.post("/exports/{eid}/share")
def share_export(eid: str, request: Request, u: dict = Depends(current_user)) -> dict:
    """A private link anyone can watch (no sign-in) until it expires or is revoked."""
    e = own_export(u, eid)
    if e.get("status") != "done":
        raise HTTPException(400, "The export isn't finished yet.")
    limiter.hit(f"share:{u['id']}", 30, 3600)
    token = e.get("share_token")
    s = db().get(SHARES, token) if token else None
    if not s or s.get("revoked"):
        token = secrets.token_urlsafe(16)
        s = db().put(SHARES, token, {"uid": u["id"], "export_id": eid, "created_at": now_iso(), "revoked": False,
                                     "expires_at": (datetime.now(timezone.utc) + timedelta(days=SHARE_DAYS)).isoformat(),
                                     "views": 0})
        db().update(EXPORTS, eid, {"share_token": token})
        audit(u["id"], "export.shared", {"export": eid}, client_ip(request))
    return {"token": token, "expires_at": s["expires_at"]}


@router.delete("/exports/{eid}/share")
def unshare_export(eid: str, u: dict = Depends(current_user)) -> dict:
    e = own_export(u, eid)
    if e.get("share_token"):
        db().update(SHARES, e["share_token"], {"revoked": True})
        db().update(EXPORTS, eid, {"share_token": None})
    return {"ok": True}


@router.get("/share/{token}")
def view_share(token: str, request: Request) -> dict:
    """Public: what a share link shows. Media links are short-lived and signed like everywhere else."""
    limiter.hit(f"shareview:{client_ip(request)}", 120, 600)
    s = db().get(SHARES, token) if 8 <= len(token) <= 64 else None
    if not s or s.get("revoked") or s.get("expires_at", "") < datetime.now(timezone.utc).isoformat():
        raise HTTPException(404, "This link has expired or was turned off by its owner.")
    e = db().get(EXPORTS, s["export_id"])
    if not e or e.get("status") != "done" or e.get("share_token") != token:
        raise HTTPException(404, "This video is no longer available.")
    p = db().get(PROJECTS, e["project_id"]) or {}
    db().update(SHARES, token, {"views": s.get("views", 0) + 1})
    return {"title": p.get("name", "Video"), "preset": services.EXPORT_PRESETS.get(e["preset"], {}).get("label", ""),
            "duration": e.get("duration", 0), "width": e.get("width", 0), "height": e.get("height", 0),
            "video": media_url("xwatch", e["id"], e["uid"], ttl=6 * 3600),
            "poster": media_url("xthumb", e["id"], e["uid"], ttl=6 * 3600) if e.get("thumb_key") else None,
            "expires_at": s["expires_at"], "ref": code_for(e["uid"])}  # "Made with SEKT" links carry the owner's invite


# ---------------------------------------------------------------- storage: what's using space, and freeing it

def _user_files(uid: str) -> list[tuple[str, int]]:
    return storage.list_sizes(f"users/{uid}") + [f for pre in ORIGINAL_PREFIXES for f in storage.list_sizes(f"{pre}/{uid}")]


def _is_unused(key: str, assets: dict, projects: dict) -> bool:
    """A file no clip or project points at any more, e.g. an upload that finished after its clip was deleted.
    Clips mid-upload already have their record, so they're never caught here."""
    parts = key.split("/")
    if key.endswith("/") or len(parts) < 3:
        return False
    if parts[0] in ORIGINAL_PREFIXES:
        return parts[2].split(".", 1)[0] not in assets
    if len(parts) < 4:
        return False
    if parts[2] == "assets":
        return parts[3] not in assets
    if parts[2] == "projects":
        return parts[3] not in projects
    return False


def _storage_breakdown(uid: str) -> dict:
    """Bytes per project, split into uploads (originals + proxies), previews (re-made on demand) and exports.
    Three listings in all, so it stays quick however many projects there are."""
    projects = {p["id"]: p for p in db().query(PROJECTS, uid=uid)}
    asset_project = {a["id"]: a["project_id"] for a in db().query(ASSETS, uid=uid)}
    rows = {pid: {"uploads": 0, "previews": 0, "exports": 0} for pid in projects}
    other = unused = 0
    for key, size in _user_files(uid):
        if _is_unused(key, asset_project, projects):
            unused += size
            continue
        parts = key.split("/")
        if parts[0] in ORIGINAL_PREFIXES:
            pid, kind = asset_project.get(parts[2].split(".", 1)[0]), "uploads"
        elif parts[2:3] == ["assets"]:
            pid, kind = asset_project.get(parts[3]), "uploads"
        elif parts[2:3] == ["projects"] and len(parts) > 4:
            pid, kind = parts[3], "previews" if parts[4] == "previews" else "exports" if parts[4] == "exports" else ""
        else:
            pid, kind = None, ""
        if pid in rows and kind:
            rows[pid][kind] += size
        else:
            other += size
    out = [{"id": pid, "name": projects[pid].get("name", "Project"), "updated_at": projects[pid].get("updated_at", ""),
            "exports_count": projects[pid].get("export_count", 0), **r, "total": sum(r.values())}
           for pid, r in rows.items()]
    out.sort(key=lambda r: r["total"], reverse=True)
    used = sum(r["total"] for r in out) + other + unused
    return {"used": used, "limit": limits_for(db().get(USERS, uid)).storage_bytes, "other": other, "unused": unused,
            "previews": sum(r["previews"] for r in out), "exports": sum(r["exports"] for r in out),
            "uploads": sum(r["uploads"] for r in out), "projects": out}


@router.get("/storage")
def storage_usage(u: dict = Depends(current_user)) -> dict:
    return _storage_breakdown(u["id"])


@router.post("/storage/clear-previews")
def clear_previews(u: dict = Depends(current_user)) -> dict:
    """Delete preview renders except each project's current one. Safe: an older version's preview is rendered
    again (free) if it's opened."""
    limiter.hit(f"clearprev:{u['id']}", 20, 3600)
    freed = 0
    for p in db().query(PROJECTS, uid=u["id"]):
        keep = ""
        versions = db().query(VERSIONS, project_id=p["id"])
        for v in versions:
            if v.get("number") == p.get("current_version"):
                keep = v.get("preview_key", "")
        for key, size in storage.list_sizes(f"{project_prefix(u['id'], p['id'])}/previews"):
            if key not in (keep, keep.replace(".mp4", ".jpg")):  # the current preview and its poster stay
                storage.delete_prefix(key)
                freed += size
        for v in versions:
            if v.get("preview_key") and v["preview_key"] != keep:
                db().update(VERSIONS, v["id"], {"preview_key": "", "preview_hash": ""})
    return {"freed": freed, **_storage_breakdown(u["id"])}


@router.post("/storage/clear-unused")
def clear_unused(u: dict = Depends(current_user)) -> dict:
    """Delete files left behind with nothing pointing at them (they show as "Unused" in the breakdown)."""
    limiter.hit(f"clearunused:{u['id']}", 20, 3600)
    uid = u["id"]
    assets = {a["id"]: a.get("project_id") for a in db().query(ASSETS, uid=uid)}
    projects = {p["id"]: p for p in db().query(PROJECTS, uid=uid)}
    freed = 0
    for key, size in _user_files(uid):
        if _is_unused(key, assets, projects):
            storage.delete_prefix(key)
            freed += size
    return {"freed": freed, **_storage_breakdown(uid)}


@router.post("/projects/{pid}/clear-exports")
def clear_exports(pid: str, u: dict = Depends(current_user)) -> dict:
    """Delete every finished export of a project (and its share links). The edit itself stays."""
    own_project(u, pid)
    freed = 0
    for e in db().query(EXPORTS, project_id=pid):
        if e.get("status") not in ("done", "failed"):
            continue
        for k in (e.get("key"), e.get("thumb_key")):
            if k:
                freed += storage.size(k)
                storage.delete_prefix(k)
        if e.get("share_token"):
            db().update(SHARES, e["share_token"], {"revoked": True})
        db().delete(EXPORTS, e["id"])
    db().update(PROJECTS, pid, {"export_count": len(db().query(EXPORTS, project_id=pid))})
    return {"freed": freed, **_storage_breakdown(u["id"])}
