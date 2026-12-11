"""Free tools (prompt 05, 5.3): /tools/add-captions, /tools/remove-silence, /tools/vertical-video and
/tools/fix-audio-loudness. No sign-up, no AI.

Each run is one rule-engine edit (plan/ops.py) on the first 60 seconds of one clip, rendered at 720p with the
"Made with SEKT" mark. Limits, all checked here on the server:
  - 3 runs a day per IP address (Firestore counter on a salted hash, so it holds across instances),
  - a global daily cap (SEKT_TOOL_RUNS_PER_DAY) that keeps the whole thing inside the worker's free-tier budget,
  - jobs go in the free render lane (priority=False), behind nobody's paid export.
Everything a run makes lives under tools/<run>/ (a 1-day bucket lifecycle rule, see deploy/lifecycle.py) and the
run's scratch clip is deleted as soon as it's rendered. Longer or clean results need an account.
"""
from __future__ import annotations

import hashlib
import logging
import re
import secrets
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from .. import jobs, services
from ..config import settings
from ..media import analyze as an
from ..media import ffmpeg as ff
from ..plan.ops import Context, apply_ops, parse_ops
from ..plan.schema import EditPlan
from ..security import client_ip, limiter
from ..store import ASSETS, JOBS, PROJECTS, TOOL_DAYS, TOOL_RUNS, db, now_iso
from ..storage import asset_prefix, project_prefix, storage
from .media import local_upload_url

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/tools", tags=["tools"])

TOOLS_UID = "_tools"  # every run belongs to this pseudo account: the free plan, so the mark is always on
MAX_SECONDS = 60
SHORT_SIDE = 720
PER_IP_PER_DAY = 3
MAX_BYTES = 500 * 1024**2
CTYPE = re.compile(r"^video/[\w.+-]+$")
EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}

TOOLS: dict[str, dict] = {
    "add-captions": {"name": "Add captions", "ops": [{"op": "captions", "enabled": True}]},
    "remove-silence": {"name": "Remove silence", "ops": [{"op": "remove_silences", "enabled": True, "min_pause": 0.5}]},
    "vertical-video": {"name": "Make it vertical", "ops": [{"op": "reframe", "aspect": "9:16", "mode": "subject"}]},
    "fix-audio-loudness": {"name": "Fix audio loudness", "ops": [{"op": "audio", "normalize": True}]},
}


def _ip_key(request: Request) -> str:
    """We never store the address itself: a salted hash, good for today's counter only."""
    return hashlib.sha256(f"tools|{settings.app_secret}|{client_ip(request)}".encode()).hexdigest()[:24]


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _count(doc_id: str, limit: int) -> bool:
    """Take one from a daily counter. False when it's used up."""
    ok = {"v": False}

    def bump(d: dict | None) -> dict:
        n = (d or {}).get("n", 0)
        ok["v"] = n < limit
        return {"n": n + 1 if ok["v"] else n, "day": _today(), "updated_at": now_iso()}
    db().transact_update(TOOL_DAYS, doc_id, bump)
    return ok["v"]


def _give_back(doc_id: str) -> None:
    db().transact_update(TOOL_DAYS, doc_id, lambda d: {**(d or {}), "n": max(0, (d or {}).get("n", 0) - 1)})


def _left_today(ipk: str) -> int:
    used = (db().get(TOOL_DAYS, f"{_today()}:{ipk}") or {}).get("n", 0)
    return max(0, PER_IP_PER_DAY - used)


@router.get("/{tool}")
def tool_info(tool: str, request: Request) -> dict:
    t = TOOLS.get(tool)
    if not t:
        raise HTTPException(404, "No such tool")
    full = (db().get(TOOL_DAYS, f"{_today()}:all") or {}).get("n", 0) >= settings.tool_runs_per_day
    return {"tool": tool, "name": t["name"], "max_seconds": MAX_SECONDS, "short_side": SHORT_SIDE,
            "left_today": 0 if full else _left_today(_ip_key(request)), "busy": full, "max_mb": MAX_BYTES // 1024**2}


class InitIn(BaseModel):
    filename: str = Field(min_length=1, max_length=300)
    size: int = Field(gt=0)
    content_type: str = Field(max_length=100)
    rights: bool


@router.post("/{tool}/runs")
def start_upload(tool: str, body: InitIn, request: Request) -> dict:
    """Step 1: a run and an upload link. Nothing is counted until the clip is actually sent off to render."""
    if tool not in TOOLS:
        raise HTTPException(404, "No such tool")
    limiter.hit(f"toolinit:{client_ip(request)}", 12, 3600)
    if not body.rights:
        raise HTTPException(400, "Confirm the video is yours or that you have permission to use it.")
    ext = Path(body.filename).suffix.lower()
    if not CTYPE.match(body.content_type) or ext not in EXTS:
        raise HTTPException(400, "Upload a video file (MP4, MOV, WebM).")
    if body.size > MAX_BYTES:
        raise HTTPException(400, f"Free tools take files up to {MAX_BYTES // 1024**2} MB. Sign up for bigger clips.")
    ipk = _ip_key(request)
    if _left_today(ipk) <= 0:
        raise HTTPException(429, f"That's your {PER_IP_PER_DAY} free runs for today. Sign up free to keep going.")
    run = secrets.token_urlsafe(12).replace("-", "x").replace("_", "y")
    key = f"tools/{run}/in{ext}"
    db().put(PROJECTS, run, {"uid": TOOLS_UID, "name": TOOLS[tool]["name"], "created_at": now_iso(),
                             "updated_at": now_iso(), "current_version": 0, "version_count": 0, "export_count": 0,
                             "style": None, "tool_run": True})
    db().put(ASSETS, run, {"uid": TOOLS_UID, "project_id": run, "position": 0, "filename": f"clip{ext}",
                           "kind": "video", "size_bytes": body.size, "content_type": body.content_type,
                           "status": "uploading", "error": "", "duration": 0, "width": 0, "height": 0, "fps": 0,
                           "has_audio": False, "flags": [], "created_at": now_iso(), "original_key": key,
                           "role": "footage", "tool_run": True})
    db().put(TOOL_RUNS, run, {"tool": tool, "status": "uploading", "ip": ipk, "created_at": now_iso(),
                              "rights": {"confirmed": True, "at": now_iso()}, "job_id": None, "out_key": None,
                              "error": ""})
    headers = {"Content-Type": body.content_type}
    if storage.direct_upload:
        url = storage.signed_put(key, body.content_type, ttl=1800, max_bytes=body.size)
        headers["x-goog-content-length-range"] = f"0,{body.size}"
    else:
        url = local_upload_url(run, TOOLS_UID)
    return {"run": run, "upload": {"method": "PUT", "url": url, "headers": headers}}


@router.post("/runs/{run}/start")
def start_run(run: str, request: Request) -> dict:
    """Step 2: the clip is up. Count the run and send it to the render lane."""
    r = db().get(TOOL_RUNS, run) if len(run) <= 40 else None
    if not r or r["ip"] != _ip_key(request):
        raise HTTPException(404, "Run not found")
    if r["status"] != "uploading":
        return run_status(run, request)
    a = db().get(ASSETS, run)
    if not a or not storage.exists(a["original_key"]):
        raise HTTPException(400, "The upload didn't arrive. Try again.")
    if not _count(f"{_today()}:all", settings.tool_runs_per_day):
        raise HTTPException(503, "The free tools are busy today. Sign up free and edit it in SEKT instead.")
    if not _count(f"{_today()}:{r['ip']}", PER_IP_PER_DAY):
        _give_back(f"{_today()}:all")
        raise HTTPException(429, f"That's your {PER_IP_PER_DAY} free runs for today. Sign up free to keep going.")
    job = jobs.enqueue(uid=TOOLS_UID, project_id=run, kind="tool", payload={"run": run}, message="In the queue",
                       priority=False)
    db().update(TOOL_RUNS, run, {"status": "queued", "job_id": job["id"], "started_at": now_iso()})
    db().update(ASSETS, run, {"status": "uploaded"})
    return run_status(run, request)


@router.get("/runs/{run}")
def run_status(run: str, request: Request) -> dict:
    limiter.hit(f"toolpoll:{client_ip(request)}", 600, 600)
    r = db().get(TOOL_RUNS, run) if len(run) <= 40 else None
    if not r:
        raise HTTPException(404, "This result has expired.")
    out = {"run": run, "tool": r["tool"], "status": r["status"], "error": r.get("error", ""), "progress": 0.0,
           "message": "", "video": None, "duration": r.get("duration", 0), "width": r.get("width", 0),
           "height": r.get("height", 0), "trimmed": r.get("trimmed", False)}
    if r["status"] in ("queued", "working") and r.get("job_id"):
        j = db().get(JOBS, r["job_id"]) or {}
        out["progress"], out["message"] = j.get("progress", 0.0), j.get("message", "")
        if j.get("status") == "failed" and r["status"] != "failed":
            out["status"], out["error"] = "failed", j.get("error") or "That didn't work. Try another clip."
    if r["status"] == "done" and r.get("out_key"):
        out["video"] = f"/api/tools/runs/{run}/video.mp4"
    return out


@router.get("/runs/{run}/video.mp4", include_in_schema=False)
def run_video(run: str, request: Request, download: int = 0):
    limiter.hit(f"toolmedia:{client_ip(request)}", 120, 600)
    r = db().get(TOOL_RUNS, run) if len(run) <= 40 else None
    if not r or r["status"] != "done" or not r.get("out_key") or not storage.exists(r["out_key"]):
        raise HTTPException(404, "This result has expired.")
    name = f"sekt-{r['tool']}.mp4" if download else None
    if storage.direct_upload:
        return RedirectResponse(storage.signed_get(r["out_key"], 3600, name, "video/mp4"), status_code=302)
    from fastapi.responses import FileResponse
    return FileResponse(storage.local_path(r["out_key"]), media_type="video/mp4", filename=name)


# ---- the worker side ---------------------------------------------------------------------------------------------

def _cleanup(run: str, keep_output: bool) -> None:
    """Throw away everything but the result: the uploaded clip, its analysis and the pseudo project."""
    a = db().get(ASSETS, run)
    if a:
        storage.delete_prefix(asset_prefix(TOOLS_UID, run))
        storage.delete_prefix(a["original_key"])
        db().delete(ASSETS, run)
    storage.delete_prefix(project_prefix(TOOLS_UID, run))
    db().delete(PROJECTS, run)
    if not keep_output:
        storage.delete_prefix(f"tools/{run}/")


@jobs.handler("tool")
def handle_tool(ctx: jobs.JobContext) -> dict:
    run = ctx.payload["run"]
    r = db().get(TOOL_RUNS, run)
    a = db().get(ASSETS, run)
    if not r or not a or ctx.uid != TOOLS_UID:
        raise RuntimeError("This run has expired. Start again.")
    db().update(TOOL_RUNS, run, {"status": "working"})
    work = Path("/tmp") / f"sekt-tool-{ctx.id}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        src = storage.local_path(a["original_key"])
        try:
            pr = ff.probe(src)
        except ff.FFmpegError as e:
            raise RuntimeError("That file isn't a video we can read. Try an MP4 or MOV.") from e
        if pr.kind != "video":
            raise RuntimeError("That file isn't a video. Try an MP4 or MOV.")
        trimmed = pr.duration > MAX_SECONDS + 0.5
        clip = work / f"clip{Path(a['original_key']).suffix}"
        if trimmed:  # only the first minute is ever looked at (a stream copy: fast, nothing re-encoded)
            ctx.progress(0.02, "Taking the first 60 seconds", force=True)
            ff.ffmpeg(["-i", str(src), "-t", str(MAX_SECONDS), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
                       str(clip)], duration=MAX_SECONDS, should_cancel=ctx.canceled)
        else:
            shutil.copyfile(src, clip)
        ctx.progress(0.05, "Listening and watching", force=True)
        # the same analysis as the editor's, without the AI parts (no vision call, no visual search index)
        idx, _t = an.analyze(run, a["filename"], 0, clip, work, lambda f, m: ctx.progress(0.05 + 0.4 * f, m),
                             ctx.canceled)
        if idx.kind != "video":
            raise RuntimeError("That file isn't a video. Try an MP4 or MOV.")
        storage.local_path(services.index_key(a)).write_text(idx.model_dump_json())
        a.update(status="ready", kind="video", duration=idx.duration, width=idx.width, height=idx.height,
                 fps=idx.fps, has_audio=idx.has_audio, original_key=a["original_key"])
        # render from the trimmed copy, not the upload
        trimmed_key = f"tools/{run}/clip{Path(a['original_key']).suffix}"
        services._copy_out(clip, storage.local_path(trimmed_key))
        storage.delete_prefix(a["original_key"]) if trimmed_key != a["original_key"] else None
        db().update(ASSETS, run, {"status": "ready", "kind": "video", "duration": idx.duration, "width": idx.width,
                                  "height": idx.height, "fps": idx.fps, "has_audio": idx.has_audio,
                                  "original_key": trimmed_key})
        tool = r["tool"]
        if tool in ("add-captions", "remove-silence") and not idx.words:
            raise RuntimeError("We couldn't hear anyone speaking in this clip, so there's nothing to "
                               + ("caption." if tool == "add-captions" else "cut. Try a clip with talking in it."))
        if tool == "fix-audio-loudness" and not idx.has_audio:
            raise RuntimeError("This clip has no sound to fix.")
        index = services.project_index([db().get(ASSETS, run)])
        plan = EditPlan()
        ops = parse_ops([{"op": "set_segments", "segments": [{"asset_id": run, "start": 0,
                                                               "end": round(min(idx.duration, MAX_SECONDS), 3)}]},
                         *TOOLS[tool]["ops"]])
        plan = apply_ops(plan, ops, Context(index))
        out_key = f"tools/{run}/sekt-{tool}.mp4"
        ctx.progress(0.5, "Rendering", force=True)
        res = services.render(ctx, plan, quality="export", out_key=out_key, short_side=SHORT_SIDE,
                              fps=min(30, round(idx.fps) or 30))
    except ff.Canceled as e:
        raise jobs.JobCanceled() from e
    except RuntimeError:
        raise
    except Exception as e:  # noqa: BLE001 - say something useful instead of a stack trace
        log.exception("tool run %s failed", run)
        raise RuntimeError("That didn't work on this clip. Try another one.") from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _cleanup(run, keep_output=True)
    db().update(TOOL_RUNS, run, {"status": "done", "out_key": out_key, "finished_at": now_iso(), "trimmed": trimmed,
                                 "duration": res["duration"], "width": res["width"], "height": res["height"]})
    return {"duration": res["duration"], "seconds": res["timings"].get("total")}


def _tool_failed(job: dict, err: str) -> None:
    run = job["payload"].get("run")
    if run and db().get(TOOL_RUNS, run):
        db().update(TOOL_RUNS, run, {"status": "failed", "error": "Canceled" if err == "canceled" else err})
        _cleanup(run, keep_output=False)


jobs.FAIL_HOOKS["tool"] = _tool_failed


def sweep_old_runs(max_age_hours: int = 26) -> int:
    """Run docs past their lifetime (the bucket rule removes the files; this removes the records)."""
    cutoff = time.time() - max_age_hours * 3600
    n = 0
    for r in db().query(TOOL_RUNS):
        try:
            t = datetime.fromisoformat(r["created_at"]).timestamp()
        except (KeyError, ValueError):
            continue
        if t < cutoff:
            if r.get("status") in ("uploading", "queued", "working"):
                _cleanup(r["id"], keep_output=False)
            storage.delete_prefix(f"tools/{r['id']}/")
            db().delete(TOOL_RUNS, r["id"])
            n += 1
    return n
