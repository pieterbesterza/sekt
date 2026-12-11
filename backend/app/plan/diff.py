"""Human-readable 'What I changed' notes, computed from the difference between two plans."""
from __future__ import annotations

import re

from .schema import EditPlan

ASPECT_NAMES = {"16:9": "landscape 16:9", "9:16": "vertical 9:16", "1:1": "square 1:1", "4:5": "portrait 4:5",
                "source": "original shape"}
TRANSITION_NAMES = {"cut": "straight cuts", "crossfade": "crossfades", "dip_black": "dips to black",
                    "dip_white": "dips to white", "slide": "slides", "wipe": "wipes", "zoom": "zoom transitions",
                    "whip": "whip pans", "flash": "flash cuts", "slide_up": "slides up", "blur": "blur transitions",
                    "pixelize": "pixel transitions", "circle": "circle reveals", "squeeze": "squeeze transitions"}


def fmt_t(sec: float) -> str:
    m, s = divmod(max(0.0, sec), 60)
    return f"{int(m)}:{s:04.1f}"


def summarize(old: EditPlan, new: EditPlan, track_title: dict[str, str] | None = None) -> list[str]:
    out: list[str] = []
    ot, nt = old.total_duration(), new.total_duration()
    if [s.model_dump() for s in old.segments] != [s.model_dump() for s in new.segments]:
        oid = {s.id for s in old.segments}
        nid = {s.id for s in new.segments}
        added, removed = len(nid - oid), len(oid - nid)
        if not old.segments:
            out.append(f"Built a {fmt_t(nt)} edit from {len(new.segments)} clip(s)")
        else:
            bits = []
            if added:
                bits.append(f"{added} new")
            if removed:
                bits.append(f"{removed} removed")
            if not added and not removed:
                order_changed = [s.id for s in old.segments] != [s.id for s in new.segments]
                bits.append("reordered" if order_changed else "trimmed")
            out.append(f"Clips: {', '.join(bits)} ({len(new.segments)} in total)")
        if abs(nt - ot) >= 0.1 and old.segments:
            out.append(f"Length {fmt_t(ot)} → {fmt_t(nt)}")
    if old.cleanup != new.cleanup:
        if new.cleanup.fillers and not old.cleanup.fillers:
            out.append("Removed filler words (um, uh…)")
        if new.cleanup.silences and not old.cleanup.silences:
            out.append(f"Removed pauses longer than {new.cleanup.min_pause:.1f}s")
        if old.cleanup.fillers and not new.cleanup.fillers:
            out.append("Put filler words back")
        if old.cleanup.silences and not new.cleanup.silences:
            out.append("Put pauses back")
    if old.reframe != new.reframe:
        out.append(f"Reframed to {ASPECT_NAMES[new.reframe.aspect]}"
                   + (" (following the subject)" if new.reframe.mode == "subject" else
                      " (blurred background fill)" if new.reframe.mode == "fit" else
                      " (framed by hand)" if new.reframe.mode == "manual" else " (centred)"))
    if old.captions != new.captions:
        c = new.captions
        if c.enabled and not old.captions.enabled:
            out.append(f"Captions on: {c.style} style, {c.size.upper()} size, {c.position}")
        elif not c.enabled and old.captions.enabled:
            out.append("Captions off")
        else:
            changed = [k for k in ("style", "color", "highlight", "size", "position", "uppercase")
                       if getattr(c, k) != getattr(old.captions, k)]
            out.append("Captions: changed " + ", ".join(changed))
    if old.texts != new.texts:
        out.extend(_text_changes(old, new))
    if old.transition != new.transition:
        out.append(f"Transitions: {TRANSITION_NAMES[new.transition.type]}"
                   + (f" ({new.transition.duration:.1f}s)" if new.transition.type != "cut" else ""))
    if old.music != new.music:
        m = new.music
        if m.track != old.music.track:
            if m.track:
                name = (track_title or {}).get(m.track, m.track)
                out.append(f"Music: {name}" + (", cut to the beat" if m.beat_sync else "")
                           + (", ducked under speech" if m.duck else ""))
            else:
                out.append("Music removed")
        else:
            if m.beat_sync != old.music.beat_sync:
                out.append("Cuts now land on the beat" if m.beat_sync else "Beat sync off")
            if m.volume != old.music.volume:
                out.append(f"Music volume {int(old.music.volume * 100)}% → {int(m.volume * 100)}%")
            if m.duck != old.music.duck:
                out.append("Music ducks under speech" if m.duck else "Music ducking off")
    if old.color != new.color:
        c = new.color
        bits = []
        if c.preset != old.color.preset:
            bits.append(f"{c.preset} look")
        for k, label in (("warmth", "warmth"), ("brightness", "brightness"), ("contrast", "contrast"),
                         ("saturation", "saturation")):
            if getattr(c, k) != getattr(old.color, k):
                bits.append(f"{label} {getattr(old.color, k):+.2f} → {getattr(c, k):+.2f}"
                            if k in ("warmth", "brightness") else f"{label} ×{getattr(c, k):.2f}")
        out.append("Colour: " + ", ".join(bits))
    if old.audio != new.audio:
        a = new.audio
        bits = []
        if a.normalize != old.audio.normalize:
            bits.append(f"loudness normalised to {a.target_lufs:.0f} LUFS" if a.normalize else "normalising off")
        if a.denoise != old.audio.denoise:
            bits.append("background noise reduced" if a.denoise else "noise reduction off")
        if a.voice_boost != old.audio.voice_boost:
            bits.append("voice boosted" if a.voice_boost else "voice boost off")
        out.append("Audio: " + ", ".join(bits))
    seg_audio = [(s.id, s.volume, s.muted) for s in new.segments]
    old_audio = {s.id: (s.volume, s.muted) for s in old.segments}
    muted = [i for i, v, m in seg_audio if m and old_audio.get(i, (1, False))[1] is False and i in old_audio]
    if muted:
        out.append(f"Muted {len(muted)} clip(s)")
    speeds = {s.speed for s in new.segments} - {1.0}
    if speeds and speeds != ({s.speed for s in old.segments} - {1.0}):
        out.append("Speed: " + ", ".join(f"{x:g}×" for x in sorted(speeds)))
    if old.stabilize != new.stabilize:
        out.append("Stabilised shaky footage" if new.stabilize else "Stabilisation off")
    if old.punch_in != new.punch_in:
        pi = new.punch_in
        out.append(f"Punch-in zoom on jump cuts ({pi.amount:g}×)" if pi.enabled else "Punch-in zoom off")
    out.extend(_layer_changes(old, new))
    return out or ["No visible change"]


def _layer_changes(old: EditPlan, new: EditPlan) -> list[str]:
    out: list[str] = []
    before = {e.id: e for e in old.elements}
    for e in new.elements:
        name = e.kind.replace("_", " ")
        if e.id not in before:
            out.append(f"Added {name} graphic")
        elif before[e.id] != e:
            out.append(f"Updated {name} graphic")
    gone = [e.kind.replace("_", " ") for i, e in before.items() if i not in {x.id for x in new.elements}]
    if gone:
        out.append("Removed graphic: " + ", ".join(gone))
    if len(new.overlays) != len(old.overlays):
        out.append(f"B-roll layers: {len(old.overlays)} → {len(new.overlays)}")
    if len(new.sfx) != len(old.sfx):
        out.append(f"Sound effects: {len(old.sfx)} → {len(new.sfx)}")
    if new.finish != old.finish:
        out.append("Finishing look changed")
    moved = sum(1 for s in new.segments if s.motion != "none")
    if moved != sum(1 for s in old.segments if s.motion != "none"):
        out.append(f"Camera moves on {moved} clip(s)")
    fx = sum(1 for s in new.segments if s.fx or s.look)
    if fx != sum(1 for s in old.segments if s.fx or s.look):
        out.append(f"Effects on {fx} clip(s)")
    if [s.transition_in for s in old.segments] != [s.transition_in for s in new.segments] and any(
            s.transition_in for s in new.segments):
        out.append("Custom transitions on some cuts")
    return out


LOOK_NAMES = {"position": "position", "style": "style", "color": "colour", "accent": "accent colour",
              "background": "box colour", "size": "size", "animation": "animation", "uppercase": "capitals",
              "icon": "icon", "font": "font"}


def _plain(text: str) -> str:
    return " ".join(re.sub(r":[a-z0-9_]+:|\*", " ", text).split())


def _text_changes(old: EditPlan, new: EditPlan) -> list[str]:
    """Added / removed / reworded texts one by one; look and timing changes grouped ("Text: position bottom (6)")."""
    out: list[str] = []
    before = {t.id: t for t in old.texts}
    looks: dict[str, int] = {}
    retimed = 0
    for t in new.texts:
        o = before.get(t.id)
        name = t.kind.replace("_", " ")
        if o is None:
            out.append(f'Added {name} "{_plain(t.text)}"')
            continue
        if o.text != t.text or o.subtitle != t.subtitle:
            out.append(f'Updated {name} "{_plain(t.text)}"')
        for k, label in LOOK_NAMES.items():
            if getattr(o, k) != getattr(t, k):
                v = getattr(t, k)
                key = f"{label} {v}" if k in ("position", "style", "size", "animation") else label
                looks[key] = looks.get(key, 0) + 1
        if (o.start, o.duration, o.segment) != (t.start, t.duration, t.segment):
            retimed += 1
    for tid, t in before.items():
        if tid not in {x.id for x in new.texts}:
            out.append(f'Removed {t.kind.replace("_", " ")} "{_plain(t.text)}"')
    if looks:
        out.append("Text: " + ", ".join(f"{k}" + (f" ({n})" if n > 1 else "") for k, n in looks.items()))
    if retimed:
        out.append(f"Text timing changed ({retimed})" if retimed > 1 else "Text timing changed")
    return out
