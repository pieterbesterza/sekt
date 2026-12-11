"""Shared helpers: ownership checks (every project/asset/export access goes through these), signed media links
and serializers."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from fastapi import HTTPException

from .. import services
from ..config import settings
from ..crypto import sign
from ..plan.schema import EditPlan
from ..plans import limits_for
from ..store import ASSETS, EXPORTS, JOBS, PROJECTS, USAGE, db, now_iso
from ..storage import ORIGINAL_PREFIXES, storage

MEDIA_TTL = 3600


def own(coll: str, doc_id: str, user: dict, what: str) -> dict:
    d = db().get(coll, doc_id) if doc_id else None
    if not d or d.get("uid") != user["id"]:
        raise HTTPException(404, f"{what} not found")  # 404, not 403: don't reveal that it exists
    return d


def own_project(user: dict, pid: str) -> dict:
    return own(PROJECTS, pid, user, "Project")


def own_asset(user: dict, aid: str) -> dict:
    return own(ASSETS, aid, user, "Clip")


def own_export(user: dict, eid: str) -> dict:
    return own(EXPORTS, eid, user, "Export")


def own_job(user: dict, jid: str) -> dict:
    return own(JOBS, jid, user, "Job")


def media_url(kind: str, doc_id: str, uid: str, ttl: int = MEDIA_TTL) -> str:
    """A short-lived link for <img>/<video>/downloads (browsers can't send auth headers for those)."""
    exp = str(int(time.time()) + ttl)
    q = urlencode({"u": uid, "exp": exp, "sig": sign(kind, doc_id, uid, exp)})
    return f"/api/m/{kind}/{doc_id}?{q}"


def asset_out(a: dict) -> dict:
    ready = a.get("status") == "ready"
    return {
        "id": a["id"], "filename": a["filename"], "kind": a.get("kind", "video"), "status": a.get("status"),
        "error": a.get("error", ""), "duration": a.get("duration", 0), "width": a.get("width", 0),
        "height": a.get("height", 0), "fps": a.get("fps", 0), "has_audio": a.get("has_audio", False),
        "flags": a.get("flags") or [], "size_bytes": a.get("size_bytes", 0), "position": a.get("position", 0),
        "original_expires": a.get("original_expires"), "description": a.get("description", ""),
        "thumb": media_url("athumb", a["id"], a["uid"]) if a.get("has_thumb") or ready else None,
        "proxy": media_url("aproxy", a["id"], a["uid"]) if ready and a.get("kind") == "video" else None,
    }


def job_out(j: dict) -> dict:
    return {k: j.get(k) for k in ("id", "kind", "status", "progress", "message", "payload", "result",
                                  "created_at", "started_at", "finished_at")} | {
        "error": j.get("error", "") if j.get("status") == "failed" else ""}


def version_out(v: dict) -> dict:
    plan = EditPlan.model_validate(v["plan"])
    return {"number": v["number"], "parent": v.get("parent", 0), "prompt": v.get("prompt", ""),
            "name": v.get("name", ""), "starred": bool(v.get("starred")), "source": v.get("source", ""),
            "summary": v.get("summary") or [], "duration": plan.total_duration(), "segments": len(plan.segments),
            "aspect": plan.reframe.aspect, "created_at": v.get("created_at"),
            "preview": media_url("vprev", v["id"], v["uid"]) if v.get("preview_key") else None,
            "poster": media_url("vposter", v["id"], v["uid"]) if v.get("preview_key") else None}


def export_out(e: dict, project_name: str = "") -> dict:
    done = e.get("status") == "done"
    return {
        "id": e["id"], "project_id": e["project_id"], "project_name": project_name, "version": e["version"],
        "preset": e["preset"], "preset_label": services.EXPORT_PRESETS.get(e["preset"], {}).get("label", e["preset"]),
        "status": e["status"], "duration": e.get("duration", 0), "width": e.get("width", 0),
        "height": e.get("height", 0), "size_bytes": e.get("size_bytes", 0),
        "render_seconds": e.get("render_seconds", 0), "created_at": e.get("created_at"), "job_id": e.get("job_id"),
        "file": media_url("xfile", e["id"], e["uid"]) if done else None,
        "share_token": e.get("share_token"), "showcase": e.get("showcase"),
        "options": e.get("options") or {}, "fps": e.get("fps", 0), "codec": e.get("codec", "h264"),
        "watch": media_url("xwatch", e["id"], e["uid"]) if done else None,
        "thumb": media_url("xthumb", e["id"], e["uid"]) if done and e.get("thumb_key") else None,
    }


def today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def active_jobs(**eq) -> list[dict]:
    # export_part: helpers of a chunked export, internal (the export job itself shows the progress)
    return [j for j in db().query(JOBS, active=True, **eq) if j.get("status") in ("queued", "running")
            and j.get("kind") not in INTERNAL_JOBS]


# background work the editor doesn't show as a spinner: export helpers, a share's style study, scheduled posts
INTERNAL_JOBS = {"export_part", "share_style", "publish", "tool"}


def check_job_limits(user: dict, kind: str) -> None:
    active = [j for j in active_jobs(uid=user["id"]) if j["kind"] == kind]
    if kind != "analyze" and len(active) >= settings.max_active_jobs_per_user:
        raise HTTPException(429, "You already have several renders running. Wait for them to finish.")
    if kind in ("preview", "export"):
        day = today()
        done = [j for j in db().query(JOBS, uid=user["id"], kind=kind)
                if (j.get("finished_at") or "").startswith(day) and j.get("status") == "done"]
        minutes = sum(float((j.get("result") or {}).get("duration", 0)) for j in done) / 60
        cap = limits_for(user).render_minutes_per_day
        if minutes >= cap:
            raise HTTPException(429, f"Daily render limit reached ({cap:.0f} "
                                     "minutes). It resets at midnight UTC.")


def record_usage(uid: str, project_id: str, usage: dict) -> None:
    if not usage.get("input_tokens") and not usage.get("output_tokens"):
        return
    from ..store import new_id
    db().put(USAGE, new_id(), {"uid": uid, "project_id": project_id, "day": today(), "created_at": now_iso(),
                               "pool": usage.get("pool", "paid"),
                               **{k: usage.get(k, 0) for k in ("model", "input_tokens", "output_tokens",
                                                              "cache_read_input_tokens",
                                                              "cache_creation_input_tokens", "cost_usd")}})


def user_storage_bytes(uid: str) -> int:
    return storage.usage(f"users/{uid}") + sum(storage.usage(f"{p}/{uid}") for p in ORIGINAL_PREFIXES)
