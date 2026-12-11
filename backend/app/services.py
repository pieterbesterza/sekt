"""Glue between the store, storage, analysis and the renderer. Job handlers live here."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import shutil
import tempfile
import time
from pathlib import Path

from . import exports, jobs, music, push
from .ai import vision
from .config import settings
from .media import analyze as an
from .media import embed
from .media import ffmpeg as ff
from .plan.footage import AssetIndex, FootageIndex
from .plan.schema import EditPlan
from .plan.schema import CARD
from .render import builder, chunks, pipeline
from .render.captions import FONTS_DIR, build_ass
from .plans import plan_for
from .store import ASSETS, EXPORTS, JOBS, MESSAGES, PROJECTS, USAGE, USERS, VERSIONS, db, new_id, now_iso
from .storage import asset_prefix, chunk_prefix, project_prefix, storage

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


def visual_missing(assets: list[dict], seconds: float = 35.0) -> int:
    """Visual vectors for clips analysed before visual search existed: built when the agent first searches, inside a
    time budget (what doesn't fit is done on the next search). Returns how many clips were indexed."""
    if not embed.available():
        return 0
    deadline = time.monotonic() + seconds
    done = 0
    for a in assets:
        if a.get("status") != "ready" or a.get("kind") not in ("video", "image") or not storage.exists(index_key(a)):
            continue
        idx = load_asset_index(a)
        if not idx or not idx.shots or all(s.vis for s in idx.shots):
            continue
        if time.monotonic() > deadline:
            break
        try:
            if embed.embed_asset(idx, source_path(a, prefer_proxy=True), deadline):
                storage.local_path(index_key(a)).write_text(idx.model_dump_json())
                done += 1
        except Exception:  # noqa: BLE001 - search what's indexed
            log.exception("visual backfill failed for %s", a.get("id"))
    return done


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
            ctx.progress(0.98, "Indexing what each shot looks like")
            try:  # visual search (find_visual): on the CPU, no API cost
                embed.embed_asset(idx, seen if seen.exists() else src, time.monotonic() + 240)
            except Exception:  # noqa: BLE001 - the edit works without it; find_visual backfills later
                log.exception("visual index failed for %s", aid)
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


def badge_for(uid: str, quality: str) -> bool:
    """Only exports carry the mark. Previews stay clean so free users judge the edit, not the watermark."""
    return quality == "export" and BADGE.exists() and wants_badge(uid)


RENDERER = "r4"  # bump when the renderer's output changes for the same plan, so cached previews are redone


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


def subject_tracks(plan: EditPlan, index, sources: dict, out_aspect: float, ctx, speakers: bool = False,
                   only: set[str] | None = None) -> dict:
    """For narrower crops (9:16 from 16:9) in subject mode: a smooth virtual camera that pans with the subject
    through each clip (all plans). The path comes from the people analysis already found (YuNet head tracks), so
    no extra decoding; clips without it fall back to a quick face scan. With `speakers` (Creator and Pro), clips
    with two or more people follow whoever is talking (media/speakers.py)."""
    from .media import speakers as spk

    tracks: dict = {}
    if plan.reframe.mode != "subject":
        return tracks
    for seg in plan.segments:
        if only is not None and seg.id not in only:
            continue
        src = sources.get(seg.asset_id)
        a = index.assets.get(seg.asset_id)
        if not src or src.kind != "video" or not a or not src.width or not src.height:
            continue
        if src.width / src.height <= out_aspect + 0.02:
            continue  # nothing is cropped from the sides
        people = spk.people_in(a, seg.start, seg.end)
        try:
            if speakers and len(people) >= 2:
                heads = dict(people[:3])
                act = spk.lip_activity(Path(src.path), seg.start, seg.src_duration, heads, ctx.canceled)
                runs = spk.speaker_runs(act, spk.speaking(a, seg.start, seg.end), seg.start, seg.end) if act else []
                path = spk.speaker_path(runs, heads, seg.start, seg.speed) if len({r[2] for r in runs}) > 1 else []
                if path:
                    tracks[seg.id] = path
                    continue
            if people:
                hits = [(p[0] - seg.start, p[1]) for p in people[0][1]]
                if len(hits) >= 2:
                    tracks[seg.id] = [(round(t / seg.speed, 3), x) for t, x in an.camera_path(hits, seg.src_duration)]
                    continue
        except ff.Canceled:
            raise
        except Exception:  # noqa: BLE001 - framing is a nicety; the static crop is the fallback
            log.exception("speaker framing failed for %s", seg.id)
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
                    fx, fy = builder.crop_center(plan, index, seg)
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


class Setup:
    """What every render of a plan needs: footage, analysis, sources and the spec's fixed parts."""

    def __init__(self, ctx: jobs.JobContext, plan: EditPlan, quality: str, short_side: int, aspect: str | None,
                 fps: int, codec: str = "h264", hq: bool = False) -> None:
        project = db().get(PROJECTS, ctx.project_id)
        if not project or project["uid"] != ctx.uid:
            raise RuntimeError("project gone")
        self.ctx, self.plan, self.quality = ctx, plan, quality
        self.short_side, self.aspect, self.fps, self.codec, self.hq = short_side, aspect, fps, codec, hq
        self.assets = project_assets(ctx.project_id)
        self.index = project_index(self.assets)
        self.sources = render_sources(self.assets, self.index, quality)
        if any(seg.asset_id not in self.sources and seg.asset_id != CARD for seg in plan.segments):
            raise RuntimeError("some clips used by this edit were deleted or aren't analysed yet")
        self.W, self.H = builder.output_dims(plan, self.index, short_side, aspect)
        self.speakers = plan_for(db().get(USERS, ctx.uid)).limits.speaker_framing

    def spec(self, music: bool = True) -> builder.RenderSpec:
        spec = builder.RenderSpec(short_side=self.short_side, fps=self.fps, quality=self.quality,
                                  music_path=_music_path(self.ctx.project_id, self.plan.music.track) if music else None,
                                  aspect_override=self.aspect, codec=self.codec, hq=self.hq)
        if FONTS_DIR.is_dir():
            spec.fonts_dir = FONTS_DIR
        if badge_for(self.ctx.uid, self.quality):
            spec.badge_path = BADGE
        if self.plan.watermark.enabled:  # the brand kit logo, when the user has one
            logo_key = f"users/{self.ctx.uid}/brand/logo.png"
            if storage.exists(logo_key):
                spec.logo_path = storage.local_path(logo_key)
        return spec

    def tracks(self, only: set[str] | None = None) -> dict:
        return cached_tracks(self.ctx, self.plan, self.index, self.sources, self.W / self.H, self.speakers, only)


TRACKS_VERSION = "t2"


def cached_tracks(ctx, plan: EditPlan, index, sources: dict, out_aspect: float, speakers: bool,
                  only: set[str] | None = None) -> dict:
    """subject_tracks, remembered per clip (speaker framing decodes the clip, so previews and every export of the
    same clip shouldn't redo it). The key is everything the path depends on."""
    if plan.reframe.mode != "subject":
        return {}
    prefix = f"{chunk_prefix(ctx.uid, ctx.project_id)}/tracks"
    out, todo = {}, set()
    keys = {}
    for seg in plan.segments:
        if only is not None and seg.id not in only:
            continue
        src = sources.get(seg.asset_id)
        raw = json.dumps([TRACKS_VERSION, seg.asset_id, src.path.name if src else "", round(seg.start, 3),
                          round(seg.end, 3), round(seg.speed, 4), round(out_aspect, 3), speakers])
        keys[seg.id] = f"{prefix}/{hashlib.sha256(raw.encode()).hexdigest()[:24]}.json"
        if storage.exists(keys[seg.id]):
            try:
                path = json.loads(storage.local_path(keys[seg.id]).read_text())
                if path:
                    out[seg.id] = [tuple(p) for p in path]
                continue
            except (OSError, ValueError):
                pass
        todo.add(seg.id)
    if todo:
        fresh = subject_tracks(plan, index, sources, out_aspect, ctx, speakers=speakers, only=todo)
        for sid in todo:
            out_path = fresh.get(sid) or []
            if out_path:
                out[sid] = out_path
            try:
                storage.local_path(keys[sid]).write_text(json.dumps(out_path))
            except OSError:
                log.warning("couldn't cache the track for %s", sid)
    return out


def render(ctx: jobs.JobContext, plan: EditPlan, *, quality: str, out_key: str, short_side: int,
           aspect_override: str | None = None, fps: int = 30, codec: str = "h264", hq: bool = False) -> dict:
    """One pass over the whole plan: previews, and exports too short to be worth splitting (see export_chunked)."""
    t_start = time.monotonic()
    S = Setup(ctx, plan, quality, short_side, aspect_override, fps, codec, hq)
    index, sources, W, H = S.index, S.sources, S.W, S.H
    out_path = storage.local_path(out_key)
    # scratch work happens on local disk (/tmp), not on the bucket mount
    work = Path("/tmp") / f"sekt-work-{ctx.id}"
    work.mkdir(parents=True, exist_ok=True)
    timings: dict[str, float] = {}
    try:
        spec = S.spec()
        spec.tracks = S.tracks()
        if plan.elements:
            ctx.progress(0.01, "Drawing graphics", force=True)
        t = time.monotonic()
        pipeline.prepare_layers(plan, spec, work, W, H, index, follow_paths(plan, index, sources, spec, W, H),
                                project_prefix(ctx.uid, ctx.project_id))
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
            cmd.args[-1:-1] = EXPORT_METADATA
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
        _copy_out(tmp_out, out_path)
        size = tmp_out.stat().st_size
    except ff.Canceled as e:
        raise jobs.JobCanceled() from e
    finally:
        shutil.rmtree(work, ignore_errors=True)
    timings["total"] = round(time.monotonic() - t_start, 2)
    return {"duration": cmd.duration, "width": cmd.width, "height": cmd.height, "timings": timings,
            "size_bytes": size}


EXPORT_METADATA = ["-metadata", f"comment={AI_TAG}", "-metadata", "encoded_by=SEKT (sektvideo.com)"]


def _copy_out(src_path: Path, dst_path: Path) -> None:
    """One sequential write to the bucket, under a temporary name first so a half-written file is never used."""
    part = dst_path.with_name(dst_path.name + ".part")
    with open(src_path, "rb") as src, open(part, "wb") as dst:
        while chunk := src.read(8 * 1024 * 1024):
            dst.write(chunk)
    part.replace(dst_path)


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


def _main_asset(plan: EditPlan, assets: list[dict]) -> dict | None:
    """The video the edit uses most: its frame rate and size decide the export's."""
    secs: dict[str, float] = {}
    for seg in plan.segments:
        secs[seg.asset_id] = secs.get(seg.asset_id, 0.0) + seg.duration
    vids = {a["id"]: a for a in assets if a.get("kind") == "video"}
    best = max((aid for aid in secs if aid in vids), key=lambda aid: secs[aid], default=None)
    return vids.get(best) if best else None


def export_settings(user: dict | None, project_id: str, plan: EditPlan, preset_id: str, options: dict | None) -> dict:
    """Preset + options + plan + footage -> short side, fps, codec, hq (exports.resolve), plus the preset's look."""
    preset = EXPORT_PRESETS[preset_id]
    main = _main_asset(plan, project_assets(project_id))
    src_short = min(main.get("width") or 0, main.get("height") or 0) if main else None
    st = exports.resolve(preset, options, plan_for(user).limits, (main or {}).get("fps"), src_short or None)
    return st | {"aspect": preset["aspect"], "lufs": preset["lufs"], "label": preset["label"]}


def _dims(aspect: str, short: int) -> tuple[int, int]:
    a, b = (int(x) for x in aspect.split(":"))
    long = int(round(short * max(a, b) / min(a, b) / 2)) * 2
    return (long, short) if a >= b else (short, long)


def _export_chunks(plan: EditPlan, W: int, H: int, st: dict) -> tuple[list[chunks.Chunk], float]:
    factor = chunks.cost_factor(W, H, st["fps"], st["codec"], st["hq"])
    total = plan.total_duration()
    if total < chunks.MIN_CHUNKED_SECONDS:
        f = round(total * st["fps"])
        return [chunks.Chunk(0, len(plan.segments), 0.0, total, 0, f)], factor
    return chunks.plan_chunks(plan, st["fps"], chunks.target_seconds(W, H, st["fps"], st["codec"], st["hq"])), factor


def export_too_slow(user: dict, project_id: str, plan: EditPlan, preset_id: str, options: dict | None) -> str | None:
    """Exports are split into chunks at hard cuts, but one clip can't be split: refuse settings that would make a
    single piece take longer than one render task may run, with a way out."""
    st = export_settings(user, project_id, plan, preset_id, options)
    W, H = _dims(st["aspect"], st["short"])
    parts, factor = _export_chunks(plan, W, H, st)
    worst = chunks.worst_chunk_seconds(parts, factor)
    if worst <= chunks.TASK_BUDGET:
        return None
    heavy = [n for n, on in (("High quality", st["hq"]), ("HEVC", st["codec"] == "hevc"), ("4K", st["short"] > 1080),
                             (f"{st['fps']} fps", st["fps"] > 30)) if on]
    tip = f"Try it without {', '.join(heavy)}" if heavy else "Split the longest clip into shorter ones"
    return (f"One clip in this edit is too long to render in one go at these settings (about {worst / 60:.0f} min "
            f"of work). {tip}, or cut the clip somewhere.")


@jobs.handler("export")
def handle_export(ctx: jobs.JobContext) -> dict:
    export_id = ctx.payload["export_id"]
    e = db().get(EXPORTS, export_id)
    v = get_version(ctx.project_id, e["version"]) if e else None
    if not e or not v:
        raise RuntimeError("export gone")
    if (db().get(JOBS, ctx.id) or {}).get("requeues", 0) > 8:
        raise RuntimeError("This export kept stopping part-way. Please try again.")
    db().update(EXPORTS, export_id, {"status": "rendering"})
    plan = EditPlan.model_validate(v["plan"])
    st = export_settings(db().get(USERS, ctx.uid), ctx.project_id, plan, e["preset"], e.get("options"))
    key = f"{project_prefix(ctx.uid, ctx.project_id)}/exports/{export_id}.mp4"
    plan.audio.target_lufs = st["lufs"]
    ctx.progress(0.01, "Rendering final video", force=True)
    res = export_chunked(ctx, e, plan, st, key)
    if res is None:  # short, or nothing to split at: one pass as before
        res = render(ctx, plan, quality="export", out_key=key, short_side=st["short"], aspect_override=st["aspect"],
                     fps=st["fps"], codec=st["codec"], hq=st["hq"])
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
            "fps": st["fps"], "codec": st["codec"], "hq": st["hq"], "finished_at": now_iso()})
        push.notify(ctx.uid, "Your video is ready", f"{_project_name(ctx.project_id)} · {st['label']}. "
                    "Tap to save or share it.", ctx.project_id, "export")
        from . import lifecycle  # noqa: PLC0415

        try:  # an email only if they've closed SEKT meanwhile (lifecycle.away); never fails the export
            lifecycle.video_ready(ctx.uid, ctx.project_id, export_id, st["label"])
        except Exception:  # noqa: BLE001
            log.exception("video-ready email failed")
    return res | {"key": key}


# ------------------------------------------------------------------ chunked exports (render/chunks.py)
#
# The export job lays out the chunks and their hashes on the export doc (chunk_state: hash -> todo | run:<t>:<est> |
# done), queues one helper ("export_part") so the second worker instance shares the work, renders chunks itself,
# then joins them. Each claim is a transaction, so two workers never render the same chunk. A task may run 30
# minutes (Cloud Tasks): when the next chunk wouldn't fit, the export job hands over to a fresh task
# (jobs.JobRequeued) and carries on where it stopped. Finished chunks are kept (render-cache/, 7 days), so
# exporting again after a small change only renders the chunks that changed.

TASK_LIMIT = 27 * 60  # stop claiming work that wouldn't end before this (Cloud Tasks' deadline is 30 min)
STALE_FLOOR = 5 * 60  # a running chunk is given up on (its worker died) after 3x its estimate, at least this


def _chunk_key(uid: str, pid: str, h: str, ext: str) -> str:
    return f"{chunk_prefix(uid, pid)}/chunks/{h}.{ext}"


def export_chunked(ctx: jobs.JobContext, e: dict, plan: EditPlan, st: dict, key: str) -> dict | None:
    t_start = time.monotonic()
    if plan.total_duration() < chunks.MIN_CHUNKED_SECONDS:
        return None
    S = Setup(ctx, plan, "export", st["short"], st["aspect"], st["fps"], st["codec"], st["hq"])
    parts, factor = _export_chunks(plan, S.W, S.H, st)
    if len(parts) < 2:
        return None
    eid = e["id"]
    e = db().get(EXPORTS, eid) or e
    if not e.get("chunks") or e.get("chunk_factor") is None:
        _lay_out_chunks(ctx, e, S, parts, factor)
        job = db().get(JOBS, ctx.id) or {}
        todo = sum(1 for v in (db().get(EXPORTS, eid) or {}).get("chunk_state", {}).values() if v == "todo")
        if todo >= 2:
            # in the main lane even for a free export (the free lane runs one job at a time: the export itself);
            # a free export's helper steps aside whenever a paid render is waiting
            jobs.enqueue(uid=ctx.uid, project_id=ctx.project_id, kind="export_part",
                         payload={"export_id": eid, "free": not job.get("priority", True)},
                         message="Helping with an export")
    tracks = _load_tracks(ctx, eid)
    total = plan.total_duration()
    try:
        outcome = _chunk_loop(ctx, eid, S, tracks, t_start, helper=False, total=total)
    except ff.Canceled as err:
        raise jobs.JobCanceled() from err
    if outcome == "gone":
        raise jobs.JobCanceled()
    if outcome != "done" or time.monotonic() - t_start > TASK_LIMIT - 4 * 60:
        raise jobs.JobRequeued("Rendering final video")
    return _join_chunks(ctx, eid, S, key, t_start)


def _lay_out_chunks(ctx: jobs.JobContext, e: dict, S: Setup, parts: list, factor: float) -> None:
    plan, index, sources = S.plan, S.index, S.sources
    ctx.progress(0.01, "Following the subject" if plan.reframe.mode == "subject" else "Planning the render",
                 force=True)
    spec = S.spec(music=False)
    spec.tracks = S.tracks()
    tracks_key = f"{chunk_prefix(ctx.uid, ctx.project_id)}/chunks/{e['id']}-tracks.json"
    storage.local_path(tracks_key).write_text(json.dumps(spec.tracks))
    ass = build_ass(plan, index, S.W, S.H, follow_paths(plan, index, sources, spec, S.W, S.H)) \
        if plan.captions.enabled or plan.texts else ""
    marks = {aid: f"{src.path.name}:{int(src.hdr)}:{src.width}x{src.height}" for aid, src in sources.items()}
    look = {"W": S.W, "H": S.H, "fps": S.fps, "codec": S.codec, "hq": S.hq, "badge": bool(spec.badge_path),
            "logo": storage.size(f"users/{ctx.uid}/brand/logo.png") if spec.logo_path else 0,
            "speakers": S.speakers}
    punch = builder.punch_zooms(plan, index)
    items, state = [], {}
    for c in parts:
        h = chunks.chunk_hash(plan, c, settings=look, ass_text=ass, asset_marks=marks, tracks=spec.tracks,
                              punch=punch)
        items.append({"h": h, **c.as_dict()})
        cached = all(storage.exists(_chunk_key(ctx.uid, ctx.project_id, h, x)) for x in ("mp4", "wav"))
        state[h] = "done" if cached else "todo"
    db().update(EXPORTS, e["id"], {"chunks": items, "chunk_state": state, "chunk_factor": factor,
                                   "chunk_tracks": tracks_key,
                                   "chunks_cached": sum(1 for v in state.values() if v == "done")})


def _load_tracks(ctx: jobs.JobContext, eid: str) -> dict:
    k = (db().get(EXPORTS, eid) or {}).get("chunk_tracks")
    try:
        raw = json.loads(storage.local_path(k).read_text()) if k and storage.exists(k) else {}
    except (OSError, ValueError):
        raw = {}
    return {sid: [tuple(p) for p in path] for sid, path in raw.items()}


def _stale(state: str, now: float) -> bool:
    try:
        _, t, est = state.split(":")
        return now - float(t) > max(STALE_FLOOR, 3 * float(est))
    except ValueError:
        return True


def claim_chunk(eid: str, budget_left: float) -> dict | None:
    """Atomically take the next chunk to render (todo, or abandoned by a worker that died) whose estimated work fits
    in `budget_left` seconds. None when there's nothing to take."""
    picked: dict = {}

    def fn(doc):
        if not doc or doc.get("status") != "rendering":
            return None
        state = dict(doc.get("chunk_state") or {})
        now = time.time()
        for it in doc.get("chunks") or []:
            cur = state.get(it["h"], "todo")
            est = (it["end"] - it["start"]) * float(doc.get("chunk_factor") or 1.0)
            if (cur == "todo" or (cur.startswith("run:") and _stale(cur, now))) and est * 1.3 <= budget_left:
                state[it["h"]] = f"run:{now:.0f}:{est:.0f}"
                picked.update(it)
                return {**doc, "chunk_state": state}
        return None

    db().transact_update(EXPORTS, eid, fn)
    return picked or None


def _set_chunk(eid: str, h: str, value: str) -> None:
    def fn(doc):
        if not doc:
            return None
        return {**doc, "chunk_state": {**(doc.get("chunk_state") or {}), h: value}}

    db().transact_update(EXPORTS, eid, fn)


def _chunk_loop(ctx: jobs.JobContext, eid: str, S: Setup, tracks: dict, t_start: float, *, helper: bool,
                total: float, priority: bool = True) -> str:
    """Render chunks until none are left: "done" (all rendered), "gone" (export canceled or deleted), "budget" (the
    next one wouldn't fit in this task), "idle" (a helper with nothing to take) or "yield" (a free-lane helper
    stepping aside for a paid render)."""
    alive = _alive_check(eid)
    while True:
        if ctx.canceled():
            raise jobs.JobCanceled()
        doc = db().get(EXPORTS, eid)
        if not doc or doc.get("status") != "rendering":
            return "gone"
        state = doc.get("chunk_state") or {}
        items = doc.get("chunks") or []
        if all(state.get(it["h"]) == "done" for it in items):
            return "done"
        if helper and not priority and jobs.priority_waiting():
            return "yield"
        done_s = sum(it["end"] - it["start"] for it in items if state.get(it["h"]) == "done")
        it = claim_chunk(eid, TASK_LIMIT - (time.monotonic() - t_start))
        if it is None:
            if any(state.get(x["h"], "todo") == "todo" for x in items):
                return "idle" if helper else "budget"  # what's left doesn't fit in this task
            if helper:
                return "idle"
            ctx.progress(0.03 + 0.9 * done_s / total, "Rendering final video (2 workers)")
            time.sleep(3)
            continue
        span = it["end"] - it["start"]
        try:
            render_chunk(ctx, S, it, tracks,
                         on_progress=None if helper else
                         lambda f, d=done_s, sp=span: ctx.progress(0.03 + 0.9 * (d + f * sp) / total,
                                                                   "Rendering final video"),
                         cancel=lambda: ctx.canceled() or not alive())
        except BaseException:
            _set_chunk(eid, it["h"], "todo")  # someone else (or the next task) renders it
            raise
        _set_chunk(eid, it["h"], "done")


def _alive_check(eid: str):
    """For a chunk render's cancel check: is the export still wanted? (Read at most every 5 s.)"""
    last = [0.0, True]

    def alive() -> bool:
        if time.monotonic() - last[0] > 5:
            d = db().get(EXPORTS, eid)
            last[:] = [time.monotonic(), bool(d) and d.get("status") == "rendering"]
        return bool(last[1])

    return alive


def render_chunk(ctx: jobs.JobContext, S: Setup, it: dict, tracks: dict, on_progress=None,
                 cancel=lambda: False) -> None:
    """One chunk's picture (and its clips' own sound, for the final mix) into the cache."""
    plan, index, sources = S.plan, S.index, S.sources
    lo, hi = it["lo"], it["hi"]
    work = Path("/tmp") / f"sekt-chunk-{it['h']}-{ctx.id}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        spec = S.spec(music=False)
        spec.tracks = tracks
        spec.seg_range, spec.frame0, spec.frames = (lo, hi), it["frame0"], it["frames"]
        spec.audio_out = work / "a.wav"
        ids = {seg.id for seg in plan.segments[lo:hi]}
        pipeline.prepare_layers(plan, spec, work, S.W, S.H, index,
                                follow_paths(plan, index, sources, spec, S.W, S.H),
                                window=(it["start"], it["end"]))
        if plan.stabilize:
            pipeline.stabilize(plan, sources, spec, work, cancel=cancel, only=ids)
        pipeline.prerender(plan, index, sources, spec, work, S.W, S.H,
                           lambda k, n: on_progress and on_progress(0.5 * k / max(1, n)), cancel, only=ids)
        out = work / "v.mp4"
        cmd = builder.build(plan, index, sources, spec, out)
        ff.ffmpeg(cmd.args, duration=it["end"] - it["start"],
                  on_progress=lambda f: on_progress and on_progress(0.5 + 0.5 * f), should_cancel=cancel)
        _copy_out(out, storage.local_path(_chunk_key(ctx.uid, ctx.project_id, it["h"], "mp4")))
        _copy_out(spec.audio_out, storage.local_path(_chunk_key(ctx.uid, ctx.project_id, it["h"], "wav")))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _join_chunks(ctx: jobs.JobContext, eid: str, S: Setup, key: str, t_start: float) -> dict:
    plan = S.plan
    doc = db().get(EXPORTS, eid) or {}
    items = doc.get("chunks") or []
    work = Path("/tmp") / f"sekt-join-{ctx.id}"
    work.mkdir(parents=True, exist_ok=True)
    try:
        ctx.progress(0.94, "Mixing the sound", force=True)
        vlist, alist = work / "v.txt", work / "a.txt"
        vlist.write_text("".join(f"file '{storage.local_path(_chunk_key(ctx.uid, ctx.project_id, it['h'], 'mp4'))}'\n"
                                 for it in items))
        alist.write_text("".join(f"file '{storage.local_path(_chunk_key(ctx.uid, ctx.project_id, it['h'], 'wav'))}'\n"
                                 for it in items))
        spec = S.spec()
        pipeline.prepare_sound(plan, spec, project_prefix(ctx.uid, ctx.project_id))
        out = work / "out.mp4"
        args = builder.join_args(plan, S.sources, spec, vlist, alist, out)
        args[-1:-1] = EXPORT_METADATA
        ff.ffmpeg(args, duration=plan.total_duration(), should_cancel=ctx.canceled)
        if plan.audio.normalize:
            ctx.progress(0.985, "Matching loudness", force=True)
            _loudness_pass(out, plan.audio.target_lufs, work)
        _copy_out(out, storage.local_path(key))
        size = out.stat().st_size
    except ff.Canceled as err:
        raise jobs.JobCanceled() from err
    finally:
        shutil.rmtree(work, ignore_errors=True)
    _evict_chunks(ctx.uid, ctx.project_id, {it["h"] for it in items} | {eid})
    total = plan.total_duration()
    return {"duration": round(total, 3), "width": S.W, "height": S.H, "size_bytes": size,
            "timings": {"total": round(time.monotonic() - t_start, 2)}, "chunks": len(items),
            "chunks_cached": doc.get("chunks_cached", 0)}


def _evict_chunks(uid: str, pid: str, keep: set[str]) -> None:
    """Keep the chunks of the newest export of each project (and of any export still rendering); older ones would
    only be reused by exporting an old version again."""
    for e in db().query(EXPORTS, project_id=pid):
        if e.get("status") in ("queued", "rendering"):
            keep |= {it["h"] for it in e.get("chunks") or []} | {e["id"]}
    for k, _size in storage.list_sizes(f"{chunk_prefix(uid, pid)}/chunks"):
        if k.endswith("/"):  # a folder placeholder (gcsfuse makes these): deleting it as a prefix would take every chunk
            continue
        stem = Path(k).name.split(".")[0].removesuffix("-tracks")
        if stem and stem not in keep:
            try:
                storage.delete_prefix(k)
            except Exception as err:  # noqa: BLE001  cleanup must never fail a finished export
                log.warning("chunk cache cleanup skipped %s: %s", k, err)


@jobs.handler("export_part")
def handle_export_part(ctx: jobs.JobContext) -> dict:
    """A helper on the second worker: renders chunks of someone's long export until none are left to take."""
    eid = ctx.payload["export_id"]
    e = db().get(EXPORTS, eid)
    v = get_version(ctx.project_id, e["version"]) if e else None
    if not e or not v or e.get("status") != "rendering" or not e.get("chunks"):
        return {"rendered": 0}
    plan = EditPlan.model_validate(v["plan"])
    st = export_settings(db().get(USERS, ctx.uid), ctx.project_id, plan, e["preset"], e.get("options"))
    S = Setup(ctx, plan, "export", st["short"], st["aspect"], st["fps"], st["codec"], st["hq"])
    try:
        outcome = _chunk_loop(ctx, eid, S, _load_tracks(ctx, eid), time.monotonic(), helper=True,
                              total=plan.total_duration(), priority=not ctx.payload.get("free"))
    except ff.Canceled:
        outcome = "gone"
    return {"outcome": outcome}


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


# ------------------------------------------------------------------ editor handoff (prompt 03.5)

def handoff_file(user: dict, project: dict, number: int, fmt: str) -> tuple[str, str, str]:
    """(file name, media type, text) of one version as an interchange file. The caller checks the plan (SRT is free,
    the timelines are Pro). Frame rate and size follow what an export of this version would use."""
    from . import handoff
    from .plan.schema import output_size
    from .render.captions import output_words

    v = get_version(project["id"], number)
    if not v:
        raise LookupError("No such version")
    plan = EditPlan.model_validate(v["plan"])
    assets = project_assets(project["id"])
    ext, mime = handoff.FORMATS[fmt]
    base = re.sub(r"[^\w\- ]", "", project.get("name") or "SEKT edit").strip().replace(" ", "-") or "SEKT-edit"
    name = f"{base}-v{number}.{ext}"
    if fmt == "srt":
        return name, mime, handoff.srt(output_words(plan, project_index(assets)))
    main = _main_asset(plan, assets)
    fps = exports.snap_fps((main or {}).get("fps"), 60)
    src_aspect = (main["width"] / main["height"]) if main and main.get("width") and main.get("height") else 16 / 9
    W, H = output_size(plan.output_aspect(src_aspect), 1080)
    media = {a["id"]: handoff.Media(name=a.get("filename") or a["id"], duration=float(a.get("duration") or 0) or
                                    3600.0, has_audio=bool(a.get("has_audio", a.get("kind") == "video")),
                                    still=a.get("kind") == "image")
             for a in assets if a.get("kind") in ("video", "image")}
    writer = {"fcpxml": handoff.fcpxml, "xml": handoff.xmeml}.get(fmt)
    text = writer(plan, media, fps, W, H, project.get("name") or "SEKT edit") if writer else \
        handoff.edl(plan, media, fps, project.get("name") or "SEKT edit")
    return name, mime, text
