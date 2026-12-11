"""Plan -> ffmpeg argument list. Pure function: no I/O, no shell strings, fully testable."""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from ..media.ffmpeg import TONEMAP
from ..plan.footage import FootageIndex
from ..plan.schema import CARD, EditPlan, Overlay, Segment, output_size

XFADE = {"crossfade": "fade", "dip_black": "fadeblack", "dip_white": "fadewhite", "slide": "slideleft",
         "wipe": "wipeleft", "zoom": "zoomin", "whip": "smoothleft", "flash": "fadewhite", "slide_up": "slideup",
         "blur": "hblur", "pixelize": "pixelize", "circle": "circleopen", "squeeze": "squeezeh"}
FMT_A = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
SPEECH_LUFS = -20.0  # talking clips are levelled to this before the mix (the final loudness pass sets the output)


@dataclass
class Source:
    path: Path
    kind: str  # video | image | audio | card
    width: int
    height: int
    has_audio: bool
    hdr: bool = False  # tone-mapped to SDR after the crop/scale (cheap at output size)


@dataclass
class RenderSpec:
    short_side: int = 540
    fps: int = 30
    quality: str = "preview"  # preview | export
    music_path: Path | None = None
    ass_path: Path | None = None
    fonts_dir: Path | None = None  # bundled fonts (assets/fonts) for the captions and on-screen text
    stab_paths: dict[str, Path] = field(default_factory=dict)  # segment id -> vidstab transforms
    aspect_override: str | None = None
    # segment id -> [(seconds into the segment's output, subject x 0..1)]: the crop pans with the subject
    tracks: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    logo_path: Path | None = None  # brand kit logo for the watermark
    badge_path: Path | None = None  # the "Made with SEKT" mark on free-plan renders (paid plans render without it)
    # segment id -> that segment rendered on its own at the output size (exports; see prerender_args)
    prerendered: dict[str, Source] = field(default_factory=dict)
    # graphics laid over the picture, under the text: (start seconds, x, y, transparent video)
    elements: list[tuple[float, int, int, Path]] = field(default_factory=list)
    overlay_masks: dict[str, Path] = field(default_factory=dict)  # overlay id -> rounded-corner mask
    sfx: list[tuple[float, Path, float]] = field(default_factory=list)  # (start, sound file, volume)
    voice: list[tuple[float, Path, float, bool]] = field(default_factory=list)  # (start, spoken line, volume, duck)
    # encoder options (exports, plan-gated in api/editor.py): H.264 or HEVC, "High quality" = CRF 16 + slower preset
    codec: str = "h264"
    hq: bool = False
    # chunked exports (render/chunks.py): render only segments [lo, hi) as picture-only, starting at output frame
    # `frame0` of the whole video, `frames` long; the clips' joined sound goes to `audio_out` for the final mix
    seg_range: tuple[int, int] | None = None
    frame0: int = 0
    frames: int = 0
    audio_out: Path | None = None


@dataclass
class BuiltCommand:
    args: list[str]
    duration: float
    width: int
    height: int


def output_dims(plan: EditPlan, index: FootageIndex, short_side: int, aspect_override: str | None = None) -> tuple[int, int]:
    first = next((index.assets[s.asset_id] for s in plan.segments if s.asset_id in index.assets), None)
    src_aspect = first.aspect if first else 16 / 9
    p = plan
    if aspect_override:
        p = plan.model_copy(deep=True)
        p.reframe.aspect = aspect_override  # type: ignore[assignment]
    return output_size(p.output_aspect(src_aspect), short_side)


def crop_center(plan: EditPlan, index: FootageIndex, seg: Segment) -> tuple[float, float]:
    """Where the crop is centred: the hand-placed spot (reframe mode "manual"), else the subject."""
    fx, fy = subject_center(index, seg)
    if plan.reframe.mode == "manual":
        fx = plan.reframe.x if plan.reframe.x is not None else fx
        fy = plan.reframe.y if plan.reframe.y is not None else fy
    return fx, fy


def subject_center(index: FootageIndex, seg: Segment) -> tuple[float, float]:
    """Where the subject is (0..1) in this segment: median face position, else frame centre."""
    a = index.assets.get(seg.asset_id)
    if not a:
        return 0.5, 0.5
    # the people tracks (YuNet: faces at any angle) win over the older per-shot face guess: the person on screen
    # longest in this clip, at the median of their head positions
    best: list[list[float]] = []
    for person in a.people or []:
        pts = [pt for tr in person.tracks for pt in tr.pts if seg.start <= pt[0] <= seg.end]
        if len(pts) > len(best):
            best = pts
    if len(best) >= 3:
        return median(pt[1] for pt in best), median(pt[2] for pt in best)
    xs = [sh.face_x for sh in a.shots_in(seg.start, seg.end) if sh.face_x is not None and sh.faces > 0.2]
    ys = [sh.face_y for sh in a.shots_in(seg.start, seg.end) if sh.face_y is not None and sh.faces > 0.2]
    return (median(xs) if xs else 0.5), (median(ys) if ys else 0.45)


def _atempo(speed: float) -> list[str]:
    out, s = [], speed
    while s > 2.0:
        out.append("atempo=2.0")
        s /= 2.0
    while s < 0.5:
        out.append("atempo=0.5")
        s /= 0.5
    if abs(s - 1.0) > 1e-3:
        out.append(f"atempo={s:.4f}")
    return out


def track_expr(points: list[tuple[float, float]]) -> str:
    """ffmpeg expression for the subject's x position over time t: straight lines between the tracked points."""
    pts = sorted(points)
    expr = f"{pts[-1][1]:.4f}"
    for (t0, x0), (t1, x1) in reversed(list(zip(pts, pts[1:]))):
        span = max(1e-3, t1 - t0)
        expr = f"if(lt(t,{t1:.3f}),{x0:.4f}+({x1 - x0:.4f})*(t-{t0:.3f})/{span:.3f},{expr})"
    return f"if(lt(t,{pts[0][0]:.3f}),{pts[0][1]:.4f},{expr})"


def punch_zooms(plan: EditPlan, index: FootageIndex) -> dict[str, float]:
    """Segment id -> zoom for the punch-in look: each cut between two clips of the same take toggles between the
    normal and the tighter framing; a new take starts on the normal one."""
    out: dict[str, float] = {}
    if not plan.punch_in.enabled:
        return out
    tight, prev = False, None
    for seg in plan.segments:
        a = index.assets.get(seg.asset_id)
        jump = prev is not None and prev.asset_id == seg.asset_id and a is not None and a.kind == "video"
        tight = (not tight) if jump else False
        if tight:
            out[seg.id] = plan.punch_in.amount
        prev = seg
    return out


def speech_gain_db(index: FootageIndex, seg: Segment) -> float:
    """Gain that brings a talking clip to a standard speech level (-20 LUFS) before mixing, so the music ducks by the
    same amount however loud the recording was. Clips without speech keep their level (no boosted wind noise)."""
    a = index.assets.get(seg.asset_id)
    if not a or not a.is_speech or a.loudness <= -50:
        return 0.0
    return round(max(-10.0, min(12.0, SPEECH_LUFS - a.loudness)), 1)


def _frame(src: Source, W: int, H: int, mode: str, fx: float, fy: float, tag: str = "0",
           track: list[tuple[float, float]] | None = None, zoom: float = 1.0) -> str:
    """Filter chain that turns a source frame into exactly WxH (following a tracked subject when given). zoom > 1
    crops tighter around the subject (punch-in)."""
    R = W / H
    sa = src.width / src.height if src.width and src.height else R
    if zoom > 1.001 and mode != "fit":
        if mode == "center":
            fx, fy = 0.5, 0.5
        # the largest WxH-shaped window, shrunk by the zoom, centred on the subject (faces in the upper part)
        cw = f"ih*{R:.6f}" if sa > R else "iw"
        ch = "ih" if sa > R else f"iw/{R:.6f}"
        x = track_expr(track) if (track and mode == "subject") else f"{fx:.4f}"
        y_bias = 0.5 if mode == "center" else 0.42
        return (f"crop=w='trunc({cw}/{zoom:.4f}/2)*2':h='trunc({ch}/{zoom:.4f}/2)*2':"
                f"x='max(0,min(iw-ow,({x})*iw-ow/2))':y='max(0,min(ih-oh,{fy:.4f}*ih-oh*{y_bias}))',"
                f"scale={W}:{H}:flags=lanczos")
    if abs(sa - R) < 0.02:
        return f"scale={W}:{H}:flags=lanczos"
    if mode == "fit":
        return (f"split=2[bgs{tag}][fgs{tag}];[bgs{tag}]scale={W}:{H}:force_original_aspect_ratio=increase,"
                f"crop={W}:{H},boxblur=24:2,eq=brightness=-0.06[bg{tag}];[fgs{tag}]scale={W}:{H}:"
                f"force_original_aspect_ratio=decrease[fg{tag}];[bg{tag}][fg{tag}]overlay=(W-w)/2:(H-h)/2")
    if mode == "center":
        fx, fy = 0.5, 0.5
    if sa > R:  # source is wider: crop the sides, follow the subject horizontally
        x = track_expr(track) if (track and mode == "subject") else f"{fx:.4f}"
        crop = (f"crop=w='trunc(ih*{R:.6f}/2)*2':h='trunc(ih/2)*2':"
                f"x='max(0,min(iw-ow,({x})*iw-ow/2))':y=0")
    else:  # source is taller: crop top/bottom, keep faces in the upper part of the frame
        crop = (f"crop=w='trunc(iw/2)*2':h='trunc(iw/{R:.6f}/2)*2':x=0:"
                f"y='max(0,min(ih-oh,{fy:.4f}*ih-oh*0.42))'")
    return f"{crop},scale={W}:{H}:flags=lanczos"


def _track_at(points: list[tuple[float, float]], t: float) -> float:
    """track_expr's value at time t, in Python."""
    pts = sorted(points)
    if t <= pts[0][0]:
        return pts[0][1]
    for (t0, x0), (t1, x1) in zip(pts, pts[1:]):
        if t < t1:
            return x0 + (x1 - x0) * (t - t0) / max(1e-3, t1 - t0)
    return pts[-1][1]


def frame_point(src: Source, W: int, H: int, mode: str, fx: float, fy: float, nx: float, ny: float, t: float = 0.0,
                track: list[tuple[float, float]] | None = None, zoom: float = 1.0) -> tuple[float, float, float]:
    """Where a point of the source frame (nx, ny in 0..1) lands in the WxH output, and output pixels per source
    pixel: the same crop and scale `_frame` builds, worked out in Python (name tags that follow a head use it).
    t is seconds into the segment's output (for a tracked crop)."""
    iw, ih = float(src.width or W), float(src.height or H)
    R = W / H
    sa = iw / ih
    px, py = nx * iw, ny * ih
    if zoom > 1.001 and mode != "fit":
        if mode == "center":
            fx, fy = 0.5, 0.5
        cw, ch = (ih * R, ih) if sa > R else (iw, iw / R)
        ow, oh = cw / zoom, ch / zoom
        x = _track_at(track, t) if (track and mode == "subject") else fx
        y_bias = 0.5 if mode == "center" else 0.42
        cx0 = max(0.0, min(iw - ow, x * iw - ow / 2))
        cy0 = max(0.0, min(ih - oh, fy * ih - oh * y_bias))
        k = W / ow
        return (px - cx0) * k, (py - cy0) * k, k
    if abs(sa - R) < 0.02:
        return px * W / iw, py * H / ih, W / iw
    if mode == "fit":
        k = min(W / iw, H / ih)
        return (W - iw * k) / 2 + px * k, (H - ih * k) / 2 + py * k, k
    if mode == "center":
        fx, fy = 0.5, 0.5
    if sa > R:  # sides cropped
        ow = ih * R
        x = _track_at(track, t) if (track and mode == "subject") else fx
        cx0 = max(0.0, min(iw - ow, x * iw - ow / 2))
        k = H / ih
        return (px - cx0) * k, py * k, k
    oh = iw / R  # top and bottom cropped
    cy0 = max(0.0, min(ih - oh, fy * ih - oh * 0.42))
    k = W / iw
    return px * k, (py - cy0) * k, k


COLOR_PRESETS = {
    "natural": ["eq=contrast=1.04:saturation=1.06"],
    "warm": ["colorbalance=rs=0.06:gs=0.01:bs=-0.07:rm=0.05:gm=0.0:bm=-0.06:rh=0.03:bh=-0.04", "eq=saturation=1.08"],
    "cool": ["colorbalance=rs=-0.06:bs=0.07:rm=-0.04:bm=0.06:rh=-0.02:bh=0.03", "eq=saturation=1.02"],
    "bw": ["hue=s=0", "eq=contrast=1.12"],
    "film": ["colorbalance=rs=-0.03:gs=0.0:bs=0.05:rh=0.05:gh=0.01:bh=-0.04",
             "eq=contrast=1.06:saturation=0.85:gamma=1.02", "vignette=PI/7"],
    "punchy": ["eq=contrast=1.14:saturation=1.32", "unsharp=5:5:0.4"],
    "golden": ["colorbalance=rs=0.09:gs=0.03:bs=-0.1:rm=0.07:gm=0.02:bm=-0.08:rh=0.05:bh=-0.05",
               "eq=brightness=0.02:saturation=1.12"],
    "moody": ["colorbalance=rs=-0.02:bs=0.06:rm=0.02:bm=-0.02", "eq=brightness=-0.03:contrast=1.12:saturation=0.82",
              "vignette=PI/6"],
    # blockbuster look: teal shadows, warm highlights; kept light in the midtones, where skin sits
    "teal_orange": ["colorbalance=rs=-0.09:gs=0.0:bs=0.09:rm=-0.01:bm=0.01:rh=0.06:gh=0.02:bh=-0.06",
                    "eq=contrast=1.08:saturation=1.06"],
    # faded film: lifted blacks and a warm cast. curves=preset=vintage turned faces purple, so this is built by hand
    "vintage": ["curves=r='0/0.06 0.5/0.52 1/0.96':g='0/0.05 0.5/0.5 1/0.94':b='0/0.09 0.5/0.47 1/0.86'",
                "eq=saturation=0.82", "vignette=PI/7"],
    # bold colour that leaves skin tones alone
    "vibrant": ["vibrance=intensity=0.45", "eq=contrast=1.06:saturation=1.08"],
}


def color_filter(plan: EditPlan) -> str:
    c = plan.color
    parts: list[str] = []
    parts.extend(COLOR_PRESETS.get(c.preset, []))
    if abs(c.warmth) > 1e-3:
        w = c.warmth * 0.12
        parts.append(f"colorbalance=rs={w:.3f}:bs={-w:.3f}:rm={w * 0.8:.3f}:bm={-w * 0.8:.3f}")
    if abs(c.brightness) > 1e-3 or abs(c.contrast - 1) > 1e-3 or abs(c.saturation - 1) > 1e-3:
        parts.append(f"eq=brightness={c.brightness * 0.5:.3f}:contrast={c.contrast:.3f}:saturation={c.saturation:.3f}")
    return ",".join(parts)


def card_input(seg: Segment, W: int, H: int, fps: int) -> list[str]:
    """A generated background: one colour, or a slowly moving gradient (two colours)."""
    cols = (seg.bg or "#0B0B0C").split(",")
    if len(cols) >= 2:
        src = f"gradients=s={W}x{H}:c0={cols[0]}:c1={cols[1]}:n=2:speed=0.008:r={fps}:d={seg.duration:.3f}"
    else:
        src = f"color=c={cols[0]}:s={W}x{H}:r={fps}:d={seg.duration:.3f}"
    return ["-f", "lavfi", "-i", src]


def overlay_geometry(ov: Overlay, W: int, H: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of a b-roll layer in the frame. On vertical video the lower corners stay above the
    platform buttons."""
    vertical = H > W
    even = lambda v: int(v) // 2 * 2  # noqa: E731
    if ov.layout == "full":
        return 0, 0, W, H
    if ov.layout in ("top", "bottom"):
        return 0, 0 if ov.layout == "top" else H - even(H / 2), W, even(H / 2)
    if ov.layout in ("left", "right"):
        return 0 if ov.layout == "left" else W - even(W / 2), 0, even(W / 2), H
    w = even(W * ov.size)
    h = even(w * (5 / 4 if vertical else 9 / 16))
    if ov.layout == "card":
        h = even(w * 3 / 4)
        return (W - w) // 2, even(H * .3 - h / 2), w, h
    mx, my = int(W * .04), int(H * (.07 if vertical else .05))
    low = int(H * (.24 if vertical else .06))
    x = mx if ov.layout.endswith("l") else W - w - mx
    y = my if ov.layout in ("pip_tl", "pip_tr") else H - h - low
    return x, y, w, h


def video_encoder(spec: RenderSpec, W: int, H: int) -> list[str]:
    """Encoder arguments. Exports: CRF with a bitrate cap (YouTube recommends ~8-12 Mbps for 1080p30 and re-encodes
    anyway); the cap scales with 4K, 60 fps and High quality. HEVC gets the hvc1 tag so Apple devices play it."""
    fps = spec.fps
    if spec.quality != "export":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-g", str(fps)]
    big = W * H > 1920 * 1088 * 1.5
    rate = (40 if big else 12) * (1.5 if fps > 30 else 1) * (1.6 if spec.hq else 1)
    cap = ["-maxrate", f"{rate:.0f}M", "-bufsize", f"{rate * 2:.0f}M"]
    preset = "slow" if spec.hq else "medium"
    if spec.codec == "hevc":  # x265 is a step slower than x264 at the same name: slow would double the render
        preset = "medium" if spec.hq else "fast"
        return ["-c:v", "libx265", "-preset", preset, "-crf", "18" if spec.hq else "22", *cap, "-tag:v", "hvc1",
                "-x265-params", f"keyint={fps * 2}:min-keyint={fps}:bframes=3:log-level=error"]
    return ["-c:v", "libx264", "-preset", preset, "-crf", "16" if spec.hq else "19", *cap, "-profile:v", "high",
            "-g", str(fps * 2), "-bf", "2"]


def build(plan: EditPlan, index: FootageIndex, sources: dict[str, Source], spec: RenderSpec,
          out_path: Path) -> BuiltCommand:
    if not plan.segments:
        raise ValueError("the edit is empty")
    W, H = output_dims(plan, index, spec.short_side, spec.aspect_override)
    sources = {**sources, CARD: Source(path=Path("card"), kind="card", width=W, height=H, has_audio=False)}
    fps = spec.fps
    args: list[str] = []
    graph: list[str] = []
    chunk = spec.seg_range is not None
    lo, hi = spec.seg_range or (0, len(plan.segments))
    segs = plan.segments[lo:hi]
    n = len(segs)
    if chunk and (spec.music_path is not None or spec.voice or spec.sfx):
        raise ValueError("a chunk is picture only: music, voice and sound effects are mixed in the final pass")

    for i, seg in enumerate(segs):
        src = spec.prerendered.get(seg.id) or sources[seg.asset_id]
        if seg.id in spec.prerendered:
            args += ["-threads", "2", "-i", str(src.path)]
        elif src.kind == "card":
            args += card_input(seg, W, H, fps)
        elif src.kind == "image":
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{seg.duration:.3f}", "-i", str(src.path)]
        else:
            # capped decoder threads: one decoder per segment, so the default (one per core each) oversubscribes
            args += ["-threads", "2", "-ss", f"{seg.start:.3f}", "-t", f"{seg.src_duration:.3f}", "-i", str(src.path)]

    for i, seg in enumerate(segs):
        dur = seg.duration
        if seg.id in spec.prerendered:
            # already WxH at the output frame rate, speed and volume applied: just line it up
            pre = spec.prerendered[seg.id]
            graph.append(f"[{i}:v]setpts=PTS-STARTPTS,fps={fps},setsar=1,format=yuv420p,trim=duration={dur:.3f},"
                         f"setpts=PTS-STARTPTS,fps={fps}[v{i}]")
            if pre.has_audio:
                graph.append(f"[{i}:a]asetpts=PTS-STARTPTS,{FMT_A},apad,atrim=duration={dur:.3f},"
                             f"asetpts=PTS-STARTPTS[a{i}]")
            else:
                graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},{FMT_A}[a{i}]")
            continue
        src = sources[seg.asset_id]
        chain = segment_video_chain(plan, index, seg, src, spec, W, H, str(i))
        graph.append(f"[{i}:v]" + ",".join(chain) + f"[v{i}]")
        achain = segment_audio_chain(seg, src, speech_gain_db(index, seg))
        if achain:
            graph.append(f"[{i}:a]" + ",".join(achain) + f"[a{i}]")
        else:
            graph.append(f"anullsrc=r=48000:cl=stereo,atrim=duration={dur:.3f},{FMT_A}[a{i}]")

    total = plan.total_duration()
    # cuts come from the whole plan (the overlap depends on every clip), a chunk always starts on a hard cut
    cuts = [("cut", 0.0) if i == lo else plan.cut_into(i) for i in range(lo, hi)]
    t0 = spec.frame0 / fps if chunk else 0.0  # where this picture starts on the whole video's timeline
    span = (sum(s.duration for s in segs) - sum(ov for _k, ov in cuts)) if chunk else total
    if n == 1:
        graph.append("[v0]null[vj]")
        graph.append("[a0]anull[aj]")
    elif all(ov <= 0 for _k, ov in cuts):
        graph.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vj][aj]")
    else:
        prev_v, prev_a, length = "v0", "a0", segs[0].duration
        for i in range(1, n):
            kind, ov = cuts[i]
            out_v, out_a = ("vj", "aj") if i == n - 1 else (f"xv{i}", f"xa{i}")
            if ov <= 0:  # a straight cut in a video that also has transitions
                graph.append(f"[{prev_v}][v{i}]concat=n=2:v=1:a=0,fps={fps}[{out_v}]")
                graph.append(f"[{prev_a}][a{i}]concat=n=2:v=0:a=1[{out_a}]")
            else:
                graph.append(f"[{prev_v}][v{i}]xfade=transition={XFADE[kind]}:duration={ov:.3f}:"
                             f"offset={length - ov:.3f}[{out_v}]")
                graph.append(f"[{prev_a}][a{i}]acrossfade=d={ov:.3f}:c1=tri:c2=tri[{out_a}]")
            length += segs[i].duration - ov
            prev_v, prev_a = out_v, out_a

    # ---- video finishing: b-roll layers, colour, graphics, captions/titles, gentle fade out
    fade_at = max(0.0, total - 0.4) - t0
    finish = [f"fade=t=out:st={fade_at:.3f}:d=0.4"] if fade_at < span else []
    if chunk:  # exactly `frames` frames, so the joined chunks stay on the whole video's frame grid
        finish += ["tpad=stop_mode=clone:stop_duration=1", f"trim=end_frame={spec.frames}"]
    finish.append("format=yuv420p")
    wm = plan.watermark
    # overlays after the music input, in this order: the user's logo, then the SEKT badge
    next_input = n + (1 if spec.music_path is not None else 0)
    logo_input = badge_input = None
    if wm.enabled and spec.logo_path is not None:
        logo_input, next_input = next_input, next_input + 1
    if spec.badge_path is not None:
        badge_input, next_input = next_input, next_input + 1
    tail_args: list[str] = []  # inputs after the logo and badge: b-roll, its masks, graphics, sound effects
    extra_audio: list[str] = []
    cur = "vj"
    if chunk:  # graphics, b-roll and captions are timed on the whole video: line the picture up with them
        graph.append(f"[vj]setpts=PTS+{t0:.6f}/TB[vjt]")
        cur = "vjt"
    for k, ov in enumerate(plan.overlays):
        src = sources.get(ov.asset_id)
        if src is None or ov.start >= t0 + span or ov.start + ov.duration <= t0:
            continue
        x, y, w, h = overlay_geometry(ov, W, H)
        inp, next_input = next_input, next_input + 1
        tail_args += ["-threads", "2", "-ss", f"{ov.src_start:.3f}"]
        if src.kind == "image":
            tail_args = tail_args[:-2] + ["-loop", "1", "-framerate", str(fps), "-t", f"{ov.duration:.3f}"]
        else:
            tail_args += ["-t", f"{ov.src_end - ov.src_start:.3f}"]
        tail_args += ["-i", str(src.path)]
        fx, fy = subject_center(index, Segment(id="_", asset_id=ov.asset_id, start=ov.src_start, end=ov.src_end))
        chain = ["setpts=PTS-STARTPTS"]
        if abs(ov.speed - 1) > 1e-3:
            chain.append(f"setpts=PTS/{ov.speed:.4f}")
        chain.append(_frame(src, w, h, "subject", fx, fy, f"o{k}"))
        if src.hdr:
            chain.append(TONEMAP)
        chain += [f"fps={fps}", f"trim=duration={ov.duration:.3f}", "setpts=PTS-STARTPTS", "format=yuva420p"]
        mask = spec.overlay_masks.get(ov.id)
        if mask:
            mi, next_input = next_input, next_input + 1
            tail_args += ["-loop", "1", "-framerate", str(fps), "-t", f"{ov.duration:.3f}", "-i", str(mask)]
            graph.append(f"[{inp}:v]" + ",".join(chain) + f"[ob{k}]")
            graph.append(f"[{mi}:v]format=gray,scale={w}:{h}[om{k}]")
            graph.append(f"[ob{k}][om{k}]alphamerge[oc{k}]")
            pre = f"[oc{k}]"
        else:
            graph.append(f"[{inp}:v]" + ",".join(chain) + f"[oc{k}]")
            pre = f"[oc{k}]"
        fade = min(.15, ov.duration / 3)
        graph.append(f"{pre}fade=t=in:st=0:d={fade:.3f}:alpha=1,"
                     f"fade=t=out:st={max(0.0, ov.duration - fade):.3f}:d={fade:.3f}:alpha=1,"
                     f"setpts=PTS+{ov.start:.3f}/TB[oo{k}]")
        graph.append(f"[{cur}][oo{k}]overlay={x}:{y}:eof_action=pass[ol{k}]")
        cur = f"ol{k}"
        if ov.volume > 0 and src.has_audio and not chunk:
            ms = int(ov.start * 1000)
            graph.append(f"[{inp}:a]asetpts=PTS-STARTPTS,{FMT_A},volume={ov.volume:.3f},"
                         f"atrim=duration={ov.duration:.3f},adelay={ms}|{ms}[oa{k}]")
            extra_audio.append(f"[oa{k}]")
    post = []
    cf = color_filter(plan)
    if cf:
        post.append(cf)
    post += finish_filters(plan)
    if post:
        graph.append(f"[{cur}]" + ",".join(post) + "[vgr]")
        cur = "vgr"
    for k, (start, ex, ey, path) in enumerate(spec.elements):
        inp, next_input = next_input, next_input + 1
        tail_args += ["-i", str(path)]
        graph.append(f"[{inp}:v]setpts=PTS+{start:.3f}/TB[eo{k}]")
        graph.append(f"[{cur}][eo{k}]overlay={ex}:{ey}:eof_action=pass:alpha=premultiplied[el{k}]")
        cur = f"el{k}"
    if spec.ass_path:
        fonts = f":fontsdir='{spec.fonts_dir}'" if spec.fonts_dir else ""
        graph.append(f"[{cur}]ass=filename='{spec.ass_path}'{fonts}[vtx]")
        cur = "vtx"
    if chunk:  # back to the chunk's own clock: the logo and badge are still images looping from 0
        graph.append(f"[{cur}]setpts=PTS-STARTPTS[vrel]")
        cur = "vrel"
    if logo_input is None and badge_input is None:
        graph.append(f"[{cur}]" + ",".join(finish) + "[vout]")
    else:
        if logo_input is not None:
            lw = int(min(W, H) * {"s": 0.16, "m": 0.22, "l": 0.30}[wm.size]) // 2 * 2
            mx, my = int(W * 0.04), int(H * (0.05 if H > W else 0.05))
            # stay out of the Shorts/TikTok side buttons and bottom captions on vertical video
            pos = {"tl": (f"{mx}", f"{my}"), "tr": (f"W-w-{mx}", f"{my}"),
                   "bl": (f"{mx}", f"H-h-{int(H * (0.22 if H > W else 0.06))}"),
                   "br": (f"W-w-{int(W * (0.16 if H > W else 0.04))}", f"H-h-{int(H * (0.22 if H > W else 0.06))}")}[wm.position]
            graph.append(f"[{logo_input}:v]scale={lw}:-2,format=rgba,colorchannelmixer=aa={wm.opacity:.2f}[logo]")
            graph.append(f"[{cur}][logo]overlay={pos[0]}:{pos[1]}:shortest=1[vlogo]")
            cur = "vlogo"
        if badge_input is not None:
            # small, top-left (top-right when the user's own logo sits top-left): clear of captions and app buttons
            bw = int(min(W, H) * 0.24) // 2 * 2
            bx = f"W-w-{int(W * 0.04)}" if (logo_input is not None and wm.position == "tl") else f"{int(W * 0.04)}"
            by = f"{int(H * (0.045 if H > W else 0.05))}"
            graph.append(f"[{badge_input}:v]scale={bw}:-2,format=rgba[badge]")
            graph.append(f"[{cur}][badge]overlay={bx}:{by}:shortest=1[vbadge]")
            cur = "vbadge"
        graph.append(f"[{cur}]" + ",".join(finish) + "[vout]")

    if chunk:
        # the clips' own sound only, exactly as long as this stretch of the edit: the final pass mixes the rest
        graph.append(f"[aj]{FMT_A},apad,atrim=duration={span:.6f}[aout]")
        if logo_input is not None:
            args += ["-loop", "1", "-i", str(spec.logo_path)]
        if badge_input is not None:
            args += ["-loop", "1", "-i", str(spec.badge_path)]
        args += tail_args
        if spec.audio_out is None:
            raise ValueError("a chunk needs audio_out")
        args += ["-filter_complex", ";".join(graph), "-map", "[vout]", *video_encoder(spec, W, H),
                 "-pix_fmt", "yuv420p", "-r", str(fps), "-frames:v", str(spec.frames), "-an", str(out_path),
                 "-map", "[aout]", "-c:a", "pcm_s16le", "-ar", "48000", str(spec.audio_out)]
        return BuiltCommand(args=args, duration=spec.frames / fps, width=W, height=H)

    has_sound = spec.music_path is not None or bool(extra_audio) or bool(spec.voice) or any(
        (spec.prerendered.get(s.id) or sources[s.asset_id]).has_audio and not s.muted and s.volume > 0 for s in plan.segments
        if (spec.prerendered.get(s.id) or sources[s.asset_id]).kind == "video")
    next_input = mix_audio(plan, spec, args, graph, tail_args, n, next_input, total, extra_audio, has_sound)

    venc = video_encoder(spec, W, H)
    aenc = ["-c:a", "aac", "-b:a", "192k" if spec.quality == "export" else "128k"]
    if logo_input is not None:  # after the music input, matching the indexes used in the graph
        args += ["-loop", "1", "-i", str(spec.logo_path)]
    if badge_input is not None:
        args += ["-loop", "1", "-i", str(spec.badge_path)]
    args += tail_args
    args += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]", *venc,
             "-pix_fmt", "yuv420p", "-r", str(fps), *aenc, "-ar", "48000", "-t", f"{total:.3f}",
             "-movflags", "+faststart", str(out_path)]
    return BuiltCommand(args=args, duration=total, width=W, height=H)



def mix_audio(plan: EditPlan, spec: RenderSpec, args: list[str], graph: list[str], tail_args: list[str],
              music_input: int, next_input: int, total: float, extra_audio: list[str], has_sound: bool) -> int:
    """[aj] (the clips' joined sound) -> [aout]: cleanup, voiceover, music with ducking, sound effects, loudness.
    The music goes into `args` (it must be input `music_input`), voice and effects into `tail_args`. Returns the
    next free input index."""
    speech = ["highpass=f=70"]
    if plan.audio.denoise:
        speech.append("afftdn=nr=14:nf=-32:tn=1")
    if plan.audio.voice_boost:
        speech += ["equalizer=f=3200:t=q:w=1.2:g=3", "acompressor=threshold=0.12:ratio=3:attack=8:release=180"]
    graph.append("[aj]" + ",".join(speech) + "[sp]")
    voice = [v for v in spec.voice if v[0] < total]
    if voice:
        # AI voiceover: the clips' own sound dips while the narrator talks, then the narration counts as speech, so
        # the music ducks under it too
        labels = []
        for k, (start, path, volume, _duck) in enumerate(voice):
            inp, next_input = next_input, next_input + 1
            tail_args += ["-i", str(path)]
            ms = int(start * 1000)
            graph.append(f"[{inp}:a]{FMT_A},volume={volume:.3f},adelay={ms}|{ms},apad=whole_dur={total:.3f}[vo{k}]")
            labels.append(f"[vo{k}]")
        if len(labels) > 1:
            graph.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:normalize=0[vo]")
        else:
            graph.append(f"{labels[0]}anull[vo]")
        if any(v[3] for v in voice):
            graph.append("[vo]asplit=2[vo1][vok]")
            graph.append("[sp][vok]sidechaincompress=threshold=0.02:ratio=6:attack=15:release=600:makeup=1[spd]")
            graph.append("[spd][vo1]amix=inputs=2:duration=first:normalize=0[spv]")
        else:
            graph.append("[sp][vo]amix=inputs=2:duration=first:normalize=0[spv]")
        final_a = "spv"
    else:
        final_a = "sp"
    if spec.music_path is not None:
        mi = music_input
        args += ["-stream_loop", "-1", "-i", str(spec.music_path)]
        fo = min(plan.music.fade_out, total / 3)
        graph.append(f"[{mi}:a]atrim=duration={total:.3f},asetpts=PTS-STARTPTS,{FMT_A},"
                     f"volume={plan.music.volume:.3f},afade=t=in:d=0.3,"
                     f"afade=t=out:st={max(0.0, total - fo):.3f}:d={fo:.3f}[mus]")
        if plan.music.duck:
            graph.append(f"[{final_a}]asplit=2[sp1][sc]")
            graph.append("[mus][sc]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=1000:makeup=1[mduck]")
            graph.append("[sp1][mduck]amix=inputs=2:duration=first:normalize=0[mix]")
        else:
            graph.append(f"[{final_a}][mus]amix=inputs=2:duration=first:normalize=0[mix]")
        final_a = "mix"
    for k, (start, path, volume) in enumerate(spec.sfx):
        if start >= total:
            continue
        inp, next_input = next_input, next_input + 1
        tail_args += ["-i", str(path)]
        ms = int(start * 1000)
        graph.append(f"[{inp}:a]{FMT_A},volume={volume:.3f},adelay={ms}|{ms}[sx{k}]")
        extra_audio.append(f"[sx{k}]")
    if extra_audio:
        graph.append(f"[{final_a}]" + "".join(extra_audio)
                     + f"amix=inputs={len(extra_audio) + 1}:duration=first:normalize=0[fx]")
        final_a = "fx"
    tail = []
    # loudnorm on pure digital silence divides by zero loudness and hands the encoder NaNs (the render then fails):
    # only normalise when there is sound to normalise
    if plan.audio.normalize and has_sound:
        tail.append(f"loudnorm=I={plan.audio.target_lufs:.1f}:TP=-1.5:LRA=11")
    tail += [FMT_A, f"afade=t=out:st={max(0.0, total - 0.4):.3f}:d=0.4", f"atrim=duration={total:.3f}"]
    graph.append(f"[{final_a}]" + ",".join(tail) + "[aout]")

    return next_input


def join_args(plan: EditPlan, sources: dict[str, Source], spec: RenderSpec, video_list: Path, audio_list: Path,
              out_path: Path) -> list[str]:
    """The last pass of a chunked export: the chunks' picture joined without re-encoding (concat demuxer), their
    sound joined and mixed once with b-roll sound, voiceover, music and effects, so ducking and loudness run
    over the whole video exactly as in a single render."""
    total = plan.total_duration()
    args = ["-f", "concat", "-safe", "0", "-i", str(video_list), "-f", "concat", "-safe", "0", "-i", str(audio_list)]
    graph = ["[1:a]anull[aj]"]
    music_input = 2
    next_input = music_input + (1 if spec.music_path is not None else 0)
    tail_args: list[str] = []
    extra_audio: list[str] = []
    for k, ov in enumerate(plan.overlays):
        src = sources.get(ov.asset_id)
        if src is None or ov.start >= total or ov.volume <= 0 or not src.has_audio or src.kind != "video":
            continue
        inp, next_input = next_input, next_input + 1
        tail_args += ["-vn", "-ss", f"{ov.src_start:.3f}", "-t", f"{ov.src_end - ov.src_start:.3f}", "-i",
                      str(src.path)]
        ms = int(ov.start * 1000)
        speed = _atempo(ov.speed) if abs(ov.speed - 1) > 1e-3 else []
        graph.append(f"[{inp}:a]" + ",".join(["asetpts=PTS-STARTPTS", *speed, FMT_A, f"volume={ov.volume:.3f}",
                                              f"atrim=duration={ov.duration:.3f}", f"adelay={ms}|{ms}"])
                     + f"[oa{k}]")
        extra_audio.append(f"[oa{k}]")
    has_sound = spec.music_path is not None or bool(extra_audio) or bool(spec.voice) or any(
        sources[s.asset_id].has_audio and not s.muted and s.volume > 0 for s in plan.segments
        if s.asset_id in sources and sources[s.asset_id].kind == "video")
    mix_audio(plan, spec, args, graph, tail_args, music_input, next_input, total, extra_audio, has_sound)
    tag = ["-tag:v", "hvc1"] if spec.codec == "hevc" else []
    return [*args, *tail_args, "-filter_complex", ";".join(graph), "-map", "0:v", "-c:v", "copy", *tag,
            "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-t", f"{total:.3f}",
            "-movflags", "+faststart", str(out_path)]


def segment_video_chain(plan: EditPlan, index: FootageIndex, seg: Segment, src: Source, spec: RenderSpec,
                        W: int, H: int, tag: str) -> list[str]:
    """One segment's source frames -> exactly WxH at the output frame rate (stabilised, sped up, reframed)."""
    fps, dur = spec.fps, seg.duration
    fx, fy = crop_center(plan, index, seg)
    chain: list[str] = []
    if src.kind == "card":
        return ["setpts=PTS-STARTPTS", *clip_filters(seg, W, H, fps, spec.quality), f"fps={fps}", "setsar=1",
                "format=yuv420p", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS", f"fps={fps}"]
    if seg.id in spec.stab_paths:
        chain.append(f"vidstabtransform=input='{spec.stab_paths[seg.id]}':smoothing=18:zoom=4:optzoom=0")
    chain.append("setpts=PTS-STARTPTS")
    if src.kind == "image":
        frames = max(1, int(round(dur * fps)))
        R = W / H
        sa = src.width / src.height if src.width and src.height else R
        crop = (f"crop=w='trunc(ih*{R:.6f}/2)*2':h=ih" if sa > R else f"crop=w=iw:h='trunc(iw/{R:.6f}/2)*2'")
        # slow Ken Burns push-in
        chain += [crop, f"scale={W * 2}:{H * 2}", f"zoompan=z='1+0.08*on/{frames}':x='iw/2-(iw/zoom/2)':"
                  f"y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={fps}"]
    else:
        if abs(seg.speed - 1.0) > 1e-3:
            chain.append(f"setpts=PTS/{seg.speed:.4f}")
        chain.append(_frame(src, W, H, plan.reframe.mode, fx, fy, tag, spec.tracks.get(seg.id),
                            punch_zooms(plan, index).get(seg.id, 1.0)))
        if src.hdr:
            chain.append(TONEMAP)
        if seg.hold > 0:  # freeze-frame: repeat the last frame, with a camera-flash as the picture stops
            p0 = seg.play_duration
            chain.append(f"tpad=stop_mode=clone:stop_duration={seg.hold:.3f}")
            chain.append(f"eq=brightness='0.32*gte(t,{p0:.3f})*max(0,1-(t-{p0:.3f})/0.28)':"
                         f"saturation='1-0.25*gte(t,{p0:.3f})':eval=frame")
    chain += clip_filters(seg, W, H, fps, spec.quality)
    # fps again after the timestamp reset: xfade needs a declared constant frame rate on every input
    chain += [f"fps={fps}", "setsar=1", "format=yuv420p", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS",
              f"fps={fps}"]
    return chain


def motion_filter(seg: Segment, W: int, H: int, fps: int, quality: str) -> str | None:
    """A camera move inside one clip, as a sub-pixel warp of the finished frame. `in` counts frames; the expressions
    describe the window of the picture that fills the screen at that frame."""
    if seg.motion == "none":
        return None
    a = seg.motion_amount
    frames = max(1, int(round(seg.duration * fps)))
    p = f"(in/{frames})"
    cx, cy, z = f"{W / 2}", f"{H / 2}", "1"
    if seg.motion == "push_in":
        z = f"(1+{0.14 * a:.4f}*{p})"
    elif seg.motion == "pull_out":
        z = f"(1+{0.14 * a:.4f}*(1-{p}))"
    elif seg.motion in ("pan_left", "pan_right", "tilt_up", "tilt_down"):
        z = f"{1 + 0.12 * a:.4f}"
        room = 0.05 * a
        sign = 1 if seg.motion in ("pan_left", "tilt_up") else -1
        if seg.motion.startswith("pan"):
            cx = f"({W / 2}+{W * room * sign:.2f}*(1-2*{p}))"
        else:
            cy = f"({H / 2}+{H * room * sign:.2f}*(1-2*{p}))"
    elif seg.motion == "shake":
        z = f"{1 + 0.06 * a:.4f}"
        cx = f"({W / 2}+{W * 0.012 * a:.2f}*sin(in*1.9)+{W * 0.006 * a:.2f}*sin(in*3.1))"
        cy = f"({H / 2}+{H * 0.008 * a:.2f}*sin(in*2.3+1))"
    elif seg.motion == "pulse":
        z = f"(1+{0.05 * a:.4f}*abs(sin(in*{math.pi / fps * 2:.5f})))"
    x0, x1 = f"{cx}-{W / 2}/{z}", f"{cx}+{W / 2}/{z}"
    y0, y1 = f"{cy}-{H / 2}/{z}", f"{cy}+{H / 2}/{z}"
    interp = "cubic" if quality == "export" else "linear"
    return (f"perspective=x0='{x0}':y0='{y0}':x1='{x1}':y1='{y0}':x2='{x0}':y2='{y1}':x3='{x1}':y3='{y1}':"
            f"interpolation={interp}:eval=frame")


FX = {"bw": "hue=s=0", "sepia": "colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131",
      "grain": "noise=alls=12:allf=t", "mirror": "hflip", "flip": "vflip", "invert": "negate",
      "vignette": "vignette=PI/6", "sharpen": "unsharp=5:5:0.7",
      "flash_in": "eq=brightness='0.6*max(0,1-t/0.22)':eval=frame"}


def clip_filters(seg: Segment, W: int, H: int, fps: int, quality: str) -> list[str]:
    """One clip's own look, camera move and effects, on the finished WxH picture."""
    out: list[str] = []
    if seg.look and seg.look != "none":
        out += COLOR_PRESETS.get(seg.look, [])
    mv = motion_filter(seg, W, H, fps, quality)
    if mv:
        out.append(mv)
    shift = max(2, W // 160)
    for fx in seg.fx:
        if fx in FX:
            out.append(FX[fx])
        elif fx == "blur":
            out.append(f"gblur=sigma={W * 0.012:.1f}")
        elif fx == "pixelate":
            out.append(f"scale={max(8, W // 28)}:-2:flags=neighbor,scale={W}:{H}:flags=neighbor")
        elif fx == "rgb_split":
            out.append(f"rgbashift=rh={-shift}:bh={shift}")
        elif fx == "glitch":
            out += [f"rgbashift=rh={-shift * 3}:gv={shift}:bh={shift * 3}", "noise=alls=18:allf=t"]
        elif fx == "vhs":
            out += ["eq=saturation=1.3:contrast=0.94:brightness=0.02", f"rgbashift=rh={shift}:bh={-shift}",
                    "gblur=sigma=0.7", "noise=alls=14:allf=t"]
    return out


def finish_filters(plan: EditPlan) -> list[str]:
    f = plan.finish
    out: list[str] = []
    if f.sharpen > 0:
        out.append(f"unsharp=5:5:{f.sharpen * 1.2:.2f}")
    if f.vignette > 0:
        out.append(f"vignette=angle=PI/{8 - 4 * f.vignette:.2f}")
    if f.grain > 0:
        out.append(f"noise=alls={int(6 + 22 * f.grain)}:allf=t")
    if f.letterbox > 0:
        out.append(f"drawbox=x=0:y=0:w=iw:h=ih*{f.letterbox:.3f}:color=black:t=fill")
        out.append(f"drawbox=x=0:y=ih*{1 - f.letterbox:.3f}:w=iw:h=ih*{f.letterbox:.3f}:color=black:t=fill")
    return out


def segment_audio_chain(seg: Segment, src: Source, gain_db: float = 0.0) -> list[str]:
    """The segment's own sound (speech levelled, speed, volume, click-free cut edges), or [] when it has none."""
    if not (src.kind == "video" and src.has_audio and not seg.muted and seg.volume > 0):
        return []
    dur = seg.duration
    achain = ["asetpts=PTS-STARTPTS", *_atempo(seg.speed)]
    if abs(gain_db) >= 0.1:
        achain.append(f"volume={gain_db:.1f}dB")
    if abs(seg.volume - 1.0) > 1e-3:
        achain.append(f"volume={seg.volume:.3f}")
    achain += [FMT_A, "apad", f"atrim=duration={dur:.3f}", "asetpts=PTS-STARTPTS"]
    # 15ms fades at each cut so jump cuts don't click
    achain += ["afade=t=in:d=0.015", f"afade=t=out:st={max(0.0, seg.play_duration - 0.015):.3f}:d=0.015"]
    return achain


def prerender_args(plan: EditPlan, index: FootageIndex, seg: Segment, src: Source, spec: RenderSpec,
                   out_path: Path) -> tuple[list[str], bool]:
    """Render one video segment on its own, already at the output size. Exports do this first so the final pass
    never holds more than one full-resolution source in memory: 20+ 4K inputs open at once got ffmpeg killed.
    Returns (args, has_audio)."""
    W, H = output_dims(plan, index, spec.short_side, spec.aspect_override)
    vchain = segment_video_chain(plan, index, seg, src, spec, W, H, "0")
    achain = segment_audio_chain(seg, src, speech_gain_db(index, seg))
    graph = ["[0:v]" + ",".join(vchain) + "[v]"]
    maps = ["-map", "[v]"]
    if achain:
        graph.append("[0:a]" + ",".join(achain) + "[a]")
        maps += ["-map", "[a]", "-c:a", "pcm_s16le", "-ar", "48000"]
    # near-lossless intermediate: it gets encoded once more in the final pass
    args = ["-threads", "4", "-ss", f"{seg.start:.3f}", "-t", f"{seg.src_duration:.3f}", "-i", str(src.path),
            "-filter_complex", ";".join(graph), *maps, "-c:v", "libx264", "-preset", "veryfast", "-crf", "15",
            "-g", str(spec.fps), "-pix_fmt", "yuv420p", "-t", f"{seg.duration:.3f}", str(out_path)]
    return args, bool(achain)


def stab_detect_args(src: Source, seg: Segment, trf: Path) -> list[str]:
    return ["-ss", f"{seg.start:.3f}", "-t", f"{seg.src_duration:.3f}", "-i", str(src.path),
            "-vf", f"vidstabdetect=shakiness=6:accuracy=9:result='{trf}'", "-f", "null", "-"]
