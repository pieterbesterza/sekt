"""Editor handoff (prompt 03.5): the edit as a timeline other editors open, pointing at the user's original files.

  fcpxml  Final Cut Pro / DaVinci Resolve, FCPXML 1.10
  xml     Premiere Pro (and Resolve), Final Cut 7 XML (xmeml v4)
  edl     CMX3600 EDL, any editor (one video track; no titles)
  srt     the captions (free on every plan)

What carries over: each clip's source range, its speed, mute, dissolves between clips, b-roll on a second video
track, and on-screen texts as titles (their words, timing and rough position; not SEKT's own styling). What doesn't:
SEKT's grades, animated graphics, captions burned in (use the SRT), music and voiceover (they're SEKT-made files),
freeze-frame holds (left as gaps with a marker) and colour cards (left as gaps). Pure: the API passes in what it knows
about the footage.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

from .plan.schema import CARD, EditPlan

FORMATS = {"fcpxml": ("fcpxml", "application/xml"), "xml": ("xml", "application/xml"),
           "edl": ("edl", "text/plain"), "srt": ("srt", "application/x-subrip")}


@dataclass
class Media:
    name: str  # the original file name the user uploaded
    duration: float
    has_audio: bool = True
    still: bool = False


@dataclass
class Clip:
    """One piece of the main track, already on the output frame grid. rec_* are output frames, src_* source frames
    (at the output rate), half_in/half_out the frames given to the dissolve on each side."""
    seg_id: str
    asset_id: str
    rec_in: int
    rec_out: int
    src_in: int
    src_out: int
    speed: float
    muted: bool
    dissolve_in: int = 0  # length of the dissolve into this clip (frames), 0: a cut
    hold: int = 0  # freeze-frame frames after the clip (a gap in the handoff)


def _f(t: float, fps: int) -> int:
    return int(round(t * fps))


def main_track(plan: EditPlan, fps: int) -> list[Clip]:
    out = []
    for i, (s, t0) in enumerate(plan.timeline()):
        kind, overlap = plan.cut_into(i)
        rec_in = _f(t0, fps)
        play = _f(s.play_duration, fps)
        src_in = _f(s.start, fps)
        out.append(Clip(s.id, s.asset_id, rec_in, rec_in + play, src_in, src_in + max(1, _f(s.src_duration, fps)),
                        s.speed, s.muted or s.volume == 0, _f(overlap, fps) if kind != "cut" else 0, _f(s.hold, fps)))
    return out


def _clean(name: str) -> str:
    return re.sub(r"[^\w.\- ]", "_", name).strip() or "SEKT edit"


# ------------------------------------------------------------------ SRT

def srt(words: list[tuple[str, float, float]]) -> str:
    """Caption lines from the edit's spoken words (output times), broken like the burned-in captions."""
    from .render.captions import chunk_words

    def ts(t: float) -> str:
        ms = int(round(max(0.0, t) * 1000))
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    lines = []
    for n, group in enumerate(chunk_words(words, 7, 42), 1):
        lines.append(f"{n}\n{ts(group[0][1])} --> {ts(group[-1][2])}\n{' '.join(w[0] for w in group)}\n")
    return "\n".join(lines)


# ------------------------------------------------------------------ CMX3600 EDL

def _tc(frames: int, fps: int, hour: int = 0) -> str:
    frames += hour * 3600 * fps
    return f"{frames // (3600 * fps):02}:{frames // (60 * fps) % 60:02}:{frames // fps % 60:02}:{frames % fps:02}"


def edl(plan: EditPlan, media: dict[str, Media], fps: int, title: str) -> str:
    """One event per clip on V + A1/A2 (B for muted clips), dissolves as CMX D events, speed changes as M2 lines.
    Record timecode starts at 01:00:00:00; source timecode counts from the start of each file."""
    out = [f"TITLE: {_clean(title)[:60]}", "FCM: NON-DROP FRAME", ""]
    n = 0
    prev: Clip | None = None
    for c in main_track(plan, fps):
        m = media.get(c.asset_id)
        if not m or c.asset_id == CARD:
            prev = None
            continue
        n += 1
        reel = f"AX{n:03}"[:8]
        chan = "V" if c.muted or not m.has_audio else "AA/V"
        src_len = round((c.rec_out - c.rec_in) * c.speed)
        src_out = c.src_in + max(1, src_len)
        if c.dissolve_in and prev is not None:
            # the outgoing clip held at its last frame for zero length, then the dissolve into this one
            p_end = prev.src_in + round((prev.rec_out - prev.rec_in) * prev.speed)
            out.append(f"{n:03}  {prev_reel:<8} {chan:<5} C        {_tc(p_end, fps)} {_tc(p_end, fps)} "
                       f"{_tc(c.rec_in, fps, 1)} {_tc(c.rec_in, fps, 1)}")
            out.append(f"{n:03}  {reel:<8} {chan:<5} D    {c.dissolve_in:03} {_tc(c.src_in, fps)} "
                       f"{_tc(src_out, fps)} {_tc(c.rec_in, fps, 1)} {_tc(c.rec_out, fps, 1)}")
            out.append(f"* FROM CLIP NAME: {media[prev.asset_id].name}")
            out.append(f"* TO CLIP NAME: {m.name}")
        else:
            out.append(f"{n:03}  {reel:<8} {chan:<5} C        {_tc(c.src_in, fps)} {_tc(src_out, fps)} "
                       f"{_tc(c.rec_in, fps, 1)} {_tc(c.rec_out, fps, 1)}")
            out.append(f"* FROM CLIP NAME: {m.name}")
        if abs(c.speed - 1) > 1e-3:
            out.append(f"M2   {reel:<8} {fps * c.speed:05.1f}    {_tc(c.src_in, fps)}")
        if c.hold:
            out.append(f"* FREEZE FRAME {c.hold / fps:.2f}s AFTER THIS CLIP (LEFT AS A GAP)")
        out.append("")
        prev, prev_reel = c, reel
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ shared by the XML formats

def _spine(plan: EditPlan, fps: int) -> list[dict]:
    """The main track for formats where clips sit end to end: a dissolve of d frames takes d/2 from the end of the
    clip before and d/2 from the start of the clip after (the editor uses those frames as handles), so the total
    length and every cut point match SEKT's render."""
    clips = main_track(plan, fps)
    items = []
    for i, c in enumerate(clips):
        head = c.dissolve_in - c.dissolve_in // 2  # trimmed off this clip's start
        tail = clips[i + 1].dissolve_in // 2 if i + 1 < len(clips) else 0  # off its end
        # a dissolving clip starts where the overlap starts; its cut sits in the middle of the overlap
        rec_in, rec_out = c.rec_in + head, c.rec_out - tail
        items.append({"clip": c, "rec_in": rec_in, "rec_out": max(rec_in + 1, rec_out),
                      "src_in": c.src_in + round(head * c.speed),
                      "src_out": c.src_in + round((max(rec_in + 1, rec_out) - c.rec_in) * c.speed),
                      "dissolve": c.dissolve_in})
        if c.hold:
            items.append({"gap": True, "rec_in": c.rec_out, "rec_out": c.rec_out + c.hold,
                          "note": f"Freeze frame {c.hold / fps:.2f}s"})
    return items


def _b_roll(plan: EditPlan, fps: int) -> list[dict]:
    return [{"asset_id": o.asset_id, "rec_in": _f(o.start, fps), "rec_out": _f(o.start, fps) + _f(o.duration, fps),
             "src_in": _f(o.src_start, fps), "src_out": _f(o.src_end, fps), "speed": o.speed,
             "muted": o.volume == 0} for o in plan.overlays]


def _titles(plan: EditPlan, fps: int) -> list[dict]:
    total = plan.total_duration()
    out = []
    for t in plan.texts:
        start, dur = (0.0, total) if t.anchor == "whole" else (t.start, min(t.duration, max(0.1, total - t.start)))
        text = re.sub(r"\*([^*]+)\*", r"\1", t.text)
        text = re.sub(r":[a-z_]+:", "", text).replace("|", "\n").strip()
        if t.subtitle:
            text += "\n" + t.subtitle
        if t.uppercase:
            text = text.upper()
        pos = t.y if t.y is not None else {"top": .1, "upper": .28, "center": .5, "lower": .75, "bottom": .88}.get(
            t.position or ("lower" if t.kind == "lower_third" else "center"), .5)
        out.append({"id": t.id, "text": text, "rec_in": _f(start, fps), "rec_out": _f(start + dur, fps),
                    "y": pos, "color": t.color})
    return out


def _rgba(hex_rgb: str) -> str:
    h = (hex_rgb or "#FFFFFF").lstrip("#")[:6].ljust(6, "F")
    return " ".join(f"{int(h[i:i + 2], 16) / 255:.3g}" for i in (0, 2, 4)) + " 1"


def _url(name: str) -> str:
    return "file:///" + quote(name)


# ------------------------------------------------------------------ FCPXML 1.10

def fcpxml(plan: EditPlan, media: dict[str, Media], fps: int, W: int, H: int, title: str) -> str:
    def r(frames: int) -> str:
        return f"{frames}/{fps}s" if frames % fps else f"{frames // fps}s"

    used = sorted({c.asset_id for c in main_track(plan, fps)} | {o.asset_id for o in plan.overlays})
    used = [a for a in used if a in media and a != CARD]
    ids = {a: f"r{i + 3}" for i, a in enumerate(used)}
    res = [f'<format id="r1" name="FFVideoFormatRateUndefined" frameDuration="{r(1)}" width="{W}" height="{H}"/>',
           '<effect id="r2" name="Basic Title" '
           'uid=".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti"/>']
    for a in used:
        m = media[a]
        audio = ' hasAudio="1" audioSources="1" audioChannels="2" audioRate="48000"' if m.has_audio else ""
        res.append(f'<asset id="{ids[a]}" name={quoteattr(m.name)} start="0s" duration="{r(max(1, _f(m.duration, fps)))}" '
                   f'hasVideo="1" format="r1"{audio}>'
                   f'<media-rep kind="original-media" src={quoteattr(_url(m.name))}/></asset>')

    titles = _titles(plan, fps)
    b_roll = [b for b in _b_roll(plan, fps) if b["asset_id"] in ids]
    spine: list[str] = []
    text_n = 0
    items = _spine(plan, fps)
    for k, it in enumerate(items):
        dur = it["rec_out"] - it["rec_in"]
        if it.get("gap") or it["clip"].asset_id not in ids:
            note = it.get("note", "Colour card")
            spine.append(f'<gap name={quoteattr(note)} offset="{r(it["rec_in"])}" duration="{r(dur)}" start="0s">'
                         f'<marker start="0s" duration="{r(1)}" value={quoteattr(note)}/></gap>')
            continue
        c: Clip = it["clip"]
        if it["dissolve"] and k > 0 and not items[k - 1].get("gap"):
            d = it["dissolve"]
            spine.append(f'<transition name="Cross Dissolve" offset="{r(it["rec_in"] - d // 2)}" duration="{r(d)}"/>')
        retimed = abs(c.speed - 1) > 1e-3
        start = 0 if retimed else it["src_in"]
        children = []
        if retimed:
            children.append(f'<timeMap><timept time="0s" value="{r(it["src_in"])}" interp="linear"/>'
                            f'<timept time="{r(dur)}" value="{r(it["src_out"])}" interp="linear"/></timeMap>')
        if c.muted:
            children.append('<adjust-volume amount="-96dB"/>')
        # connected b-roll and titles that start inside this clip ride on it (offsets in the clip's own time)
        for b in b_roll:
            if it["rec_in"] <= b["rec_in"] < it["rec_out"] or (k == 0 and b["rec_in"] < it["rec_in"]):
                off = start + max(0, b["rec_in"] - it["rec_in"])
                vol = '<adjust-volume amount="-96dB"/>' if b["muted"] else ""
                children.append(f'<asset-clip ref="{ids[b["asset_id"]]}" lane="1" offset="{r(off)}" '
                                f'start="{r(b["src_in"])}" duration="{r(b["rec_out"] - b["rec_in"])}" '
                                f'name={quoteattr(media[b["asset_id"]].name)}>{vol}</asset-clip>')
        for t in titles:
            if it["rec_in"] <= t["rec_in"] < it["rec_out"] or (k == 0 and t["rec_in"] < it["rec_in"]):
                text_n += 1
                off = start + max(0, t["rec_in"] - it["rec_in"])
                y = round((0.5 - t["y"]) * H)
                children.append(
                    f'<title ref="r2" lane="2" offset="{r(off)}" duration="{r(max(1, t["rec_out"] - t["rec_in"]))}" '
                    f'name={quoteattr(t["text"].splitlines()[0][:40])}>'
                    f'<param name="Position" key="9999/999166631/999166633/1/100/101" value="0 {y}"/>'
                    f'<text><text-style ref="ts{text_n}">{escape(t["text"])}</text-style></text>'
                    f'<text-style-def id="ts{text_n}"><text-style font="Helvetica" fontSize="{round(H / 17)}" '
                    f'fontFace="Bold" fontColor="{_rgba(t["color"])}" alignment="center"/></text-style-def></title>')
        spine.append(f'<asset-clip ref="{ids[c.asset_id]}" offset="{r(it["rec_in"])}" start="{r(start)}" '
                     f'duration="{r(dur)}" name={quoteattr(media[c.asset_id].name)}>{"".join(children)}</asset-clip>')
    total = max((it["rec_out"] for it in items), default=0)
    name = quoteattr(_clean(title))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.10">\n'
            f'<resources>\n{chr(10).join(res)}\n</resources>\n'
            f'<library><event name="SEKT"><project name={name}>'
            f'<sequence format="r1" duration="{r(total)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" '
            f'audioRate="48k"><spine>\n{chr(10).join(spine)}\n</spine></sequence></project></event></library>\n'
            '</fcpxml>\n')


# ------------------------------------------------------------------ Premiere / Final Cut 7 XML (xmeml v4)

def xmeml(plan: EditPlan, media: dict[str, Media], fps: int, W: int, H: int, title: str) -> str:
    rate = f"<rate><timebase>{fps}</timebase><ntsc>FALSE</ntsc></rate>"
    files_done: set[str] = set()
    n = 0

    def file_ref(a: str) -> str:
        m = media[a]
        if a in files_done:
            return f'<file id="file-{a}"/>'
        files_done.add(a)
        audio = "<audio><channelcount>2</channelcount></audio>" if m.has_audio else ""
        return (f'<file id="file-{a}"><name>{escape(m.name)}</name><pathurl>{escape(_url(m.name))}</pathurl>{rate}'
                f'<duration>{max(1, _f(m.duration, fps))}</duration><media><video><samplecharacteristics>'
                f'<width>{W}</width><height>{H}</height></samplecharacteristics></video>{audio}</media></file>')

    def speed_fx(speed: float) -> str:
        if abs(speed - 1) <= 1e-3:
            return ""
        return ('<filter><effect><name>Time Remap</name><effectid>timeremap</effectid><effectcategory>motion'
                '</effectcategory><effecttype>motion</effecttype><mediatype>video</mediatype>'
                '<parameter authoringApp="PremierePro"><parameterid>variablespeed</parameterid><name>variablespeed'
                '</name><valuemin>0</valuemin><valuemax>1</valuemax><value>0</value></parameter>'
                '<parameter authoringApp="PremierePro"><parameterid>speed</parameterid><name>speed</name>'
                f'<valuemin>-100000</valuemin><valuemax>100000</valuemax><value>{speed * 100:g}</value></parameter>'
                '<parameter authoringApp="PremierePro"><parameterid>reverse</parameterid><name>reverse</name>'
                '<value>FALSE</value></parameter><parameter authoringApp="PremierePro"><parameterid>frameblending'
                '</parameterid><name>frameblending</name><value>FALSE</value></parameter></effect></filter>')

    def clipitem(a: str, rec_in: int, rec_out: int, src_in: int, src_out: int, speed: float, kind: str,
                 enabled: bool = True) -> str:
        nonlocal n
        n += 1
        track = f"<sourcetrack><mediatype>audio</mediatype><trackindex>1</trackindex></sourcetrack>" \
            if kind == "audio" else ""
        return (f'<clipitem id="clipitem-{n}"><name>{escape(media[a].name)}</name>'
                f'<enabled>{"TRUE" if enabled else "FALSE"}</enabled><duration>{max(1, _f(media[a].duration, fps))}'
                f'</duration>{rate}<start>{rec_in}</start><end>{rec_out}</end><in>{src_in}</in><out>{src_out}</out>'
                f'{file_ref(a)}{track}{speed_fx(speed)}</clipitem>')

    v1, a1, v2, a2, v3 = [], [], [], [], []
    items = _spine(plan, fps)
    for k, it in enumerate(items):
        if it.get("gap") or it["clip"].asset_id not in media or it["clip"].asset_id == CARD:
            continue
        c: Clip = it["clip"]
        if it["dissolve"] and k > 0 and not items[k - 1].get("gap"):
            d = it["dissolve"]
            v1.append(f'<transitionitem>{rate}<start>{it["rec_in"] - d // 2}</start><end>{it["rec_in"] - d // 2 + d}'
                      '</end><alignment>center</alignment><effect><name>Cross Dissolve</name><effectid>'
                      'Cross Dissolve</effectid><effectcategory>Dissolve</effectcategory><effecttype>transition'
                      '</effecttype><mediatype>video</mediatype></effect></transitionitem>')
        args = (c.asset_id, it["rec_in"], it["rec_out"], it["src_in"], it["src_out"], c.speed)
        v1.append(clipitem(*args, "video"))
        if media[c.asset_id].has_audio and not media[c.asset_id].still:
            a1.append(clipitem(*args, "audio", enabled=not c.muted))
    for b in _b_roll(plan, fps):
        if b["asset_id"] not in media:
            continue
        args = (b["asset_id"], b["rec_in"], b["rec_out"], b["src_in"], b["src_out"], b["speed"])
        v2.append(clipitem(*args, "video"))
        if media[b["asset_id"]].has_audio and not b["muted"]:
            a2.append(clipitem(*args, "audio"))
    for t in _titles(plan, fps):
        n += 1
        dur = max(1, t["rec_out"] - t["rec_in"])
        v3.append(f'<generatoritem id="title-{n}"><name>{escape(t["text"].splitlines()[0][:40])}</name>'
                  f'<enabled>TRUE</enabled><duration>{dur}</duration>{rate}<start>{t["rec_in"]}</start>'
                  f'<end>{t["rec_in"] + dur}</end><in>0</in><out>{dur}</out><anamorphic>FALSE</anamorphic>'
                  '<alphatype>black</alphatype><effect><name>Text</name><effectid>Text</effectid><effectcategory>'
                  'Text</effectcategory><effecttype>generator</effecttype><mediatype>video</mediatype>'
                  f'<parameter><parameterid>str</parameterid><name>Text</name><value>{escape(t["text"])}</value>'
                  f'</parameter><parameter><parameterid>fontsize</parameterid><name>Font Size</name><value>'
                  f'{round(H / 17)}</value></parameter><parameter><parameterid>origin</parameterid><name>Origin</name>'
                  f'<value><horiz>0</horiz><vert>{t["y"] - 0.5:.3f}</vert></value></parameter></effect>'
                  '</generatoritem>')
    total = max((it["rec_out"] for it in items), default=0)

    def tracks(groups: list[list[str]]) -> str:
        return "".join(f"<track>{''.join(g)}</track>" for g in groups if g)

    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="4">\n'
            f'<sequence id="sequence-1"><name>{escape(_clean(title))}</name><duration>{total}</duration>{rate}'
            f'<timecode>{rate}<string>01:00:00:00</string><frame>{3600 * fps}</frame><displayformat>NDF'
            '</displayformat></timecode><media>'
            f'<video><format><samplecharacteristics>{rate}<width>{W}</width><height>{H}</height>'
            '<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>'
            f'{tracks([v1, v2, v3])}</video>'
            f'<audio>{tracks([a1, a2])}</audio>'
            '</media></sequence>\n</xmeml>\n')
