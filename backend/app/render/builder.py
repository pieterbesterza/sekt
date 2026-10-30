"""Plan -> ffmpeg argument list. Pure function: no I/O, no shell strings, fully testable."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from statistics import median

from ..media.ffmpeg import TONEMAP
from ..plan.footage import FootageIndex
from ..plan.schema import EditPlan, Segment, output_size

XFADE = {"crossfade": "fade", "dip_black": "fadeblack", "dip_white": "fadewhite", "slide": "slideleft",
         "wipe": "wipeleft", "zoom": "zoomin"}
FMT_A = "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo"
SPEECH_LUFS = -20.0  # talking clips are levelled to this before the mix (the final loudness pass sets the output)


@dataclass
class Source:
    path: Path
    kind: str  # video | image | audio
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


@dataclass
class BuiltCommand:
    args: list[str]
    duration: float
    width: int
    height: int


def output_dims(plan: EditPlan, index: FootageIndex, short_side: int, aspect_override: str | None = None) -> tuple[int, int]:
    first = index.assets.get(plan.segments[0].asset_id) if plan.segments else None
    src_aspect = first.aspect if first else 16 / 9
    p = plan
    if aspect_override:
        p = plan.model_copy(deep=True)
        p.reframe.aspect = aspect_override  # type: ignore[assignment]
    return output_size(p.output_aspect(src_aspect), short_side)


def subject_center(index: FootageIndex, seg: Segment) -> tuple[float, float]:
    """Where the subject is (0..1) in this segment: median face position, else frame centre."""
    a = index.assets.get(seg.asset_id)
    if not a:
        return 0.5, 0.5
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


def color_filter(plan: EditPlan) -> str:
    c = plan.color
    parts: list[str] = []
    presets = {
        "natural": ["eq=contrast=1.04:saturation=1.06"],
        "warm": ["colorbalance=rs=0.06:gs=0.01:bs=-0.07:rm=0.05:gm=0.0:bm=-0.06:rh=0.03:bh=-0.04",
                 "eq=saturation=1.08"],
        "cool": ["colorbalance=rs=-0.06:bs=0.07:rm=-0.04:bm=0.06:rh=-0.02:bh=0.03", "eq=saturation=1.02"],
        "bw": ["hue=s=0", "eq=contrast=1.12"],
        "film": ["colorbalance=rs=-0.03:gs=0.0:bs=0.05:rh=0.05:gh=0.01:bh=-0.04",
                 "eq=contrast=1.06:saturation=0.85:gamma=1.02", "vignette=PI/5"],
        "punchy": ["eq=contrast=1.14:saturation=1.32", "unsharp=5:5:0.4"],
        "golden": ["colorbalance=rs=0.09:gs=0.03:bs=-0.1:rm=0.07:gm=0.02:bm=-0.08:rh=0.05:bh=-0.05",
                   "eq=brightness=0.02:saturation=1.12"],
        "moody": ["colorbalance=rs=-0.02:bs=0.06:rm=0.02:bm=-0.02", "eq=brightness=-0.04:contrast=1.14:saturation=0.8",
                  "vignette=PI/4"],
        # blockbuster look: teal shadows, warm skin and highlights
        "teal_orange": ["colorbalance=rs=-0.10:gs=0.0:bs=0.10:rm=-0.02:bm=0.02:rh=0.10:gh=0.03:bh=-0.10",
                        "eq=contrast=1.10:saturation=1.12"],
        # faded film: lifted blacks, softer colour, warm cast
        "vintage": ["curves=preset=vintage", "eq=contrast=0.94:saturation=0.82:brightness=0.02", "vignette=PI/5"],
        # bold colour that leaves skin tones alone
        "vibrant": ["vibrance=intensity=0.45", "eq=contrast=1.06:saturation=1.08"],
    }
    parts.extend(presets.get(c.preset, []))
    if abs(c.warmth) > 1e-3:
        w = c.warmth * 0.12
        parts.append(f"colorbalance=rs={w:.3f}:bs={-w:.3f}:rm={w * 0.8:.3f}:bm={-w * 0.8:.3f}")
    if abs(c.brightness) > 1e-3 or abs(c.contrast - 1) > 1e-3 or abs(c.saturation - 1) > 1e-3:
        parts.append(f"eq=brightness={c.brightness * 0.5:.3f}:contrast={c.contrast:.3f}:saturation={c.saturation:.3f}")
    return ",".join(parts)


def build(plan: EditPlan, index: FootageIndex, sources: dict[str, Source], spec: RenderSpec,
          out_path: Path) -> BuiltCommand:
    if not plan.segments:
        raise ValueError("the edit is empty")
    W, H = output_dims(plan, index, spec.short_side, spec.aspect_override)
    fps = spec.fps
    args: list[str] = []
    graph: list[str] = []
    n = len(plan.segments)

    for i, seg in enumerate(plan.segments):
        src = spec.prerendered.get(seg.id) or sources[seg.asset_id]
        if seg.id in spec.prerendered:
            args += ["-threads", "2", "-i", str(src.path)]
        elif src.kind == "image":
            args += ["-loop", "1", "-framerate", str(fps), "-t", f"{seg.duration:.3f}", "-i", str(src.path)]
        else:
            # capped decoder threads: one decoder per segment, so the default (one per core each) oversubscribes
            args += ["-threads", "2", "-ss", f"{seg.start:.3f}", "-t", f"{seg.src_duration:.3f}", "-i", str(src.path)]

    for i, seg in enumerate(plan.segments):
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

    td = plan.effective_transition()
    total = plan.total_duration()
    if n == 1:
        graph.append("[v0]null[vj]")
        graph.append("[a0]anull[aj]")
    elif td <= 0:
        graph.append("".join(f"[v{i}][a{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=1[vj][aj]")
    else:
        kind = XFADE[plan.transition.type]
        prev_v, prev_a, offset = "v0", "a0", 0.0
        for i in range(1, n):
            offset += plan.segments[i - 1].duration - td
            out_v, out_a = ("vj", "aj") if i == n - 1 else (f"xv{i}", f"xa{i}")
            graph.append(f"[{prev_v}][v{i}]xfade=transition={kind}:duration={td:.3f}:offset={offset:.3f}[{out_v}]")
            graph.append(f"[{prev_a}][a{i}]acrossfade=d={td:.3f}:c1=tri:c2=tri[{out_a}]")
            prev_v, prev_a = out_v, out_a

    # ---- video finishing: colour, captions/titles, gentle fade out
    post = []
    cf = color_filter(plan)
    if cf:
        post.append(cf)
    if spec.ass_path:
        fonts = f":fontsdir='{spec.fonts_dir}'" if spec.fonts_dir else ""
        post.append(f"ass=filename='{spec.ass_path}'{fonts}")
    finish = [f"fade=t=out:st={max(0.0, total - 0.4):.3f}:d=0.4", "format=yuv420p"]
    wm = plan.watermark
    # overlays after the music input, in this order: the user's logo, then the SEKT badge
    next_input = n + (1 if spec.music_path is not None else 0)
    logo_input = badge_input = None
    if wm.enabled and spec.logo_path is not None:
        logo_input, next_input = next_input, next_input + 1
    if spec.badge_path is not None:
        badge_input = next_input
    if logo_input is None and badge_input is None:
        graph.append("[vj]" + ",".join(post + finish) + "[vout]")
    else:
        graph.append("[vj]" + (",".join(post) if post else "null") + "[vpre]")
        cur = "vpre"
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

    # ---- audio finishing: cleanup, music with ducking, loudness
    speech = ["highpass=f=70"]
    if plan.audio.denoise:
        speech.append("afftdn=nr=14:nf=-32:tn=1")
    if plan.audio.voice_boost:
        speech += ["equalizer=f=3200:t=q:w=1.2:g=3", "acompressor=threshold=0.12:ratio=3:attack=8:release=180"]
    graph.append("[aj]" + ",".join(speech) + "[sp]")
    final_a = "sp"
    if spec.music_path is not None:
        mi = n
        args += ["-stream_loop", "-1", "-i", str(spec.music_path)]
        fo = min(plan.music.fade_out, total / 3)
        graph.append(f"[{mi}:a]atrim=duration={total:.3f},asetpts=PTS-STARTPTS,{FMT_A},"
                     f"volume={plan.music.volume:.3f},afade=t=in:d=0.3,"
                     f"afade=t=out:st={max(0.0, total - fo):.3f}:d={fo:.3f}[mus]")
        if plan.music.duck:
            graph.append("[sp]asplit=2[sp1][sc]")
            graph.append("[mus][sc]sidechaincompress=threshold=0.025:ratio=8:attack=20:release=1000:makeup=1[mduck]")
            graph.append("[sp1][mduck]amix=inputs=2:duration=first:normalize=0[mix]")
        else:
            graph.append("[sp][mus]amix=inputs=2:duration=first:normalize=0[mix]")
        final_a = "mix"
    tail = []
    # loudnorm on pure digital silence divides by zero loudness and hands the encoder NaNs (the render then fails):
    # only normalise when there is sound to normalise
    has_sound = spec.music_path is not None or any(
        (spec.prerendered.get(s.id) or sources[s.asset_id]).has_audio and not s.muted and s.volume > 0 for s in plan.segments
        if (spec.prerendered.get(s.id) or sources[s.asset_id]).kind == "video")
    if plan.audio.normalize and has_sound:
        tail.append(f"loudnorm=I={plan.audio.target_lufs:.1f}:TP=-1.5:LRA=11")
    tail += [FMT_A, f"afade=t=out:st={max(0.0, total - 0.4):.3f}:d=0.4", f"atrim=duration={total:.3f}"]
    graph.append(f"[{final_a}]" + ",".join(tail) + "[aout]")

    if spec.quality == "export":
        # CRF 19 with a cap: YouTube recommends ~8-12 Mbps for 1080p30 uploads and re-encodes anyway
        venc = ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-maxrate", "12M", "-bufsize", "24M",
                "-profile:v", "high", "-g", str(fps * 2), "-bf", "2"]
        aenc = ["-c:a", "aac", "-b:a", "192k"]
    else:
        venc = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "27", "-g", str(fps)]
        aenc = ["-c:a", "aac", "-b:a", "128k"]
    if logo_input is not None:  # after the music input, matching the indexes used in the graph
        args += ["-loop", "1", "-i", str(spec.logo_path)]
    if badge_input is not None:
        args += ["-loop", "1", "-i", str(spec.badge_path)]
    args += ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]", *venc,
             "-pix_fmt", "yuv420p", "-r", str(fps), *aenc, "-ar", "48000", "-t", f"{total:.3f}",
             "-movflags", "+faststart", str(out_path)]
    return BuiltCommand(args=args, duration=total, width=W, height=H)


def segment_video_chain(plan: EditPlan, index: FootageIndex, seg: Segment, src: Source, spec: RenderSpec,
                        W: int, H: int, tag: str) -> list[str]:
    """One segment's source frames -> exactly WxH at the output frame rate (stabilised, sped up, reframed)."""
    fps, dur = spec.fps, seg.duration
    fx, fy = subject_center(index, seg)
    chain: list[str] = []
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
    # fps again after the timestamp reset: xfade needs a declared constant frame rate on every input
    chain += [f"fps={fps}", "setsar=1", "format=yuv420p", f"trim=duration={dur:.3f}", "setpts=PTS-STARTPTS",
              f"fps={fps}"]
    return chain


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
    achain += ["afade=t=in:d=0.015", f"afade=t=out:st={max(0.0, dur - 0.015):.3f}:d=0.015"]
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
