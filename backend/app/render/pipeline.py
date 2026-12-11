"""One render, minus the job system: everything between a plan and the ffmpeg command. services.render adds progress,
storage and exports on top; scripts/verify_tools.py calls render_local so it tests exactly what production runs."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .. import sfx as sfx_lib
from ..media import ffmpeg as ff
from ..plan.footage import FootageIndex
from ..plan.schema import EditPlan
from . import builder, motion
from .captions import FONTS_DIR, build_ass


def prepare_layers(plan: EditPlan, spec: builder.RenderSpec, work: Path, W: int, H: int, index: FootageIndex,
                   follow: dict | None = None, voice_prefix: str | None = None,
                   window: tuple[float, float] | None = None) -> None:
    """Text script, graphics, picture-in-picture masks and sound cues, ready for builder.build. With a `window`
    (a chunk of a chunked export) only the graphics that show inside it are drawn, and no sound is prepared."""
    follow = follow or {}
    if plan.captions.enabled or plan.texts:
        ass = work / "overlay.ass"
        ass.write_text(build_ass(plan, index, W, H, follow), encoding="utf-8")
        spec.ass_path = ass
    for e in plan.elements:
        if window and not (e.start < window[1] and e.start + e.duration > window[0]):
            continue
        out = work / f"el-{e.id}.mov"
        box = motion.render_element(e, W, H, spec.fps, out, follow.get(e.id) if e.follow else None)
        spec.elements.append((e.start, int(box.x), int(box.y), out))
    for o in plan.overlays:
        if window and not (o.start < window[1] and o.start + o.duration > window[0]):
            continue
        if o.layout not in ("full", "top", "bottom", "left", "right"):
            _x, _y, w, h = builder.overlay_geometry(o, W, H)
            mask = work / f"mask-{o.id}.png"
            motion.rounded_mask(w, h, min(W, H) * .03, mask)
            spec.overlay_masks[o.id] = mask
    if not window:
        prepare_sound(plan, spec, voice_prefix)


def prepare_sound(plan: EditPlan, spec: builder.RenderSpec, voice_prefix: str | None = None) -> None:
    """Sound effects and voiceover lines for the mix (the whole video's; a chunked export mixes once at the end)."""
    spec.sfx = [(c.start, p, c.volume) for c in plan.sfx if (p := sfx_lib.path_for(c.sound))]
    spec.sfx += [(e.start, p, .7) for e in plan.elements if e.sound and (p := sfx_lib.path_for(e.sound))]
    if voice_prefix:  # spoken lines only from this project's own folder
        from ..storage import storage  # noqa: PLC0415
        spec.voice = [(v.start, storage.local_path(v.audio), v.volume, v.duck) for v in plan.voiceover
                      if v.audio.startswith(voice_prefix + "/voice/") and ".." not in v.audio and storage.exists(v.audio)]


def stabilize(plan: EditPlan, sources: dict, spec: builder.RenderSpec, work: Path,
              on_step: Callable[[int, int], None] | None = None, cancel: Callable[[], bool] | None = None,
              only: set[str] | None = None) -> None:
    vids = [seg for seg in plan.segments if seg.asset_id in sources and sources[seg.asset_id].kind == "video"
            and (only is None or seg.id in only)]
    for k, seg in enumerate(vids):
        if on_step:
            on_step(k, len(vids))
        trf = work / f"{seg.id}.trf"
        ff.ffmpeg(builder.stab_detect_args(sources[seg.asset_id], seg, trf), should_cancel=cancel)
        spec.stab_paths[seg.id] = trf


def prerender(plan: EditPlan, index: FootageIndex, sources: dict, spec: builder.RenderSpec, work: Path, W: int, H: int,
              on_step: Callable[[int, int], None] | None = None, cancel: Callable[[], bool] | None = None,
              only: set[str] | None = None) -> None:
    """Exports: one clip at a time at the output size, so the final pass only decodes small intermediates."""
    vids = [seg for seg in plan.segments if seg.asset_id in sources and sources[seg.asset_id].kind == "video"
            and (only is None or seg.id in only)]
    for k, seg in enumerate(vids):
        if on_step:
            on_step(k, len(vids))
        pre_path = work / f"seg-{k}.mkv"
        pre_args, pre_audio = builder.prerender_args(plan, index, seg, sources[seg.asset_id], spec, pre_path)
        ff.ffmpeg(pre_args, should_cancel=cancel)
        spec.prerendered[seg.id] = builder.Source(path=pre_path, kind="video", width=W, height=H, has_audio=pre_audio)


def render_local(plan: EditPlan, index: FootageIndex, sources: dict[str, builder.Source], out: Path, *,
                 short_side: int = 540, music_path: Path | None = None, fps: int = 30,
                 quality: str = "preview") -> builder.BuiltCommand:
    from .. import services  # noqa: PLC0415 - services imports this module

    work = out.parent / f"{out.stem}-work"
    work.mkdir(parents=True, exist_ok=True)
    spec = builder.RenderSpec(short_side=short_side, fps=fps, quality=quality, music_path=music_path)
    if FONTS_DIR.is_dir():
        spec.fonts_dir = FONTS_DIR
    W, H = builder.output_dims(plan, index, short_side)
    spec.tracks = services.subject_tracks(plan, index, sources, W / H, _NoJob())
    prepare_layers(plan, spec, work, W, H, index, services.follow_paths(plan, index, sources, spec, W, H))
    if plan.stabilize:
        stabilize(plan, sources, spec, work)
    if quality == "export":
        prerender(plan, index, sources, spec, work, W, H)
    cmd = builder.build(plan, index, sources, spec, out)
    ff.ffmpeg(cmd.args, duration=cmd.duration)
    return cmd


class _NoJob:
    def canceled(self) -> bool:
        return False
