"""Glue between the store, storage, analysis and the renderer. Job handlers live here."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import tempfile
import time
from pathlib import Path

from . import jobs, music, push
from .ai import vision
from .config import settings
from .media import analyze as an
from .media import ffmpeg as ff
from .plan.footage import AssetIndex, FootageIndex
from .plan.schema import EditPlan
from .plan.schema import CARD
from .render import builder, pipeline
from .render.captions import FONTS_DIR
from .plans import plan_for
from .store import ASSETS, EXPORTS, JOBS, MESSAGES, PROJECTS, USAGE, USERS, VERSIONS, db, new_id, now_iso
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
    """The project's footage and music. A style reference isn't footage: it can never end up in the video."""
    return sorted((a for a in db().query(ASSETS, project_id=project_id) if a.get("role") != "reference"),
                  key=lambda a: (a.get("position", 0), a["created_at"]))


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


PEOPLE_WORDS = re.compile(r"\b(person|people|persons|everyone|everybody|each|who|name|names|named|tag|tags|label|"
                          r"face|faces|head|guest|guests|host|speaker|speakers|him|her|them|he|she|man|woman|guy|"
                          r"girl|freeze|pause|spotlight|introduce|P\d)\b", re.I)


def people_missing(assets: list[dict], message: str) -> int:
    """People detection for clips analysed before it existed, run when a request is about people (it takes ~10 s
    per minute of footage). Returns how many clips were looked at."""
    from .media import people

    if not PEOPLE_WORDS.search(message or "") or not people.available():
        return 0
    todo = []
    for a in assets:
        if a.get("status") == "ready" and a.get("kind") == "video" and storage.exists(index_key(a)):
            idx = load_asset_index(a)
            if idx and idx.people is None:
                todo.append((a, idx))
    if not todo:
        return 0
    from concurrent.futures import ThreadPoolExecutor

    def one(item: tuple[dict, AssetIndex]) -> bool:
        a, idx = item
        try:
            idx.people = people.detect_people(source_path(a, prefer_proxy=True), idx.duration) or []
        except Exception:  # noqa: BLE001 - the edit goes on without it
            log.exception("people backfill failed for %s", a["id"])
            return False
        storage.local_path(index_key(a)).write_text(idx.model_dump_json())
        return True

    with ThreadPoolExecutor(max_workers=2) as ex:
        return sum(ex.map(one, todo[:12]))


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
    # the last clip of an upload is ready: tell them they can start (uploads of long clips take a while)
    others = [x for x in project_assets(a["project_id"]) if x["id"] != aid]
    if not any(x.get("status") in ("uploading", "uploaded", "analyzing") for x in others):
        n = 1 + sum(1 for x in others if x.get("status") == "ready")
        push.notify(ctx.uid, "Your clips are ready", f"{_project_name(a['project_id'])}: SEKT has watched "
                    f"{n} clip{'s' if n > 1 else ''}. Tell it what to make.", a["project_id"], "analyze")
    return {"timings": timings, "duration": idx.duration, "words": len(idx.words), "shots": len(idx.shots)}


def _analyze_failed(job: dict, err: str) -> None:
    aid = job["payload"].get("asset_id")
    if aid and db().get(ASSETS, aid):
        db().update(ASSETS, aid, {"status": "failed",
                                  "error": "Analysis canceled" if err == "canceled" else "Couldn't analyse this file"})


jobs.FAIL_HOOKS["analyze"] = _analyze_failed


# ------------------------------------------------------------------ style reference

@jobs.handler("reference")
def handle_reference(ctx: jobs.JobContext) -> dict:
    """Measure how a reference video is edited, keep the numbers and a short description, delete the video. The file
    is only ever a ruler: nothing of it can reach the user's export, and nobody's video stays on our disks."""
    if ctx.payload.get("link"):
        return _reference_from_link(ctx)
    aid = ctx.payload["asset_id"]
    a = db().get(ASSETS, aid)
    if not a or a["uid"] != ctx.uid:
        raise RuntimeError("reference gone")
    try:
        return _study_reference(ctx, storage.local_path(a["original_key"]))
    finally:
        _drop_reference(a)


def _reference_from_link(ctx: jobs.JobContext) -> dict:
    """The same study, on a video fetched from a link. It only ever lives in this temp folder."""
    from .media import fetch

    p = ctx.payload
    with tempfile.TemporaryDirectory(prefix="sekt-link-") as td:
        ctx.progress(0.03, f"Getting the video from {p['site']}", force=True)
        try:
            src = fetch.download(p["link"], p["site"], Path(td), max_seconds=p["max_seconds"],
                                 max_bytes=min(p["max_bytes"], fetch.MAX_BYTES), canceled=ctx.canceled)
            pr = ff.probe(src)
        except InterruptedError:
            raise jobs.JobCanceled() from None
        except fetch.LinkError as e:
            raise RuntimeError(str(e)) from None
        except ff.FFmpegError:
            raise RuntimeError(f"That link didn't give me a video I can read. {fetch.UPLOAD_INSTEAD}") from None
        if pr.kind != "video" or pr.duration < 0.3:
            raise RuntimeError(f"There's no video at that link, only a photo or sound. {fetch.UPLOAD_INSTEAD}")
        if pr.duration > p["max_seconds"]:
            raise RuntimeError(f"That video is longer than {p['max_seconds'] / 60:.0f} minutes, so I can't study it.")
        return _study_reference(ctx, src)


def _study_reference(ctx: jobs.JobContext, src: Path) -> dict:
    from .media.reference import analyze_style

    ctx.progress(0.1 if not ctx.payload.get("link") else 0.4, "Studying the reference video", force=True)
    dna = analyze_style(src).public()
    ctx.progress(0.7, "Looking at its popups and captions")
    with tempfile.TemporaryDirectory(prefix="sekt-ref-") as td:
        seen, usage = vision.style_notes(src, dna["duration"], Path(td))
    if usage:
        db().put(USAGE, new_id(), {"uid": ctx.uid, "project_id": ctx.project_id, "day": now_iso()[:10],
                                   "created_at": now_iso(), "pool": "vision", **usage})
    dna.update(seen, studied_at=now_iso())  # a new study starts with nothing picked, so the popup opens for it
    db().update(PROJECTS, ctx.project_id, {"reference": dna, "updated_at": now_iso()})
    db().put(MESSAGES, new_id(), {"uid": ctx.uid, "project_id": ctx.project_id, "role": "assistant", "created_at": now_iso(),
                                  "text": reference_summary(dna), "data": {"kind": "reference"}})
    return {"cuts_per_min": dna["cuts_per_min"]}


def reference_summary(dna: dict) -> str:
    pace = f"{dna['cuts_per_min']:.0f} cuts a minute, about {dna['median_shot']:.1f}s a shot"
    caps = "almost no captions" if dna.get("caption_y") is None or dna.get("seen_captions") is False else (
        f"captions {'low in the frame' if dna['caption_y'] > .62 else 'high up' if dna['caption_y'] < .3 else 'mid-frame'}, "
        f"{'word by word' if dna['caption_changes_per_s'] >= 2 else 'in phrases'}")
    moves = f"{dna['zoom_moves']} camera move{'' if dna['zoom_moves'] == 1 else 's'}"
    look = dna["notes"] if isinstance(dna.get("notes"), str) else ""
    return f"I've studied that video: {pace}, {caps}, {moves}. {look}".strip()


def _drop_reference(a: dict) -> None:
    storage.delete_prefix(asset_prefix(a["uid"], a["id"]))
    if a.get("original_key"):
        storage.delete_prefix(a["original_key"])
    db().delete(ASSETS, a["id"])


def _reference_failed(job: dict, err: str) -> None:
    a = db().get(ASSETS, job["payload"].get("asset_id", ""))
    if a:
        _drop_reference(a)
    if err != "canceled":  # nothing else tells them: a reference has no clip in the media panel to show the failure
        reason = (db().get(JOBS, job["id"]) or {}).get("error") or "Something went wrong."
        link_reason = job["payload"].get("link") and not reason.startswith("Something went wrong")
        db().put(MESSAGES, new_id(), {"uid": job["uid"], "project_id": job["project_id"], "role": "assistant",
                                      "created_at": now_iso(), "text": reason if link_reason else f"I couldn't study that video. {reason}",
                                      "data": {"kind": "info"}})


jobs.FAIL_HOOKS["reference"] = _reference_failed


# ------------------------------------------------------------------ render

BADGE = Path(__file__).parent / "data" / "made-with-sekt.png"


def wants_badge(uid: str) -> bool:
    """Free-plan renders carry the "Made with SEKT" mark; any paid plan renders without it."""
    return plan_for(db().get(USERS, uid)).id == "free"


RENDERER = "r3"  # bump when the renderer's output changes for the same plan, so cached previews are redone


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


FOLLOW_STEP = 0.125  # seconds between a following text's positions (8 a second, eased between)


def follow_paths(plan: EditPlan, index: FootageIndex, sources: dict, spec: builder.RenderSpec, W: int,
                 H: int) -> dict[str, list[tuple[float, float, float, float] | None]]:
    """Text id -> where its person's head is (output time, x, top of the head y, head height px; None while they're
    off screen), for texts that follow someone. Smoothed like a camera operator: jitter filtered out, small moves
    eased, a jump on every cut."""
    texts = [t for t in [*plan.texts, *plan.elements] if t.follow]
    if not texts:
        return {}
    from .media.people import head_at, project_people

    pmap = project_people(index.ordered())
    who = {(pid, aid): p for aid, a in index.assets.items() for p in (a.people or [])
           for pid in [pmap.get((aid, p.id))] if pid}
    zooms = builder.punch_zooms(plan, index)
    timeline = plan.timeline()
    out: dict[str, list] = {}
    for t in texts:
        raw: list[tuple[str, tuple[float, float, float, float] | None]] = []
        n = int(t.duration / FOLLOW_STEP) + 1
        for k in range(n):
            tt = t.start + k * FOLLOW_STEP
            seg, t0 = next(((s, s0) for s, s0 in reversed(timeline) if s0 <= tt + 1e-6), timeline[0])
            src, person = sources.get(seg.asset_id), who.get((t.follow, seg.asset_id))
            pt = None
            if person and src and src.kind == "video":
                into = min(tt - t0, seg.play_duration)  # during a freeze-frame the head stays where it stopped
                head = head_at(person, seg.start + into * seg.speed)
                if head:
                    cx, cy, w, h = head
                    fx, fy = builder.subject_center(index, seg)
                    X, Y, kpx = builder.frame_point(src, W, H, plan.reframe.mode, fx, fy, cx, cy - h / 2, into,
                                                    spec.tracks.get(seg.id), zooms.get(seg.id, 1.0))
                    if 0 <= X <= W and -H * 0.1 <= Y <= H:
                        pt = (round(tt, 3), X, Y, h * (src.height or H) * kpx)
            raw.append((seg.id, pt))
        smooth: list = []
        prev = None
        for i, (sid, pt) in enumerate(raw):
            if pt is None:
                smooth.append(None)
                prev = None
                continue
            near = [q for s2, q in raw[max(0, i - 2):i + 3] if q is not None and s2 == sid]  # median of 5, same clip
            x, y, fh = (float(sorted(v)[len(v) // 2]) for v in zip(*[(q[1], q[2], q[3]) for q in near]))
            if prev is not None and prev[0] == sid:  # ease towards the head; hold still for tiny moves
                px, py, ph = prev[1]
                if abs(x - px) < W * 0.008 and abs(y - py) < H * 0.008:
                    x, y = px, py
                else:
                    x, y = px + (x - px) * 0.55, py + (y - py) * 0.55
                fh = ph + (fh - ph) * 0.3
            prev = (sid, (x, y, fh))
            smooth.append((pt[0], round(x, 1), round(y, 1), round(fh, 1)))
        out[t.id] = smooth
    return out


def render_sources(assets: list[dict], index: FootageIndex, quality: str) -> dict[str, builder.Source]:
    sources: dict[str, builder.Source] = {}
    for a in assets:
        if a["id"] in index.assets:
            path = source_path(a, prefer_proxy=quality == "preview")
            sources[a["id"]] = builder.Source(path=path, kind=a["kind"], width=a["width"], height=a["height"],
                                              has_audio=a["has_audio"],
                                              hdr=a["kind"] == "video" and ff.is_hdr(path))
    return sources


def render(ctx: jobs.JobContext, plan: EditPlan, *, quality: str, out_key: str, short_side: int,
           aspect_override: str | None = None, fps: int = 30) -> dict:
    t_start = time.monotonic()
    project = db().get(PROJECTS, ctx.project_id)
    if not project or project["uid"] != ctx.uid:
        raise RuntimeError("project gone")
    assets = project_assets(ctx.project_id)
    index = project_index(assets)
    sources = render_sources(assets, index, quality)
    music_path = _music_path(ctx.project_id, plan.music.track)
    if any(seg.asset_id not in sources and seg.asset_id != CARD for seg in plan.segments):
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
        if plan.elements:
            ctx.progress(0.01, "Drawing graphics", force=True)
        t = time.monotonic()
        pipeline.prepare_layers(plan, spec, work, W, H, index, follow_paths(plan, index, sources, spec, W, H))
        timings["layers"] = round(time.monotonic() - t, 2)
        if plan.stabilize:
            t = time.monotonic()
            pipeline.stabilize(plan, sources, spec, work, lambda k, n: ctx.progress(0.3 * k / max(1, n), "Measuring camera shake"),
                               ctx.canceled)
            timings["stabilize_detect"] = round(time.monotonic() - t, 2)
        base = 0.3 if plan.stabilize else 0.0
        if quality == "export":
            # one segment at a time at the output size, so the final pass only decodes small intermediates
            t = time.monotonic()
            pipeline.prerender(plan, index, sources, spec, work, W, H,
                               lambda k, n: ctx.progress(base + 0.5 * (1 - base) * k / max(1, n), "Preparing clips", force=k == 0),
                               ctx.canceled)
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


def preview_poster(key: str, duration: float) -> None:
    """A still from the preview (same name, .jpg), shown in the player before it plays: without it phones show a
    grey placeholder with a play button until the video loads."""
    poster = key.replace(".mp4", ".jpg")
    if storage.exists(poster) or not storage.exists(key):
        return
    tmp = Path("/tmp") / f"sekt-poster-{Path(key).stem}.jpg"
    try:
        an.best_still(storage.local_path(key), tmp, duration, 540)
        if tmp.exists():
            storage.local_path(poster).write_bytes(tmp.read_bytes())
    except Exception:  # noqa: BLE001 - the player falls back to the first frame
        log.exception("preview poster failed")
    finally:
        tmp.unlink(missing_ok=True)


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
        preview_poster(key, plan.total_duration())
        db().update(VERSIONS, v["id"], {"preview_key": key, "preview_hash": h})
        return {"cached": True, "key": key}
    ctx.progress(0.01, "Rendering preview", force=True)
    res = render(ctx, plan, quality="preview", out_key=key, short_side=540)
    preview_poster(key, res.get("duration") or plan.total_duration())
    if res.get("timings", {}).get("total", 0) > 25:  # a long one: they may have left the app meanwhile
        push.notify(ctx.uid, "Your preview is ready", f"{_project_name(ctx.project_id)}, version {number}.",
                    ctx.project_id, "preview")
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
    an.best_still(storage.local_path(key), tmp_thumb, res["duration"], 640)
    if tmp_thumb.exists():
        storage.local_path(thumb).write_bytes(tmp_thumb.read_bytes())
        tmp_thumb.unlink()
    if db().get(EXPORTS, export_id):
        db().update(EXPORTS, export_id, {
            "status": "done", "key": key, "thumb_key": thumb, "duration": res["duration"], "width": res["width"],
            "height": res["height"], "size_bytes": res["size_bytes"], "render_seconds": res["timings"]["total"],
            "finished_at": now_iso()})
        push.notify(ctx.uid, "Your video is ready", f"{_project_name(ctx.project_id)} · {preset['label']}. "
                    "Tap to save or share it.", ctx.project_id, "export")
    return res | {"key": key}


def _project_name(pid: str) -> str:
    return (db().get(PROJECTS, pid) or {}).get("name") or "Your project"


def _export_failed(job: dict, err: str) -> None:
    eid = job["payload"].get("export_id")
    if eid and db().get(EXPORTS, eid):
        db().update(EXPORTS, eid, {"status": "canceled" if err == "canceled" else "failed"})
        if err != "canceled":
            push.notify(job["uid"], "Your export didn't finish", f"{_project_name(job['project_id'])}: open SEKT "
                        "to try again. It didn't cost anything.", job["project_id"], "export")


jobs.FAIL_HOOKS["export"] = _export_failed
