"""The editor's checklist: things a good human editor would never let through, found without looking at a frame. The
agent reads this after every edit and fixes what it can, so quality doesn't depend on the model noticing."""
from __future__ import annotations

from pathlib import Path

from .footage import FootageIndex
from .schema import CARD, EditPlan

FACE_SHARE = .35  # a face is on screen if it's seen in at least this share of a clip
SAFE_BOTTOM, SAFE_TOP = .80, .05  # vertical video: the platforms' buttons and captions live outside this
READ_WPS = 3.5  # words a viewer reads per second


def face_at(plan: EditPlan, index: FootageIndex, t: float, W: int, H: int) -> tuple[float, float, float] | None:
    """Where the main face sits in the output at time t: (x, y, radius in px), or None when no one's on screen."""
    from ..render import builder

    seg = next((s for s, t0 in reversed(plan.timeline()) if t0 <= t + 1e-6), None)
    a = index.assets.get(seg.asset_id) if seg else None
    if not seg or not a or a.kind != "video" or not a.width or not a.height:
        return None
    shots = a.shots_in(seg.start, seg.end)
    seen = any(p.screen_time > 1 for p in a.people or []) or any(sh.faces >= FACE_SHARE for sh in shots)
    if not seen:
        return None
    fx, fy = builder.crop_center(plan, index, seg)
    src = builder.Source(path=Path("x"), kind="video", width=a.width, height=a.height, has_audio=False)
    zoom = builder.punch_zooms(plan, index).get(seg.id, 1.0)
    x, y, k = builder.frame_point(src, W, H, plan.reframe.mode, fx, fy, fx, fy, 0.0, None, zoom)
    return x, y, a.height * .16 * k  # a head is roughly a third of a close shot's height


def _covers_face(plan: EditPlan, index: FootageIndex, start: float, seconds: float, box: tuple[float, float, float, float],
                 W: int, H: int) -> float | None:
    """The first moment a rectangle (x, y, w, h) sits over the main face, sampled through its time on screen."""
    x, y, w, h = box
    for k in range(4):
        t = start + seconds * (k + .5) / 4
        f = face_at(plan, index, t, W, H)
        if f and x < f[0] + f[2] * .6 and f[0] - f[2] * .6 < x + w and y < f[1] + f[2] * .6 and f[1] - f[2] * .6 < y + h:
            return t
    return None


def _story_checks(plan: EditPlan, index: FootageIndex, timeline: list, total: float) -> list[str]:
    """What the cut does to the story: thoughts cut off, the same shot twice, speech nobody can read, dead stretches,
    a length that was asked for and missed."""
    out: list[str] = []
    spoken = 0.0
    for i, (s, t0) in enumerate(timeline):
        a = index.assets.get(s.asset_id)
        if not a:
            continue
        if a.words and not s.muted:
            spoken += sum(min(w.e, s.end) - max(w.s, s.start) for w in a.words_in(s.start, s.end)) / s.speed
            sent = next((x for x in a.sentences if x.s + .25 < s.end < x.e - .25), None)
            nxt = timeline[i + 1][0] if i + 1 < len(timeline) else None
            carries_on = nxt is not None and nxt.asset_id == s.asset_id and 0 <= nxt.start - s.end < 1.5
            if sent and not carries_on and len(sent.text.split()) >= 4:
                left = [w.w.strip() for w in a.words_in(s.end, sent.e) if w.s >= s.end - .05][:5]
                if left:
                    out.append(f"clip {s.id} stops mid-sentence at source {s.end:.1f}s (the thought ends at {sent.e:.1f}s, "
                               f"{len(left)}+ words later): end on the full stop or cut the whole sentence")
        if i and a.kind == "video":
            prev = timeline[i - 1][0]
            if prev.asset_id == s.asset_id and prev.start < s.end and s.start < prev.end \
                    and min(prev.end, s.end) - max(prev.start, s.start) > .5 * min(prev.end - prev.start, s.end - s.start):
                out.append(f"clips {prev.id} and {s.id} show the same footage back to back at {t0:.1f}s: drop one or put "
                           "another shot between them")
    if spoken > 3 and spoken > total * .3 and not plan.captions.enabled and len(plan.segments) > 1:
        out.append("people talk in this edit and captions are off: most viewers watch muted, turn captions on unless "
                   "the brief said not to")
    want = plan.target_duration
    if want and abs(total - want) > max(1.5, want * .12):
        out.append(f"the edit is {total:.1f}s but {want:.0f}s was asked for")
    events = sorted({0.0, total, *(t0 for _s, t0 in timeline), *(t.start for t in plan.texts if t.anchor != "whole"),
                     *(e.start for e in plan.elements), *(o.start for o in plan.overlays)})
    moving = [(t0, t0 + s.duration) for s, t0 in timeline if s.motion != "none" or s.fx]
    for a_t, b_t in zip(events, events[1:]):
        if b_t - a_t > 12 and not plan.captions.enabled and not any(m0 < b_t and m1 > a_t for m0, m1 in moving):
            out.append(f"nothing changes on screen from {a_t:.1f}s to {b_t:.1f}s: add a cut, a zoom, b-roll or a graphic "
                       "to hold attention")
            break
    return out


def lint(plan: EditPlan, index: FootageIndex, vertical: bool = True) -> list[str]:
    out: list[str] = []
    if not plan.segments:
        return ["the edit is empty"]
    total = plan.total_duration()
    timeline = plan.timeline()
    has_speech = any(index.assets[s.asset_id].words for s in plan.segments if s.asset_id in index.assets)
    first = plan.segments[0]
    opening = [t for t in plan.texts if t.start < 2] + [e for e in plan.elements if e.start < 2]
    if total > 15 and first.duration > 4 and not opening and not plan.captions.enabled:
        out.append("hook: nothing changes in the first 4 s; cut sooner or put a hook on screen in the first 2 s")
    if first.asset_id == CARD and total > 10:
        out.append("hook: the video opens on a blank card; open on footage")
    a0 = index.assets.get(first.asset_id)
    if a0:
        sh = a0.shot_at(first.start)
        if sh and sh.hook is not None and sh.hook < .3 and total > 10:
            out.append(f"hook: the opening shot scores low as a hook ({sh.hook:.1f}): {sh.desc[:60]}")
    for s, t0 in timeline:
        if s.duration < .4 and s.asset_id != CARD and s.speed >= 1:
            out.append(f"clip {s.id} at {t0:.1f}s is only {s.duration:.2f}s long: it will read as a glitch")
        a = index.assets.get(s.asset_id)
        if a and a.words:
            for edge, name in ((s.start, "in"), (s.end, "out")):
                if any(w.s + .06 < edge < w.e - .06 for w in a.words_in(edge - .3, edge + .3)):
                    out.append(f"clip {s.id}: the {name}-point cuts through a word at {edge:.2f}s")
    if has_speech and plan.music.track and plan.music.volume > .45 and not plan.music.duck:
        out.append("music is loud under speech with ducking off")
    out += _story_checks(plan, index, timeline, total)
    layers = [(t.start, t.start + t.duration, t.id, t.y if t.y is not None else None) for t in plan.texts if t.anchor != "whole"]
    for t in plan.texts:
        words = len(t.text.replace("|", " ").split()) + len(t.subtitle.split())
        if t.anchor != "whole" and t.duration < max(.8, words / READ_WPS):
            out.append(f"text {t.id} is on screen {t.duration:.1f}s: too short to read {words} words")
    from ..render.motion import FULL_FRAME, element_box

    from ..render.builder import output_dims, overlay_geometry

    W, H = output_dims(plan, index, 1080)
    vertical = H > W
    boxes = []
    for e in plan.elements:
        if e.kind in FULL_FRAME or e.kind in ("arrow", "circle", "censor", "callout", "hud_stat") or e.follow:
            continue
        b = element_box(e, W, H)
        boxes.append((e, b))
        hit = _covers_face(plan, index, e.start, e.duration, (b.x, b.y, b.w, b.h), W, H)
        if hit is not None:
            out.insert(0, f"graphic {e.id} ({e.kind}) covers the speaker's face at {hit:.1f}s: move it below the chin (y about .68) "
                          "or make it smaller, or put it on a scene card")
        if vertical and (b.y + b.h) / H > SAFE_BOTTOM + .06:
            out.append(f"graphic {e.id} ({e.kind}) reaches into the platform buttons at the bottom; move it up")
    for i, (e1, b1) in enumerate(boxes):
        for e2, b2 in boxes[i + 1:]:
            same_time = e1.start < e2.start + e2.duration and e2.start < e1.start + e1.duration
            if same_time and b1.x < b2.x + b2.w and b2.x < b1.x + b1.w and b1.y < b2.y + b2.h and b2.y < b1.y + b1.h:
                out.append(f"graphics {e1.id} and {e2.id} overlap at {max(e1.start, e2.start):.1f}s")
    from ..render.captions import layout_texts

    placed = layout_texts(plan, W, H)
    for x in placed:
        if x.end - x.start < total * .8:  # a pinned header is placed once, on purpose
            hit = _covers_face(plan, index, x.start, x.end - x.start, (W * .12, x.band[0], W * .76, x.band[1] - x.band[0]), W, H)
            if hit is not None:
                out.insert(0, f"on-screen text at {x.start:.1f}s sits over the speaker's face at {hit:.1f}s: move it "
                              "(position top or lower, or y) so the face stays clear")
    for x in placed:
        for e, b in boxes:
            if x.start < e.start + e.duration and e.start < x.end and x.band[0] < b.y + b.h and b.y < x.band[1]:
                out.append(f"on-screen text covers graphic {e.id} ({e.kind}) at {max(x.start, e.start):.1f}s; move one of them")
                break
    for o in plan.overlays:
        if o.layout != "full":
            ox, oy, ow, oh = overlay_geometry(o, W, H)
            hit = _covers_face(plan, index, o.start, o.duration, (ox, oy, ow, oh), W, H)
            if hit is not None:
                out.insert(0, f"b-roll {o.id} ({o.layout}) covers the speaker's face at {hit:.1f}s: use another corner or layout")
    pops = sorted([e.start for e in plan.elements if e.kind not in ("story_bar",)] + [x[0] for x in layers])
    crowded = sum(1 for a, b in zip(pops, pops[2:]) if b - a < 1.5)
    if crowded:
        out.append(f"{crowded} moment(s) with three popups inside 1.5 s: too busy to read")
    for o in plan.overlays:
        if o.layout == "full" and o.duration > 6:
            out.append(f"b-roll {o.id} covers the speaker for {o.duration:.1f}s: keep cutaways under 5 s")
    if len(plan.sfx) > max(8, total * .9):
        out.append(f"{len(plan.sfx)} sound effects in {total:.0f}s is noisy; keep the ones that land a moment")
    return out[:14]
