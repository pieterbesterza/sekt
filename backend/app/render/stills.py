"""A frame of the draft at any moment, fast, without rendering the video: what the agent looks at to check its work.
Same filters as the real render; the camera moves are left out because they don't change what's on screen."""
from __future__ import annotations

from pathlib import Path

from ..config import settings
from ..media import ffmpeg as ff
from ..plan.footage import FootageIndex
from ..plan.schema import CARD, EditPlan
from . import builder, motion
from .captions import FONTS_DIR, build_ass


def still_at(plan: EditPlan, index: FootageIndex, sources: dict[str, builder.Source], t: float, out: Path, work: Path,
             short_side: int = 360) -> bool:
    W, H = builder.output_dims(plan, index, short_side)
    timeline = plan.timeline()
    seg, t0 = next(((s, s0) for s, s0 in reversed(timeline) if s0 <= t + 1e-6), timeline[0])
    into = min(max(0.0, t - t0), seg.play_duration)
    inputs: list[str] = []
    if seg.asset_id == CARD:
        inputs += builder.card_input(seg, W, H, 30)
        chain = []
    else:
        src = sources.get(seg.asset_id)
        if src is None:
            return False
        if src.kind == "video":
            inputs += ["-ss", f"{seg.start + into * seg.speed:.3f}"]
        inputs += ["-i", str(src.path)]
        fx, fy = builder.crop_center(plan, index, seg)
        chain = [builder._frame(src, W, H, plan.reframe.mode, fx, fy, "s", None, builder.punch_zooms(plan, index).get(seg.id, 1.0))]
        if src.hdr:
            chain.append(ff.TONEMAP)
    still_seg = seg.model_copy(update={"motion": "none"})
    chain += builder.clip_filters(still_seg, W, H, 30, "preview")
    chain.append(f"setpts={t:.3f}/TB")
    graph = [f"[0:v]" + ",".join(chain) + "[b]"]
    cur, n = "b", 1
    for k, ov in enumerate(plan.overlays):
        src = sources.get(ov.asset_id)
        if src is None or not ov.start <= t < ov.start + ov.duration:
            continue
        x, y, w, h = builder.overlay_geometry(ov, W, H)
        if src.kind == "video":
            inputs += ["-ss", f"{ov.src_start + (t - ov.start) * ov.speed:.3f}"]
        inputs += ["-i", str(src.path)]
        graph.append(f"[{n}:v]" + builder._frame(src, w, h, "center", .5, .5, f"o{k}") + f",setpts={t:.3f}/TB[oo{k}]")
        graph.append(f"[{cur}][oo{k}]overlay={x}:{y}[ol{k}]")
        cur, n = f"ol{k}", n + 1
    post = [f for f in [builder.color_filter(plan), *builder.finish_filters(plan)] if f]
    if post:
        graph.append(f"[{cur}]" + ",".join(post) + "[g]")
        cur = "g"
    for k, e in enumerate(plan.elements):
        if not e.start <= t < e.start + e.duration or e.follow:
            continue
        arr, box = motion.frame_rgba(e, t - e.start, W, H)
        png = work / f"still-{e.id}.raw"
        png.write_bytes(arr.tobytes())
        inputs += ["-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{arr.shape[1]}x{arr.shape[0]}", "-i", str(png)]
        graph.append(f"[{n}:v]setpts={t:.3f}/TB[e{k}]")
        graph.append(f"[{cur}][e{k}]overlay={int(box.x)}:{int(box.y)}:alpha=premultiplied[el{k}]")
        cur, n = f"el{k}", n + 1
    if plan.captions.enabled or plan.texts:
        ass = work / "still.ass"
        ass.write_text(build_ass(plan, index, W, H), encoding="utf-8")
        graph.append(f"[{cur}]ass=filename='{ass}':fontsdir='{FONTS_DIR}'[t]")
        cur = "t"
    args = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-nostdin", *inputs, "-filter_complex", ";".join(graph),
            "-map", f"[{cur}]", "-frames:v", "1", "-q:v", "4", str(out)]
    r = ff.run(args, timeout=30)
    return r.returncode == 0 and out.exists() and out.stat().st_size > 0


def key_moments(plan: EditPlan, limit: int = 5) -> list[float]:
    """Where a reviewer should look: the opening, every graphic at its fullest, the end."""
    total = plan.total_duration()
    picks = [min(.6, total / 2)]
    for e in sorted(plan.elements, key=lambda x: x.start):
        picks.append(e.start + min(e.duration * .75, 3))
    for t in sorted(plan.texts, key=lambda x: x.start):
        if t.anchor != "whole":
            picks.append(t.start + min(t.duration * .6, 1.5))
    for o in plan.overlays:
        picks.append(o.start + o.duration / 2)
    picks.append(max(0.0, total - .8))
    out: list[float] = []
    for p in picks:
        if all(abs(p - q) > 1.0 for q in out):
            out.append(round(min(p, max(0.0, total - .05)), 2))
    if len(out) > limit:
        step = (len(out) - 1) / (limit - 1)
        out = [out[round(i * step)] for i in range(limit)]
    return out
