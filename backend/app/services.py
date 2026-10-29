"""Glue between the store, storage, analysis and the renderer. Job handlers live here."""
from __future__ import annotations

import hashlib
import json
import logging
import time
from pathlib import Path

from . import jobs, music
from .ai import vision
from .config import settings
from .media import analyze as an
from .media import ffmpeg as ff
from .plan.footage import AssetIndex, FootageIndex
from .plan.schema import EditPlan
from .render import builder
from .render.captions import FONTS_DIR, build_ass
from .plans import plan_for
from .store import ASSETS, EXPORTS, PROJECTS, USAGE, USERS, VERSIONS, db, new_id, now_iso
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
AI_TAG = "Edited with SEKT (AI-assisted editing of the uploader's own footage)"


# ------------------------------------------------------------------ keys and the footage index

def index_key(a: dict) -> str:
    return f"{asset_prefix(a['uid'], a['id'])}/index.json"


def proxy_key(a: dict) -> str:
    return f"{asset_prefix(a['uid'], a['id'])}/proxy.mp4"


def thumb_key(a: dict) -> str:
    return f"{asset_prefix(a['uid'], a['id'])}/thumb.jpg"


def project_assets(project_id: str) -> list[dict]:
    return sorted(db().query(ASSETS, project_id=project_id), key=lambda a: (a.get("position", 0), a["created_at"]))


def project_versions(project_id: str) -> list[dict]:
    return sorted(db().query(VERSIONS, project_id=project_id), key=lambda v: v["number"])


def version_id(project_id: str, number: int) -> str:
    return f"{project_id}_{number}"


def get_version(project_id: str, number: int) -> dict | None:
    return db().get(VERSIONS, version_id(project_id, number))


def load_asset_index(a: dict) -> AssetIndex | None:
    k = index_key(a)
    if not storage.exists(k):
        return None
    idx = AssetIndex.model_validate_json(storage.local_path(k).read_text())
    idx.name = a["filename"]
    idx.position = a.get("position", 0)
    return idx


def project_index(assets: list[dict]) -> FootageIndex:
    fi = FootageIndex()
    for a in assets:
        if a.get("status") != "ready":
            continue
        idx = load_asset_index(a)
        if idx:
            fi.assets[a["id"]] = idx
    return fi


def describe_missing(assets: list[dict], uid: str) -> int:
    """Vision pass for clips analysed before it existed (or when it failed at upload): run once per clip, in
    parallel, right before the planner needs it. Returns how many clips were described."""
    todo = [a for a in assets if a.get("status") == "ready" and a.get("kind") in ("video", "image")
            and not a.get("vision") and storage.exists(index_key(a))]
    if not todo or not settings.anthropic_key or settings.anthropic_key.startswith("local-placeholder"):
        return 0
    from concurrent.futures import ThreadPoolExecutor

    def one(a: dict) -> bool:
        idx = load_asset_index(a)
        if not idx:
            return False
        work = Path("/tmp") / f"sekt-vision-{a['id']}"
        work.mkdir(parents=True, exist_ok=True)
        try:
            usage = vision.describe(idx, source_path(a, prefer_proxy=True), work)
        finally:
            for f in work.glob("*"):
                f.unlink(missing_ok=True)
            work.rmdir()
        db().update(ASSETS, a["id"], {"vision": True})  # tried once; never block the chat on it again
        if not usage:
            return False
        db().update(ASSETS, a["id"], {"description": idx.description})
        storage.local_path(index_key(a)).write_text(idx.model_dump_json())
        db().put(USAGE, new_id(), {"uid": uid, "project_id": a.get("project_id", ""), "day": now_iso()[:10],
                                   "created_at": now_iso(), "pool": "vision", **usage})
        return True

    with ThreadPoolExecutor(max_workers=6) as ex:
        return sum(ex.map(one, todo[:40]))


def source_path(a: dict, prefer_proxy: bool) -> Path:
    """Original for export; proxy for previews, or when the original has expired (retention policy)."""
    has_original = a.get("original_key") and storage.exists(a["original_key"])
    if a.get("kind") == "video" and (prefer_proxy or not has_original) and storage.exists(proxy_key(a)):
        return storage.local_path(proxy_key(a))
    return storage.local_path(a["original_key"])


# ------------------------------------------------------------------ analyse

@jobs.handler("analyze")
def handle_analyze(ctx: jobs.JobContext) -> dict:
    aid = ctx.payload["asset_id"]
    a = db().get(ASSETS, aid)
    if not a or a["uid"] != ctx.uid:
        raise RuntimeError("clip gone")
    db().update(ASSETS, aid, {"status": "analyzing"})
    src = storage.local_path(a["original_key"])
    workdir = Path("/tmp") / f"sekt-analyze-{ctx.id}"
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        idx, timings = an.analyze(aid, a["filename"], a.get("position", 0), src, workdir,
                                  lambda f, m: ctx.progress(f, m), ctx.canceled)
        if idx.kind in ("video", "image"):
            ctx.progress(0.97, "Looking at what's in each shot")
            seen = workdir / "proxy.mp4"
            usage = vision.describe(idx, seen if seen.exists() else src, workdir)
            a["vision"] = True
            if usage:
                db().put(USAGE, new_id(), {"uid": ctx.uid, "project_id": a.get("project_id", ""), "day": now_iso()[:10],
                                           "created_at": now_iso(), "pool": "vision", **usage})
        for name, key in (("proxy.mp4", proxy_key(a)), ("thumb.jpg", thumb_key(a))):
            f = workdir / name
            if f.exists():
                with open(f, "rb") as s, open(storage.local_path(key), "wb") as d:
                    while chunk := s.read(8 * 1024 * 1024):
                        d.write(chunk)
    except ff.Canceled as e:
        raise jobs.JobCanceled() from e
    finally:
        for f in workdir.glob("*"):
            f.unlink(missing_ok=True)
        workdir.rmdir()
    if not db().get(ASSETS, aid):
        return {}
    storage.local_path(index_key(a)).write_text(idx.model_dump_json())
    db().update(ASSETS, aid, {
        "status": "ready", "kind": idx.kind, "duration": idx.duration, "width": idx.width, "height": idx.height,
        "fps": idx.fps, "has_audio": idx.has_audio, "flags": idx.flags, "error": "", "vision": bool(a.get("vision")),
        "description": idx.description})
    return {"timings": timings, "duration": idx.duration, "words": len(idx.words), "shots": len(idx.shots)}


def _analyze_failed(job: dict, err: str) -> None:
    aid = job["payload"].get("asset_id")
    if aid and db().get(ASSETS, aid):
        db().update(ASSETS, aid, {"status": "failed",
                                  "error": "Analysis canceled" if err == "canceled" else "Couldn't analyse this file"})


jobs.FAIL_HOOKS["analyze"] = _analyze_failed


# ------------------------------------------------------------------ render

BADGE = Path(__file__).parent / "data" / "made-with-sekt.png"


def wants_badge(uid: str) -> bool:
    """Free-plan renders carry the "Made with SEKT" mark; any paid plan renders without it."""
    return plan_for(db().get(USERS, uid)).id == "free"


RENDERER = "r2"  # bump when the renderer's output changes for the same plan, so cached previews are redone


def plan_hash(plan: dict, extra: str) -> str:
    return hashlib.sha256((json.dumps(plan, sort_keys=True) + extra + RENDERER).encode()).hexdigest()[:24]


def beats_for(project_id: str, track: str | None) -> list[float]:
    if not track:
        return []
    if track.startswith("asset:"):
        a = db().get(ASSETS, track.split(":", 1)[1])
        if a and a["project_id"] == project_id:
            idx = load_asset_index(a)
            return idx.beats if idx else []
        return []
    t = music.get(track)
    return list(t.get("beats", [])) if t else []


def _music_path(project_id: str, track: str | None) -> Path | None:
    if not track:
        return None
    if track.startswith("asset:"):
        a = db().get(ASSETS, track.split(":", 1)[1])
        if a and a["project_id"] == project_id and a.get("status") == "ready":
            return storage.local_path(a["original_key"])
        return None
    return music.path_for(track)


def subject_tracks(plan: EditPlan, index, sources: dict, out_aspect: float, ctx) -> dict:
    """For vertical (narrower) crops in subject mode: follow the main face through each clip that has one."""
    tracks: dict = {}
    if plan.reframe.mode != "subject":
        return tracks
    for seg in plan.segments:
        src = sources.get(seg.asset_id)
        a = index.assets.get(seg.asset_id)
        if not src or src.kind != "video" or not a or not src.width or not src.height:
            continue
        if src.width / src.height <= out_aspect + 0.02:
            continue  # nothing is cropped from the sides
        if not any(sh.faces > 0.2 for sh in a.shots_in(seg.start, seg.end)):
            continue  # analysis saw no face here: keep the static framing
        try:
            pts = an.track_subject(Path(src.path), seg.start, seg.src_duration)
        except Exception:  # noqa: BLE001 - tracking is a nicety; the static crop is the fallback
            log.exception("subject tracking failed for %s", seg.id)
            continue
        if pts:
            tracks[seg.id] = [(round(t / seg.speed, 3), x) for t, x in pts]
        if ctx.canceled():
            break
    return tracks


def render(ctx: jobs.JobContext, plan: EditPlan, *, quality: str, out_key: str, short_side: int,
           aspect_override: str | None = None, fps: int = 30) -> dict:
    t_start = time.monotonic()
    project = db().get(PROJECTS, ctx.project_id)
    if not project or project["uid"] != ctx.uid:
        raise RuntimeError("project gone")
    assets = project_assets(ctx.project_id)
    index = project_index(assets)
    sources: dict[str, builder.Source] = {}
    for a in assets:
        if a["id"] in index.assets:
            path = source_path(a, prefer_proxy=quality == "preview")
            sources[a["id"]] = builder.Source(path=path, kind=a["kind"], width=a["width"], height=a["height"],
                                              has_audio=a["has_audio"],
                                              hdr=a["kind"] == "video" and ff.is_hdr(path))
    music_path = _music_path(ctx.project_id, plan.music.track)
    if any(seg.asset_id not in sources for seg in plan.segments):
        raise RuntimeError("some clips used by this edit were deleted or aren't analysed yet")
    out_path = storage.local_path(out_key)
    # scratch work happens on local disk (/tmp), not on the bucket mount
    work = Path("/tmp") / f"sekt-work-{ctx.id}"
    work.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    try:
        W, H = builder.output_dims(plan, index, short_side, aspect_override)
        spec = builder.RenderSpec(short_side=short_side, fps=fps, quality=quality, music_path=music_path,
                                  aspect_override=aspect_override)
        if FONTS_DIR.is_dir():
            spec.fonts_dir = FONTS_DIR
        if wants_badge(ctx.uid) and BADGE.exists():
            spec.badge_path = BADGE
        if plan.watermark.enabled:  # the brand kit logo, when the user has one
            logo_key = f"users/{ctx.uid}/brand/logo.png"
            if storage.exists(logo_key):
                spec.logo_path = storage.local_path(logo_key)
        spec.tracks = subject_tracks(plan, index, sources, W / H, ctx)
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
        if quality == "export":
            # one segment at a time at the output size, so the final pass only decodes small intermediates
            t = time.monotonic()
            vids = [seg for seg in plan.segments if sources[seg.asset_id].kind == "video"]
            for k, seg in enumerate(vids):
                ctx.progress(base + 0.5 * (1 - base) * k / max(1, len(vids)), "Preparing clips", force=k == 0)
                pre_path = work / f"seg-{k}.mkv"
                pre_args, pre_audio = builder.prerender_args(plan, index, seg, sources[seg.asset_id], spec, pre_path)
                ff.ffmpeg(pre_args, should_cancel=ctx.canceled)
                spec.prerendered[seg.id] = builder.Source(path=pre_path, kind="video", width=W, height=H,
                                                          has_audio=pre_audio)
            timings["prerender"] = round(time.monotonic() - t, 2)
            base += 0.5 * (1 - base)
        tmp_out = work / "out.mp4"
        cmd = builder.build(plan, index, sources, spec, tmp_out)
        if quality == "export":
            cmd.args[-1:-1] = ["-metadata", f"comment={AI_TAG}", "-metadata", "encoded_by=SEKT (sektvideo.com)"]
        t = time.monotonic()
        label = "Rendering preview" if quality == "preview" else "Rendering final video"
        ff.ffmpeg(cmd.args, duration=cmd.duration,
                  on_progress=lambda f: ctx.progress(base + (1 - base) * f * 0.97, label, force=False),
                  should_cancel=ctx.canceled)
        timings["render"] = round(time.monotonic() - t, 2)
        if quality == "export" and plan.audio.normalize:
            t = time.monotonic()
            ctx.progress(0.985, "Matching loudness", force=True)
            _loudness_pass(tmp_out, plan.audio.target_lufs, work)
            timings["loudness"] = round(time.monotonic() - t, 2)
        with open(tmp_out, "rb") as src, open(out_path, "wb") as dst:  # one sequential write to the bucket
            while chunk := src.read(8 * 1024 * 1024):
                dst.write(chunk)
        size = tmp_out.stat().st_size
    except ff.Canceled as e:
        raise jobs.JobCanceled() from e
    finally:
        for f in work.glob("*"):
            f.unlink(missing_ok=True)
        work.rmdir()
    timings["total"] = round(time.monotonic() - t_start, 2)
    return {"duration": cmd.duration, "width": cmd.width, "height": cmd.height, "timings": timings,
            "size_bytes": size}


def _loudness_pass(path: Path, target: float, work: Path) -> None:
    """Second loudness pass: single-pass loudnorm on a mix lands 1-3 LU off target. Measure the result and apply
    the exact gain (with a true-peak limiter), re-encoding audio only."""
    measured = an.integrated_loudness(path, 600)
    if measured <= -59 or abs(measured - target) < 0.5:
        return
    gain = max(-12.0, min(12.0, target - measured))
    tmp = work / "loud.mp4"
    ff.ffmpeg(["-i", str(path), "-map", "0:v", "-map", "0:a", "-map_metadata", "0", "-c:v", "copy", "-af",
               f"volume={gain:.2f}dB,alimiter=limit=0.84:level=false,aresample=48000", "-c:a", "aac", "-b:a", "192k",
               "-movflags", "+faststart", str(tmp)])
    tmp.replace(path)


@jobs.handler("preview")
def handle_preview(ctx: jobs.JobContext) -> dict:
    number = ctx.payload["version"]
    v = get_version(ctx.project_id, number)
    if not v:
        raise RuntimeError("version gone")
    plan = EditPlan.model_validate(v["plan"])
    # the badge is part of the picture: an upgrade must not reuse a badged preview
    h = plan_hash(v["plan"], "preview540" + ("-badge" if wants_badge(ctx.uid) else ""))
    key = f"{project_prefix(ctx.uid, ctx.project_id)}/previews/{h}.mp4"
    if storage.exists(key):  # same plan rendered before (e.g. after undo) -> reuse
        db().update(VERSIONS, v["id"], {"preview_key": key, "preview_hash": h})
        return {"cached": True, "key": key}
    ctx.progress(0.01, "Rendering preview", force=True)
    res = render(ctx, plan, quality="preview", out_key=key, short_side=540)
    if get_version(ctx.project_id, number):
        db().update(VERSIONS, v["id"], {"preview_key": key, "preview_hash": h})
    return res | {"key": key}


@jobs.handler("export")
def handle_export(ctx: jobs.JobContext) -> dict:
    export_id = ctx.payload["export_id"]
    e = db().get(EXPORTS, export_id)
    v = get_version(ctx.project_id, e["version"]) if e else None
    if not e or not v:
        raise RuntimeError("export gone")
    db().update(EXPORTS, export_id, {"status": "rendering"})
    plan = EditPlan.model_validate(v["plan"])
    preset = EXPORT_PRESETS[e["preset"]]
    key = f"{project_prefix(ctx.uid, ctx.project_id)}/exports/{export_id}.mp4"
    plan.audio.target_lufs = preset["lufs"]
    ctx.progress(0.01, "Rendering final video", force=True)
    res = render(ctx, plan, quality="export", out_key=key, short_side=preset["short"],
                 aspect_override=preset["aspect"], fps=preset["fps"])
    thumb = key.replace(".mp4", ".jpg")
    tmp_thumb = Path("/tmp") / f"sekt-thumb-{export_id}.jpg"
    an.thumbnail(storage.local_path(key), tmp_thumb, min(1.5, res["duration"] / 3), 640)
    if tmp_thumb.exists():
        storage.local_path(thumb).write_bytes(tmp_thumb.read_bytes())
        tmp_thumb.unlink()
    if db().get(EXPORTS, export_id):
        db().update(EXPORTS, export_id, {
            "status": "done", "key": key, "thumb_key": thumb, "duration": res["duration"], "width": res["width"],
            "height": res["height"], "size_bytes": res["size_bytes"], "render_seconds": res["timings"]["total"],
            "finished_at": now_iso()})
    return res | {"key": key}


def _export_failed(job: dict, err: str) -> None:
    eid = job["payload"].get("export_id")
    if eid and db().get(EXPORTS, eid):
        db().update(EXPORTS, eid, {"status": "canceled" if err == "canceled" else "failed"})


jobs.FAIL_HOOKS["export"] = _export_failed
