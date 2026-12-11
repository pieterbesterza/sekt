"""The instant preview's recipe: everything the browser needs to draw a plan from the clips' proxies without a
render (Player's live mode). Captions and texts come from the same layout code the renderer uses, so they land
where the export puts them. What the browser can't draw is listed in `skipped`, and the viewer says so."""
from __future__ import annotations

import re

from ..plan.footage import FootageIndex
from ..plan.schema import CARD, EditPlan
from . import builder, captions
from .motion import FULL_FRAME, element_box

SHORT = 1080  # the layout is worked out at 1080 on the short side; the browser scales it to the panel
TAG = re.compile(r"\{[^}]*\}")


def frame_size(plan: EditPlan, index: FootageIndex) -> tuple[int, int]:
    first = next((index.assets.get(s.asset_id) for s in plan.segments if s.asset_id != CARD), None)
    src_ar = (first.width / first.height) if first and first.width and first.height else 16 / 9
    ar = plan.output_aspect(src_ar)
    if ar >= 1:
        return int(round(SHORT * ar / 2) * 2), SHORT
    return SHORT, int(round(SHORT / ar / 2) * 2)


def _caption_lines(plan: EditPlan, index: FootageIndex, W: int, H: int) -> list[dict]:
    c = plan.captions
    if not c.enabled:
        return []
    words = captions.output_words(plan, index)
    if not words:
        return []
    vertical = H > W
    events = captions._caption_events(c, words, vertical, W)
    lines: dict[int, dict] = {}
    for start, end, _style, text, line in events:
        clean = TAG.sub("", text).replace("\\N", " ").strip()
        cur = lines.setdefault(line, {"start": start, "end": end, "text": clean})
        cur["start"], cur["end"] = min(cur["start"], start), max(cur["end"], end)
        if len(clean) > len(cur["text"]):
            cur["text"] = clean
    short = min(W, H)
    size = short * (0.075 if vertical else 0.062) * captions.SIZE_SCALE[c.size] * captions.CAP_SIZE.get(c.style, 1.0)
    if c.y is not None:
        y = c.y * H
    else:
        mv = {"bottom": H * (0.24 if vertical else 0.08), "middle": H * 0.34, "top": H * 0.12}[c.position]
        y = mv + size / 2 if c.position == "top" else H - mv - size / 2
    return [{**ln, "y": round(y, 1), "size": round(size, 1)} for ln in sorted(lines.values(), key=lambda x: x["start"])]


def live_layout(plan: EditPlan, index: FootageIndex) -> dict:
    W, H = frame_size(plan, index)
    zooms = builder.punch_zooms(plan, index)
    segs = []
    for i, (seg, t0) in enumerate(plan.timeline()):
        kind, overlap = plan.cut_into(i)
        a = index.assets.get(seg.asset_id)
        fx, fy = builder.crop_center(plan, index, seg)
        segs.append({"id": seg.id, "asset_id": seg.asset_id, "card": seg.asset_id == CARD, "bg": seg.bg,
                     "start": seg.start, "end": seg.end, "speed": seg.speed, "hold": seg.hold,
                     "volume": 0.0 if seg.muted else seg.volume, "out_start": round(t0, 3),
                     "duration": round(seg.duration, 3), "play": round(seg.play_duration, 3),
                     "in": {"type": kind, "overlap": overlap}, "fx": fx, "fy": fy, "zoom": zooms.get(seg.id, 1.0),
                     "src_w": a.width if a else 0, "src_h": a.height if a else 0})
    texts = []
    for t, start, end, band, L in captions.place_texts(plan, W, H):
        texts.append({"id": t.id, "kind": t.kind, "start": start, "end": end, "top": band[0], "bottom": band[1],
                      "lines": [" ".join(w[0] for w in ln) for ln in L["lines"]], "fs": L["fs"],
                      "sub": [" ".join(w[0] for w in ln) for ln in L["sub_lines"]], "sub_fs": L["sub_fs"],
                      "shaped": L["shaped"], "shape_w": L["shape_w"], "shape_h": L["shape_h"],
                      "style": t.style, "size": t.size, "color": t.color, "accent": t.accent,
                      "background": t.background, "uppercase": t.uppercase, "y": t.y})
    elements = []
    for e in plan.elements:
        b = element_box(e, W, H)
        elements.append({"id": e.id, "kind": e.kind, "start": e.start, "end": e.start + e.duration,
                         "x": e.x, "y": e.y, "scale": e.scale, "box": [b.x, b.y, b.w, b.h],
                         "movable": e.kind not in FULL_FRAME and not e.follow})
    skipped = []
    if plan.elements:
        skipped.append("motion graphics")
    if any(s.fx or s.motion != "none" or s.look for s in plan.segments) or plan.finish.grain or plan.finish.vignette:
        skipped.append("effects and camera moves")
    if any(seg["in"]["type"] not in ("cut", "crossfade") for seg in segs):
        skipped.append("styled transitions (shown as crossfades)")
    if plan.overlays:
        skipped.append("B-roll and picture-in-picture")
    if plan.voiceover or plan.sfx:
        skipped.append("narration and sound effects")
    if plan.reframe.mode == "subject" and W / H < 1:
        skipped.append("the crop following the subject (held at their average spot)")
    if plan.stabilize:
        skipped.append("stabilisation")
    if plan.music.track and plan.music.track.startswith("asset:"):
        skipped.append("your own music track")
    if any(t.follow for t in plan.texts):
        skipped.append("name tags that follow a person")
    return {
        "width": W, "height": H, "total": plan.total_duration(), "segments": segs, "captions": _caption_lines(plan, index, W, H),
        "caption_style": {"style": plan.captions.style, "color": plan.captions.color,
                          "highlight": plan.captions.highlight, "uppercase": plan.captions.uppercase},
        "texts": texts, "elements": elements,
        "music": ({"track": plan.music.track, "volume": plan.music.volume, "fade_out": plan.music.fade_out}
                  if plan.music.track and not plan.music.track.startswith("asset:") else None),
        "color": {"brightness": plan.color.brightness, "contrast": plan.color.contrast,
                  "saturation": plan.color.saturation, "warmth": plan.color.warmth, "preset": plan.color.preset},
        "letterbox": plan.finish.letterbox,
        "reframe": {"aspect": plan.reframe.aspect, "mode": plan.reframe.mode, "x": plan.reframe.x, "y": plan.reframe.y},
        "safe": list(captions.SAFE_V if H > W else captions.SAFE_H),
        "skipped": skipped,
    }
