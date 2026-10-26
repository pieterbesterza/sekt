"""Glue between the DB, storage, analysis and the renderer. Job handlers live here."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path

from sqlalchemy import select

from . import jobs, music
from .db import Asset, Export, Job, PlanVersion, Project, session_scope
from .media import analyze as an
from .media import ffmpeg as ff
from .plan.footage import AssetIndex, FootageIndex
from .plan.schema import EditPlan
from .render import builder
from .render.captions import build_ass
from .storage import asset_prefix, project_prefix, storage

log = logging.getLogger(__name__)

EXPORT_PRESETS: dict[str, dict] = {
    "youtube": {"label": "YouTube 1080p", "aspect": "16:9", "short": 1080, "fps": 30, "lufs": -14},
    "shorts": {"label": "YouTube Shorts", "aspect": "9:16", "short": 1080, "fps": 30, "lufs": -14},
    "tiktok": {"label": "TikTok", "aspect": "9:16", "short": 1080, "fps": 30, "lufs": -14},
    "reels": {"label": "Instagram Reels", "aspect": "9:16", "short": 1080, "fps": 30, "lufs": -14},
    "square": {"label": "Square 1:1", "aspect": "1:1", "short": 1080, "fps": 30, "lufs": -14},
    "portrait": {"label": "Portrait 4:5", "aspect": "4:5", "short": 1080, "fps": 30, "lufs": -14},
    "youtube720": {"label": "YouTube 720p (fast)", "aspect": "16:9", "short": 720, "fps": 30, "lufs": -14},
}


# ------------------------------------------------------------------ footage index

def original_key(a: Asset) -> str:
    ext = Path(a.filename).suffix.lower()[:8] or ".bin"
    safe_ext = "".join(c for c in ext if c.isalnum() or c == ".")
    return f"{asset_prefix(a.user_id, a.id)}/original{safe_ext}"


def index_key(a: Asset) -> str:
    return f"{asset_prefix(a.user_id, a.id)}/index.json"


def proxy_key(a: Asset) -> str:
    return f"{asset_prefix(a.user_id, a.id)}/proxy.mp4"


def thumb_key(a: Asset) -> str:
    return f"{asset_prefix(a.user_id, a.id)}/thumb.jpg"


def load_asset_index(a: Asset) -> AssetIndex | None:
    k = index_key(a)
    if not storage.exists(k):
        return None
    idx = AssetIndex.model_validate_json(storage.local_path(k).read_text())
    idx.name = a.filename
    idx.position = a.position
    return idx


def project_index(s, project: Project) -> FootageIndex:
    fi = FootageIndex()
    for a in project.assets:
        if a.status != "ready":
            continue
        idx = load_asset_index(a)
        if idx:
            fi.assets[a.id] = idx
    return fi


# ------------------------------------------------------------------ analyse

@jobs.handler("analyze")
def handle_analyze(ctx: jobs.JobContext) -> dict:
    aid = ctx.payload["asset_id"]
    with session_scope() as s:
        a = s.get(Asset, aid)
        if not a or a.user_id != ctx.user_id:
            raise RuntimeError("asset gone")
        a.status = "analyzing"
        name, position, src = a.filename, a.position, storage.local_path(original_key(a))
        workdir = storage.local_path(f"{asset_prefix(a.user_id, a.id)}/x").parent
    try:
        idx, timings = an.analyze(aid, name, position, src, workdir,
                                  lambda f, m: ctx.progress(f, m), ctx.canceled)
    except ff.Canceled as e:
        raise jobs.JobCanceled() from e
    with session_scope() as s:
        a = s.get(Asset, aid)
        if not a:
            return {}
        storage.local_path(index_key(a)).write_text(idx.model_dump_json())
        a.status, a.kind, a.duration = "ready", idx.kind, idx.duration
        a.width, a.height, a.fps, a.has_audio = idx.width, idx.height, idx.fps, idx.has_audio
        a.flags = idx.flags
    return {"timings": timings, "duration": idx.duration, "words": len(idx.words), "shots": len(idx.shots)}


def _analyze_failed(job: Job, err: str) -> None:
    with session_scope() as s:
        a = s.get(Asset, job.payload.get("asset_id"))
        if a:
            a.status = "failed"
            a.error = "Analysis canceled" if err == "canceled" else "Couldn't analyse this file"


jobs.FAIL_HOOKS["analyze"] = _analyze_failed


# ------------------------------------------------------------------ render

def plan_hash(plan: dict, extra: str) -> str:
    return hashlib.sha256((json.dumps(plan, sort_keys=True) + extra).encode()).hexdigest()[:24]


def beats_for(s, project: Project | None, track: str | None) -> list[float]:
    if not track:
        return []
    if track.startswith("asset:"):
        a = s.get(Asset, track.split(":", 1)[1])
        if a and project and a.project_id == project.id:
            idx = load_asset_index(a)
            return idx.beats if idx else []
        return []
    t = music.get(track)
    return list(t.get("beats", [])) if t else []


def _music_path(s, project_id: str, track: str | None) -> Path | None:
    if not track:
        return None
    if track.startswith("asset:"):
        a = s.get(Asset, track.split(":", 1)[1])
        if a and a.project_id == project_id and a.status == "ready":
            return storage.local_path(original_key(a))
        return None
    return music.path_for(track)


def render(ctx: jobs.JobContext, plan: EditPlan, *, quality: str, out_key: str, short_side: int,
           aspect_override: str | None = None, fps: int = 30) -> dict:
    t_start = time.monotonic()
    with session_scope() as s:
        project = s.get(Project, ctx.project_id)
        if not project or project.user_id != ctx.user_id:
            raise RuntimeError("project gone")
        index = project_index(s, project)
        sources: dict[str, builder.Source] = {}
        for a in project.assets:
            if a.id not in index.assets:
                continue
            path = storage.local_path(original_key(a))
            if quality == "preview" and a.kind == "video" and storage.exists(proxy_key(a)):
                path = storage.local_path(proxy_key(a))
            sources[a.id] = builder.Source(path=path, kind=a.kind, width=a.width, height=a.height,
                                           has_audio=a.has_audio)
        music_path = _music_path(s, project.id, plan.music.track)
    missing = [seg.asset_id for seg in plan.segments if seg.asset_id not in sources]
    if missing:
        raise RuntimeError("some clips used by this edit were deleted or aren't analysed yet")
    out_path = storage.local_path(out_key)
    work = out_path.parent / f".work-{ctx.id}"
    work.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    try:
        W, H = builder.output_dims(plan, index, short_side, aspect_override)
        spec = builder.RenderSpec(short_side=short_side, fps=fps, quality=quality, music_path=music_path,
                                  aspect_override=aspect_override)
        if plan.captions.enabled or plan.texts:
            ass = work / "overlay.ass"
            ass.write_text(build_ass(plan, index, W, H), encoding="utf-8")
            spec.ass_path = ass
        if plan.stabilize:
            t = time.monotonic()
            vids = [seg for seg in plan.segments if sources[seg.asset_id].kind == "video"]
            for k, seg in enumerate(vids):
                ctx.progress(0.3 * k / max(1, len(vids)), "Measuring camera shake")
                trf = work / f"{seg.id}.trf"
                ff.ffmpeg(builder.stab_detect_args(sources[seg.asset_id], seg, trf), should_cancel=ctx.canceled)
                spec.stab_paths[seg.id] = trf
            timings["stabilize_detect"] = round(time.monotonic() - t, 2)
        base = 0.3 if plan.stabilize else 0.0
        cmd = builder.build(plan, index, sources, spec, out_path)
        t = time.monotonic()
        label = "Rendering preview" if quality == "preview" else "Rendering final video"
        ff.ffmpeg(cmd.args, duration=cmd.duration,
                  on_progress=lambda f: ctx.progress(base + (1 - base) * f * 0.98, label),
                  should_cancel=ctx.canceled)
        timings["render"] = round(time.monotonic() - t, 2)
        if quality == "export" and plan.audio.normalize:
            t = time.monotonic()
            ctx.progress(0.985, "Matching loudness")
            _loudness_pass(out_path, plan.audio.target_lufs, work)
            timings["loudness"] = round(time.monotonic() - t, 2)
    except ff.Canceled as e:
        out_path.unlink(missing_ok=True)
        raise jobs.JobCanceled() from e
    finally:
        for f in work.glob("*"):
            f.unlink(missing_ok=True)
        work.rmdir()
    timings["total"] = round(time.monotonic() - t_start, 2)
    return {"duration": cmd.duration, "width": cmd.width, "height": cmd.height, "timings": timings,
            "size_bytes": storage.size(out_key)}


def _loudness_pass(path: Path, target: float, work: Path) -> None:
    """Second loudness pass: single-pass loudnorm on a mix lands 1-3 LU off target. Measure the result and apply
    the exact gain (with a true-peak limiter), re-encoding audio only."""
    measured = an.integrated_loudness(path, 600)
    if measured <= -59 or abs(measured - target) < 0.5:
        return
    gain = max(-12.0, min(12.0, target - measured))
    tmp = work / "loud.mp4"
    ff.ffmpeg(["-i", str(path), "-map", "0:v", "-map", "0:a", "-c:v", "copy", "-af",
               f"volume={gain:.2f}dB,alimiter=limit=0.84:level=false,aresample=48000", "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", str(tmp)])
    tmp.replace(path)


@jobs.handler("preview")
def handle_preview(ctx: jobs.JobContext) -> dict:
    number = ctx.payload["version"]
    with session_scope() as s:
        v = s.scalars(select(PlanVersion).where(PlanVersion.project_id == ctx.project_id,
                                                PlanVersion.number == number)).first()
        if not v:
            raise RuntimeError("version gone")
        plan = EditPlan.model_validate(v.plan)
        h = plan_hash(v.plan, "preview540")
        key = f"{project_prefix(ctx.user_id, ctx.project_id)}/previews/{h}.mp4"
        if v.preview_hash == h and storage.exists(key):
            return {"cached": True, "key": key}
        # same plan rendered before under another version number (e.g. after undo) -> reuse
        if storage.exists(key):
            v.preview_key, v.preview_hash = key, h
            return {"cached": True, "key": key}
    ctx.progress(0.01, "Rendering preview", force=True)
    res = render(ctx, plan, quality="preview", out_key=key, short_side=540)
    with session_scope() as s:
        v = s.scalars(select(PlanVersion).where(PlanVersion.project_id == ctx.project_id,
                                                PlanVersion.number == number)).first()
        if v:
            v.preview_key, v.preview_hash = key, h
    return res | {"key": key}


@jobs.handler("export")
def handle_export(ctx: jobs.JobContext) -> dict:
    export_id = ctx.payload["export_id"]
    with session_scope() as s:
        e = s.get(Export, export_id)
        v = s.scalars(select(PlanVersion).where(PlanVersion.project_id == ctx.project_id,
                                                PlanVersion.number == e.version)).first() if e else None
        if not e or not v:
            raise RuntimeError("export gone")
        e.status = "rendering"
        plan = EditPlan.model_validate(v.plan)
        preset = EXPORT_PRESETS[e.preset]
        key = f"{project_prefix(ctx.user_id, ctx.project_id)}/exports/{e.id}.mp4"
    plan.audio.target_lufs = preset["lufs"]
    ctx.progress(0.01, "Rendering final video", force=True)
    res = render(ctx, plan, quality="export", out_key=key, short_side=preset["short"],
                 aspect_override=preset["aspect"], fps=preset["fps"])
    thumb = key.replace(".mp4", ".jpg")
    an.thumbnail(storage.local_path(key), storage.local_path(thumb), min(1.5, res["duration"] / 3), 640)
    with session_scope() as s:
        e = s.get(Export, export_id)
        if e:
            e.status, e.key, e.thumb_key = "done", key, thumb
            e.duration, e.width, e.height = res["duration"], res["width"], res["height"]
            e.size_bytes, e.render_seconds = res["size_bytes"], res["timings"]["total"]
    return res | {"key": key}


def _export_failed(job: Job, err: str) -> None:
    with session_scope() as s:
        e = s.get(Export, job.payload.get("export_id"))
        if e:
            e.status = "canceled" if err == "canceled" else "failed"


jobs.FAIL_HOOKS["export"] = _export_failed
