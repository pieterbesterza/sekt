"""Captions and on-screen text as an ASS subtitle script, burned in by ffmpeg's libass filter.

Word times come from the transcript and are mapped onto the output timeline through the plan's segments.
"""
from __future__ import annotations

import functools
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..plan.footage import FootageIndex
from ..plan.schema import Captions, EditPlan, TextItem
from . import icons
from .icons import FONTS_DIR

# display fonts anyone can pick: (ASS family, key in metrics.json)
FONT_FAMILY = {"anton": ("Anton", "Anton"), "bebas": ("Bebas Neue", "Bebas"), "serif": ("DM Serif Display", "DMSerif"),
               "marker": ("Permanent Marker", "Marker")}
ASS_EM = 1.219  # Montserrat's ascent + descent in ems
Y_MARK = "@@Y@@"  # stands for a caption's height in an event until build_ass has placed it
FONT_PREFERENCE = ["Montserrat", "Poppins", "Open Sans", "Ubuntu Sans", "Ubuntu", "Noto Sans", "DejaVu Sans"]


@functools.cache
def font_family() -> str:
    try:
        out = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return "DejaVu Sans"
    families = {f.strip() for line in out.splitlines() for f in line.split(",")}
    return next((f for f in FONT_PREFERENCE if f in families), "DejaVu Sans")


def ass_color(hex_rgb: str, alpha: int = 0) -> str:
    """#RRGGBB -> &HAABBGGRR (ASS is BGR with inverted alpha)."""
    r, g, b = hex_rgb[1:3], hex_rgb[3:5], hex_rgb[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def ass_time(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    cs = int(round((s - int(s)) * 100))
    s_int = int(s)
    if cs == 100:
        s_int, cs = s_int + 1, 0
    return f"{int(h)}:{int(m):02d}:{s_int:02d}.{cs:02d}"


def esc(text: str) -> str:
    # no override tags, and no control characters: libass also ends a line at \r, which could start a new
    # Dialogue/section line in the subtitle file
    text = text.replace("\\", "").replace("{", "(").replace("}", ")")
    return "".join(" " if (ord(c) < 32 or ord(c) == 127 or c in "  \x85") else c for c in text)


# -------------------------------------------------------------- words on the output timeline

def output_words(plan: EditPlan, index: FootageIndex) -> list[tuple[str, float, float]]:
    """(text, output start, output end) for every spoken word in the edit, with the user's corrections applied
    (a correction with empty text hides the word)."""
    return [(w["text"], w["start"], w["end"]) for w in output_word_refs(plan, index) if w["text"]]


def output_word_refs(plan: EditPlan, index: FootageIndex) -> list[dict]:
    """Every spoken word in the edit, where it sits in the output and which source word it is (for the transcript
    editor: corrections are keyed by asset id + source start time)."""
    fixes = {(f.asset_id, round(f.t, 2)): f.text for f in plan.captions.corrections}
    words: list[dict] = []
    for seg, t0 in plan.timeline():
        if seg.muted:
            continue
        a = index.assets.get(seg.asset_id)
        if not a:
            continue
        seg_end_out = t0 + seg.duration
        for w in a.words_in(seg.start, seg.end):
            mid = (w.s + w.e) / 2
            if not (seg.start <= mid <= seg.end):
                continue
            s = t0 + (max(w.s, seg.start) - seg.start) / seg.speed
            e = t0 + (min(w.e, seg.end) - seg.start) / seg.speed
            if e - s < 0.04:
                e = s + 0.04
            original = w.w.strip()
            text = fixes.get((seg.asset_id, round(w.s, 2)), original)
            words.append({"text": text, "original": original, "start": round(s, 3), "end": round(min(e, seg_end_out), 3),
                          "asset_id": seg.asset_id, "t": round(w.s, 3), "segment": seg.id,
                          "fixed": text != original})
    words.sort(key=lambda x: x["start"])
    return words


# a caption line that ends on one of these reads as cut off ("WALK INTO THE | KITCHEN"): carry it to the next line
WEAK_ENDINGS = {"a", "an", "the", "of", "to", "in", "on", "at", "for", "with", "from", "by", "into", "onto", "and",
                "or", "but", "nor", "as", "if", "than", "my", "your", "our", "their", "his", "its", "i", "we", "very"}


def _weak(word: str) -> bool:
    return re.sub(r"[^\w']", "", word).lower() in WEAK_ENDINGS


def chunk_words(words: list[tuple[str, float, float]], max_words: int, max_chars: int,
                fits: Callable[[str], bool] | None = None) -> list[list]:
    """Group words into short caption lines, breaking on pauses, sentence ends and commas. A line never ends on a weak
    word like "the" or "of" when it was only broken for length: that word starts the next line instead. `fits` says
    whether a line really fits the frame: captions are one line and nothing re-wraps them, so a line that's too wide
    would run off the edge."""
    def too_wide(line: list, w: tuple) -> bool:
        return fits is not None and not fits(" ".join(x[0] for x in [*line, w]))

    chunks: list[list] = []
    cur: list = []
    for w in words:
        if cur:
            gap = w[1] - cur[-1][2]
            text_len = sum(len(x[0]) + 1 for x in cur) + len(w[0])
            natural = gap > 0.6 or re.search(r"[.!?]$", cur[-1][0]) or (len(cur) > 1 and re.search(r"[,;:]$", cur[-1][0]))
            if natural or len(cur) >= max_words or text_len > max_chars or too_wide(cur, w):
                carry = [cur.pop()] if not natural and len(cur) > 1 and _weak(cur[-1][0]) else []
                chunks.append(cur)
                cur = carry
                if cur and too_wide(cur, w):
                    chunks.append(cur)
                    cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


# -------------------------------------------------------------- styles

SIZE_SCALE = {"s": 0.75, "m": 1.0, "l": 1.25, "xl": 1.5}
CAP_SIZE = {"bold": 1.1, "clean": .82, "boxed": .85, "karaoke": 1.0, "subtle": .86, "spotlight": .92, "serif": 1.05,
            "boxword": 1.0, "pop": 1.35, "minimal": .7}  # each caption style's size, against the frame's base size
UPPERCASE_STYLES = ("bold", "karaoke", "boxed", "pop", "boxword")


def _style_line(name: str, font: str, size: int, primary: str, outline_col: str, back: str, bold: bool,
                border_style: int, outline: float, shadow: float, align: int, mv: int, ml: int = 40,
                mr: int = 40, spacing: float = 0, secondary: str | None = None) -> str:
    return (f"Style: {name},{font},{size},{primary},{secondary or primary},{outline_col},{back},{-1 if bold else 0},0,0,0,"
            f"100,100,{spacing},0,{border_style},{outline},{shadow},{align},{ml},{mr},{mv},1")


def build_ass(plan: EditPlan, index: FootageIndex, width: int, height: int,
              follow: dict[str, list] | None = None) -> str:
    font = caption_font()
    c0 = plan.captions
    if c0.font in FONT_FAMILY or c0.style == "serif":
        font = FONT_FAMILY[c0.font if c0.font in FONT_FAMILY else "serif"][0]
    short = min(width, height)
    vertical = height > width
    c = plan.captions
    scale = SIZE_SCALE[c.size]
    base = short * (0.075 if vertical else 0.062) * scale
    side = int(width * (0.09 if vertical else 0.06))
    words = output_words(plan, index) if c.enabled else []
    measure = _cap_measure(c)
    widest = max((measure(w[0], base) for w in words), default=0.0)
    if widest > width - 2 * side:  # the longest word sets the size, so every line in the video matches
        base *= (width - 2 * side) / widest
    size = int(base * CAP_SIZE[c.style])
    styles = []
    align = {"bottom": 2, "middle": 2, "top": 8}[c.position]
    # keep clear of platform UI (TikTok/Shorts overlay the bottom ~20% and the right edge); "middle" sits a bit below
    # centre so it doesn't cover mouths in talking-head framing
    mv = {"bottom": int(height * (0.24 if vertical else 0.08)), "middle": int(height * 0.34),
          "top": int(height * 0.12)}[c.position]
    white = ass_color(c.color)
    black = ass_color("#000000")
    if c.style == "bold":
        styles.append(_style_line("Cap", font, size, white, black, ass_color("#000000", 0x60), True, 1,
                                  max(2, short * 0.006 * scale), max(1, short * 0.003), align, mv, side, side))
    elif c.style == "clean":
        styles.append(_style_line("Cap", font, size, white, ass_color("#000000", 0x40),
                                  ass_color("#000000", 0x80), False, 1, max(1, short * 0.0025),
                                  max(1, short * 0.002), align, mv, side, side))
    elif c.style == "boxed":
        styles.append(_style_line("Cap", font, size, white, ass_color("#101010", 0x30),
                                  ass_color("#101010", 0x30), True, 3, max(4, short * 0.012), 0, align, mv, side,
                                  side))
    elif c.style == "karaoke":
        styles.append(_style_line("Cap", font, size, ass_color(c.highlight), black,
                                  ass_color("#000000", 0x60), True, 1, max(2, short * 0.005), 1, align, mv,
                                  side, side, secondary=white))
    elif c.style == "subtle":
        # what the most-watched explainers use: small sentence-case words low in the frame, changing fast
        # (a touch bigger and heavier than the measured look: thin text vanished on patterned clothes)
        styles.append(_style_line("Cap", font, size, white, ass_color("#000000", 0x08), ass_color("#000000", 0x40),
                                  True, 1, max(2, short * 0.0062), max(1, short * 0.0045), align, mv, side, side))
    elif c.style == "spotlight":
        # the whole phrase is there, dimmed; the word being said is lit
        styles.append(_style_line("Cap", font, size, white, ass_color("#000000", 0x38), ass_color("#000000", 0x70),
                                  True, 1, max(1.5, short * 0.0042), max(1, short * 0.003), align, mv, side, side))
    elif c.style == "serif":
        styles.append(_style_line("Cap", font, size, white, ass_color("#000000", 0x48), ass_color("#000000", 0x68),
                                  False, 1, max(1, short * 0.0028), max(1, short * 0.004), align, mv, side, side))
    elif c.style == "boxword":
        styles.append(_style_line("Cap", font, size, white, black, ass_color("#000000", 0x50), True, 1,
                                  max(2, short * 0.0055), max(1, short * 0.003), 5, 0, side, side))
        styles.append(_style_line("CapBox", font, 20, ass_color(c.highlight), ass_color(c.highlight), black, False, 1, 0, 0, 7,
                                  0, 0, 0))
    elif c.style == "pop":
        # TikTok-style: one or two big words at a time, the current word in the highlight colour, popping in
        styles.append(_style_line("Cap", font, size, white, black, ass_color("#000000", 0x40), True, 1,
                                  max(3, short * 0.008 * scale), max(1, short * 0.004), align, mv, side, side))
    else:  # minimal
        styles.append(_style_line("Cap", font, size, white, ass_color("#000000", 0x50),
                                  ass_color("#000000", 0x90), False, 1, max(1, short * 0.002), 1, align,
                                  int(mv * 0.6), side, side))
    events: list[str] = []
    placed = layout_texts(plan, width, height)
    for item in placed:
        styles.extend(item.styles)
        events.extend(item.events)
    placed = placed + element_bands(plan, width, height)  # captions keep clear of graphics too
    for t in plan.texts:  # name tags riding on someone's head (paths from services.follow_paths)
        if t.follow and (follow or {}).get(t.id):
            st, ev = _follow_events(t, follow[t.id], width, height)  # type: ignore[index]
            styles.extend(st)
            events.extend(ev)
    if c.enabled:
        # captions keep clear of on-screen text, graphics and faces. A line is placed once, for its whole time on
        # screen: its words are separate events, and moving between them makes the line jump mid-phrase
        cap_h = size * 1.5
        home = _caption_band(c.position, int(mv * .6) if c.style == "minimal" else mv, cap_h, height)
        home_y = (home[0] + home[1]) / 2
        if c.y is not None:
            home_y = c.y * height
            home = (home_y - cap_h / 2, home_y + cap_h / 2)
        caps = _caption_events(c, words, vertical, width, int(base), lambda t: measure(t, base) <= width - 2 * side)
        spans: dict[int, tuple[float, float]] = {}
        for start, end, _, _, line in caps:
            a, b = spans.get(line, (start, end))
            spans[line] = (min(a, start), max(b, end))
        heights: dict[int, float | None] = {}
        for line, (start, end) in spans.items():
            blocked = [x.band for x in placed if start < x.end and end > x.start]
            blocked += _face_band(plan, index, start, width, height) + _face_band(plan, index, end - .05, width, height)
            heights[line] = (_free_y(home_y, blocked, cap_h, height, vertical)
                             if any(_overlaps(home, x) for x in blocked) else None)
        for start, end, style, text, line in caps:
            y_at = heights[line]
            if y_at is None and (c.y is not None or Y_MARK in text):
                y_at = home_y
            if Y_MARK in text:
                text = text.replace(Y_MARK, str(int(y_at)))  # type: ignore[arg-type]
            elif y_at is not None:
                text = r"{\an5\pos(" + f"{width // 2},{int(y_at)}" + r")}" + text
            layer = 1 if c.style == "boxword" and style == "Cap" else 0
            events.append(f"Dialogue: {layer},{ass_time(start)},{ass_time(end)},{style},,0,0,0,,{text}")
    return "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 2", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        *styles, "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events, "",
    ])


def element_bands(plan: EditPlan, width: int, height: int) -> list[Placed]:
    """Where the graphics are, so captions can step around them. Thin or pointing pieces don't block anything."""
    from .motion import FULL_FRAME, element_box

    out = []
    for e in plan.elements:
        if e.kind in FULL_FRAME or e.kind in ("arrow", "circle", "callout", "censor", "hud_stat") or e.follow:
            continue
        b = element_box(e, width, height)
        out.append(Placed(e.start, e.start + e.duration, (b.y, b.y + b.h), [], []))
    return out


def _is_key(word: str, keys: set[str]) -> bool:
    return re.sub(r"[^\w']", "", word).lower() in keys


def _cased(c: Captions, word: str) -> str:
    return word.upper() if c.uppercase and c.style in UPPERCASE_STYLES else word


def _cap_measure(c: Captions) -> Callable[[str, float], float]:
    """Width of a caption line in pixels at a base size, with a little room for outlines and the pop-in."""
    name = c.font if c.font in FONT_FAMILY else "serif" if c.style == "serif" else None
    weight = FONT_FAMILY[name][1] if name else "Bold"

    def measure(text: str, base: float) -> float:
        return text_width(_cased(c, text), weight, base * CAP_SIZE[c.style] / ASS_EM) * 1.04
    return measure


def _caption_events(c: Captions, words: list, vertical: bool, width: int = 1080, fs_box: int = 60,
                    fits: Callable[[str], bool] | None = None) -> list[tuple[float, float, str, str, int]]:
    """(start, end, style, text, line): `line` numbers the caption line each event belongs to."""
    max_words = {"bold": 3 if vertical else 4, "karaoke": 5, "clean": 7, "boxed": 6, "minimal": 8, "pop": 2, "subtle": 3,
                 "spotlight": 5, "serif": 4, "boxword": 3}[c.style]
    max_chars = {"bold": 18 if vertical else 26, "karaoke": 30, "clean": 42, "boxed": 36, "minimal": 50, "pop": 14,
                 "subtle": 22, "spotlight": 28, "serif": 24, "boxword": 18}[c.style]
    hl = ass_color(c.highlight)
    keys = {re.sub(r"[^\w']", "", k).lower() for k in c.keywords}
    events = []
    chunks = chunk_words(words, max_words, max_chars, fits)
    for i, ch in enumerate(chunks):
        first = len(events)
        start = ch[0][1]
        nxt = chunks[i + 1][0][1] if i + 1 < len(chunks) else ch[-1][2] + 0.6
        end = min(ch[-1][2] + 0.35, nxt)
        texts = [esc(_cased(c, w[0])) for w in ch]
        unsaid = lambda j: [r"{\alpha&HFF&}" + " ".join(texts[j + 1:])] if j + 1 < len(texts) else []  # noqa: E731
        if c.style == "subtle":
            # words arrive as they're said; the rest of the line is laid out but invisible, so nothing slides sideways.
            # A keyword wears the highlight
            for j, w in enumerate(ch):
                we = ch[j + 1][1] if j + 1 < len(ch) else end
                shown = [(r"{\c" + hl + "&}" + texts[k] + r"{\r}") if _is_key(ch[k][0], keys) else texts[k]
                         for k in range(j + 1)]
                events.append((w[1], we, "Cap", " ".join(shown + unsaid(j))))
        elif c.style == "spotlight":
            for j, w in enumerate(ch):
                we = ch[j + 1][1] if j + 1 < len(ch) else end
                parts = []
                for k, tx in enumerate(texts):
                    if k == j:
                        col = (r"\c" + hl + "&") if _is_key(ch[k][0], keys) else ""
                        parts.append(r"{\1a&H00&\3a&H38&" + col + "}" + tx + r"{\r}")
                    else:
                        parts.append(r"{\1a&H78&\3a&HB0&}" + tx + r"{\r}")
                events.append((w[1], we, "Cap", " ".join(parts)))
        elif c.style == "serif":
            # the key word in italics and the highlight colour (the longest one when the plan names none)
            pick = next((k for k, w in enumerate(ch) if _is_key(w[0], keys)), None)
            if pick is None and not keys:
                pick = max(range(len(ch)), key=lambda k: len(ch[k][0])) if len(ch) > 1 else None
            parts = [(r"{\i1\c" + hl + "&}" + tx + r"{\r}") if k == pick else tx for k, tx in enumerate(texts)]
            events.append((start, end, "Cap", r"{\fad(70,50)}" + " ".join(parts)))
        elif c.style == "boxword":
            # the word being said sits on a coloured pill, drawn at the word's exact place in the line
            fs = fs_box / ASS_EM  # libass scales a font to its ascent + descent, not its em
            ws = [text_width(t, "Bold", fs) for t in texts]
            space = fs * .3
            line_w = sum(ws) + space * (len(ws) - 1)
            k_fit = min(1.0, width * .86 / line_w) if line_w else 1.0
            pad, h = fs * .28 * k_fit, fs * 1.5 * k_fit
            x = width / 2 - line_w * k_fit / 2
            for j, w in enumerate(ch):
                we = ch[j + 1][1] if j + 1 < len(ch) else end
                bw = ws[j] * k_fit + 2 * pad
                path = rounded_rect(bw, h, h * .28)
                events.append((w[1], we, "CapBox", rf"{{\an4\pos({int(x - pad)},{Y_MARK})\p1}}" + path))
                events.append((w[1], we, "Cap", rf"{{\an5\pos({width // 2},{Y_MARK})\fscx{int(k_fit * 100)}\fscy{int(k_fit * 100)}}}"
                               + " ".join(texts)))
                x += (ws[j] + space) * k_fit
        elif c.style == "bold":
            # one event per word: the whole line, current word highlighted. Each new line pops in from 88% to full size
            # in 90 ms (the tags are repeated after the highlighted word, since \r resets). The word changes colour
            # only: growing it would push the rest of the centred line sideways on every word
            for j, w in enumerate(ch):
                ws = w[1]
                we = ch[j + 1][1] if j + 1 < len(ch) else end
                grow = r"\fscx88\fscy88\t(0,90,\fscx100\fscy100)" if j == 0 else ""
                parts = []
                for k, tx in enumerate(texts):
                    if k == j:
                        parts.append(r"{\c" + hl + "&" + grow + "}" + tx + r"{\r" + grow + "}")
                    else:
                        parts.append(tx)
                lead = r"{\fad(40,0)" + grow + "}" if j == 0 else ""
                events.append((ws, we, "Cap", f"{lead}{' '.join(parts)}"))
        elif c.style == "pop":
            # each word pops in (scale 70% -> 112% -> 100%) in the highlight colour; earlier words stay white and the
            # words still to come hold their place, invisible
            for j, w in enumerate(ch):
                ws = w[1]
                we = ch[j + 1][1] if j + 1 < len(ch) else end
                shown = []
                for k in range(j + 1):
                    if k == j:
                        shown.append(r"{\c" + hl + r"&\fscx70\fscy70\t(0,90,\fscx112\fscy112)"
                                     r"\t(90,160,\fscx100\fscy100)}" + texts[k] + r"{\r}")
                    else:
                        shown.append(texts[k])
                events.append((ws, we, "Cap", " ".join(shown + unsaid(j))))
        elif c.style == "karaoke":
            parts = []
            for j, w in enumerate(ch):
                dur_cs = int(round(((ch[j + 1][1] if j + 1 < len(ch) else w[2]) - w[1]) * 100))
                parts.append(r"{\kf" + str(max(1, dur_cs)) + "}" + texts[j])
            events.append((start, end, "Cap", " ".join(parts)))
        else:
            events.append((start, end, "Cap", " ".join(texts)))
        events[first:] = [(*e, i) for e in events[first:]]
    return events


# -------------------------------------------------------------- on-screen text: layout engine
#
# Every text is wrapped and sized here (WrapStyle 2: libass never re-wraps), so the block's real size is known and
# texts can be stacked without overlapping each other, their subtitle, or the captions. Text is centred on its
# anchor (\an5), so pop/bounce/pulse scale from the middle. Styles button / panel / sticker / list are drawn on a
# rounded shape (an ASS vector drawing under the text, with a soft shadow).

def _family(weight: str) -> str | None:
    return next((fam for fam, key in FONT_FAMILY.values() if key == weight), None)


def caption_font() -> str:
    return "Montserrat" if (FONTS_DIR / "Montserrat-Bold.ttf").exists() else font_family()


def text_font(weight: str) -> str:
    """ExtraBold for display text, SemiBold for quieter styles; system font if the bundled one is missing."""
    if _family(weight):
        return _family(weight)  # type: ignore[return-value]
    if not (FONTS_DIR / f"Montserrat-{weight}.ttf").exists():
        return font_family()
    return "Montserrat" if weight == "Bold" else f"Montserrat {weight}"


KIND_SIZE = {"title": 0.100, "end_card": 0.098, "card": 0.084, "lower_third": 0.050}  # of the short side
SIZE_MUL = {"s": 0.75, "m": 1.0, "l": 1.2, "xl": 1.45}
STYLE_MUL = {"statement": 1.12, "box": 0.7, "highlight": 0.7, "button": 0.8, "panel": 0.8, "sticker": 0.78, "list": 0.7, "tag": 0.72}
DEFAULT_POS = {"title": "upper", "card": "center", "end_card": "center", "lower_third": "lower"}
# centre of the text block, as a share of the frame height. Vertical keeps the bottom ~20% free for platform buttons.
POS_V = {"top": 0.14, "upper": 0.29, "center": 0.47, "lower": 0.63, "bottom": 0.72}
POS_H = {"top": 0.14, "upper": 0.30, "center": 0.50, "lower": 0.70, "bottom": 0.83}
SAFE_V, SAFE_H = (0.08, 0.80), (0.06, 0.93)  # the vertical top clears the "Made with SEKT" badge
SHAPES = {"box", "highlight", "button", "panel", "sticker", "list", "tag"}
PILLS = {"box", "highlight", "button"}  # one line is a full pill; two lines soften into a rounded card
ICON_W = 1.0  # an icon is one em wide (the icon font's advance)
LINE_H = 1.22


@dataclass
class Placed:
    start: float
    end: float
    band: tuple[float, float]  # y range in pixels, subtitle included
    styles: list[str]
    events: list[str]


def _overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _caption_band(position: str, mv: int, cap_h: float, height: int) -> tuple[float, float]:
    if position == "top":
        return mv, mv + cap_h
    return height - mv - cap_h, height - mv


def _face_band(plan: EditPlan, index: FootageIndex, t: float, width: int, height: int) -> list[tuple[float, float]]:
    from ..plan.lint import face_at

    f = face_at(plan, index, t, width, height)
    return [(f[1] - f[2] * 1.1, f[1] + f[2] * 1.1)] if f else []


def _free_y(home_y: float, blocked: list[tuple[float, float]], cap_h: float, height: int, vertical: bool) -> float:
    """The caption's centre nearest its usual place in a gap between what's on screen (graphics, text, the speaker's
    face). A tight gap still takes a one-line caption; with no gap at all it stays low, because a caption on a graphic's
    edge reads better than one on someone's forehead."""
    top, bottom = height * (0.10 if vertical else 0.05), height * (0.86 if vertical else 0.95)
    gaps, edge = [], top
    for a, b in sorted(blocked):
        if a > edge:
            gaps.append((edge, min(a, bottom)))
        edge = max(edge, b)
    if edge < bottom:
        gaps.append((edge, bottom))
    for need in (cap_h, cap_h / 2):
        fits = [min(max(home_y, a + need / 2), b - need / 2) for a, b in gaps if b - a >= need]
        if fits:
            return min(fits, key=lambda y: abs(y - home_y))
    return bottom - cap_h / 4


def _luma(hex_rgb: str) -> float:
    r, g, b = (int(hex_rgb[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ink_on(fill: str, wanted: str) -> str:
    """The text colour on a filled shape: the wanted colour if it reads, else near-black or white."""
    return wanted if abs(_luma(wanted) - _luma(fill)) > 0.35 else ("#0B0B0C" if _luma(fill) > 0.5 else "#FFFFFF")


def words_with_accent(text: str) -> list[tuple[str, bool]]:
    """'Get your *free quote* :phone:' -> [(Get, F), (your, F), (free, T), (quote, T), (:phone:, F)]. Emoji become
    icons first."""
    text = icons.emoji_to_tokens(text)
    text = icons.TOKEN.sub(lambda m: f" {m.group(0)} ", text)  # an icon is always its own word
    out: list[tuple[str, bool]] = []
    accent = False
    for part in re.split(r"(\*)", text):
        if part == "*":
            accent = not accent
            continue
        out.extend((w, accent) for w in part.split())
    return out


@functools.cache
def _metrics() -> dict[str, dict[str, float]]:
    try:
        return json.loads((FONTS_DIR / "metrics.json").read_text())
    except (OSError, ValueError):
        return {}


def _is_icon(word: str) -> bool:
    m = icons.TOKEN.fullmatch(word)
    return bool(m) and icons.glyph(m.group(1)) is not None


def text_width(text: str, weight: str, fs: float) -> float:
    """Rendered width in pixels, from the bundled font's real glyph widths (an estimate if they're missing).
    Icon tokens count one em each."""
    n_icons = 0

    def drop(m: re.Match) -> str:
        nonlocal n_icons
        if icons.glyph(m.group(1)):
            n_icons += 1
            return ""
        return m.group(0)
    text = icons.TOKEN.sub(drop, text)
    widths = _metrics().get(weight)
    base = sum(widths.get(ch, 0.62) for ch in text) * fs if widths else len(text) * fs * 0.6
    return base + n_icons * ICON_W * fs


def wrap_words(words: list[tuple[str, bool]], max_w: float, measure) -> list[list[tuple[str, bool]]]:
    """Balanced lines: as few as fit in max_w, then the narrowest width that keeps that many lines, so lines come
    out even instead of one long line and a lonely word."""
    def greedy(limit: float) -> list[list[tuple[str, bool]]]:
        lines: list[list[tuple[str, bool]]] = [[]]
        for w in words:
            cur = lines[-1]
            if cur and measure(" ".join(x[0] for x in cur + [w])) > limit:
                lines.append([])
            lines[-1].append(w)
        return lines

    def from_end(limit: float) -> list[list[tuple[str, bool]]]:  # fills the last line first: no orphan at the end
        rev = list(reversed(words))
        lines: list[list[tuple[str, bool]]] = [[]]
        for w in rev:
            cur = lines[-1]
            if cur and measure(" ".join(x[0] for x in [w] + cur)) > limit:
                lines.append([])
            lines[-1].insert(0, w)
        return list(reversed(lines))

    lines = greedy(max_w)
    lo, hi = max(measure(w[0]) for w in words), max_w
    for _ in range(14):  # binary search the narrowest width with the same line count
        mid = (lo + hi) / 2
        if len(greedy(mid)) <= len(lines):
            hi = mid
        else:
            lo = mid
    options = [greedy(hi), from_end(hi), from_end(max_w)]
    options = [o for o in options if len(o) == len(lines)] or [lines]
    # the most even block: its shortest line as long as possible (no lonely word), then the narrowest
    return max(options, key=lambda o: (min(measure(" ".join(w[0] for w in ln)) for ln in o),
                                       -max(measure(" ".join(w[0] for w in ln)) for ln in o)))


def _anim(kind: str, x: int, y: int, h: float, dur_ms: int) -> tuple[str, bool]:
    """Override tags for the entrance (and a quick fade out). Returns (tags, uses_move)."""
    out = min(180, dur_ms // 4)
    pop = r"\fscx55\fscy55\t(0,140,\fscx110\fscy110)\t(140,230,\fscx100\fscy100)"
    if kind == "pop":
        return (rf"\fad(60,{out})" + pop, False)
    if kind == "pulse":  # pops in, then breathes gently: for buttons and calls to action
        beats = "".join(rf"\t({t},{t + 450},\fscx106\fscy106)\t({t + 450},{t + 900},\fscx100\fscy100)"
                        for t in range(400, max(400, dur_ms - 900), 900))
        return (rf"\fad(60,{out})" + pop + beats, False)
    if kind == "bounce":
        return (rf"\fad(40,{out})\fscx100\fscy0\t(0,150,\fscy118)\t(150,240,\fscy92)\t(240,320,\fscy100)", False)
    if kind == "slide_up":
        return (rf"\fad(120,{out})\move({x},{int(y + h * 0.035)},{x},{y},0,300)", True)
    if kind == "fade":
        return (rf"\fad(260,{max(out, 220)})", False)
    return ("", False)


def _render_words(lines: list[list[tuple[str, bool]]], accent: str, base: str, font: str, fs: float,
                  typewriter_ms: int = 0, accent_outline: tuple[str, str] | None = None,
                  icon_color: str | None = None) -> str:
    """Lines joined with ASS line breaks: *accent* words coloured (and re-outlined when given (accent, normal)
    outline colours), icons drawn from the icon font in the icon colour."""
    total = sum(len(line) for line in lines)
    step = typewriter_ms / max(1, total) if typewriter_ms else 0
    i, out_lines = 0, []
    for line in lines:
        parts = []
        for w, acc in line:
            if _is_icon(w):
                g = icons.glyph(icons.TOKEN.fullmatch(w).group(1))  # type: ignore[union-attr]
                tx = (r"{\fn" + icons.ICON_FONT + r"\c" + (icon_color or accent) + "&}" + g +
                      r"{\fn" + font + r"\c" + (accent if acc else base) + "&}")
            else:
                tx = esc(w)
                if acc:
                    on, off = ((r"\3c" + accent_outline[0] + "&", r"\3c" + accent_outline[1] + "&")
                               if accent_outline else ("", ""))
                    tx = r"{\c" + accent + "&" + on + "}" + tx + r"{\c" + base + "&" + off + "}"
            if step:
                t0 = int(i * step)
                tx = r"{\alpha&HFF&\t(" + f"{t0},{t0 + 1}" + r",\alpha&H00&)}" + tx
            parts.append(tx)
            i += 1
        out_lines.append(" ".join(parts))
    return r"\N".join(out_lines)


def _text_look(t: TextItem, fs: float, short: int) -> dict:
    look = _base_look(t, fs, short)
    if t.font in FONT_FAMILY:
        look["weight"] = FONT_FAMILY[t.font][1]
    return look


def _base_look(t: TextItem, fs: float, short: int) -> dict:
    """ASS style values for a text's look (fill: the colour of the box/shape behind it, if any)."""
    fill = t.background
    if t.style == "tag":  # the white header card seen across the most-watched explainers
        fill = fill or "#FFFFFF"
        return dict(weight="ExtraBold", border=1, outline=0, outline_col=ass_color(fill), back=ass_color(fill), shadow=0,
                    primary=_ink_on(fill, t.color if t.color != "#FFFFFF" else "#0B0B0C"), fill=fill, fill_alpha=0)
    if t.style == "box":
        fill = fill or "#0B0B0C"
        return dict(weight="ExtraBold", border=1, outline=0, outline_col=ass_color(fill), back=ass_color(fill), shadow=0,
                    primary=_ink_on(fill, t.color), fill=fill, fill_alpha=0x14)
    if t.style == "highlight":
        fill = fill or t.accent
        return dict(weight="ExtraBold", border=1, outline=0, outline_col=ass_color(fill), back=ass_color(fill), shadow=0,
                    primary=_ink_on(fill, t.color), fill=fill, fill_alpha=0)
    if t.style in ("button", "sticker"):
        fill = fill or t.accent
        return dict(weight="ExtraBold" if t.style == "button" else "Black", border=1, outline=0,
                    outline_col=ass_color(fill), back=ass_color(fill), shadow=0, primary=_ink_on(fill, t.color),
                    fill=fill, fill_alpha=0)
    if t.style in ("panel", "list"):
        fill = fill or "#121214"
        return dict(weight="ExtraBold", border=1, outline=0, outline_col=ass_color(fill), back=ass_color(fill),
                    shadow=0, primary=_ink_on(fill, t.color), fill=fill, fill_alpha=0x14)
    if t.style == "outline":
        return dict(weight="Black", border=1, outline=max(3, fs * 0.075), outline_col=ass_color(t.accent),
                    back=ass_color("#000000", 0x70), shadow=max(2, fs * 0.04), primary=t.color)
    if t.style == "minimal":
        return dict(weight="SemiBold", border=1, outline=max(1, fs * 0.02), outline_col=ass_color("#000000", 0x60),
                    back=ass_color("#000000", 0x60), shadow=max(1, fs * 0.05), primary=t.color)
    if t.style == "statement":
        return dict(weight="Black", border=1, outline=max(2, fs * 0.03), outline_col=ass_color("#000000", 0x50),
                    back=ass_color("#000000", 0x50), shadow=max(2, fs * 0.07), primary=t.color)
    # bold: the short-form look, thick black outline and a soft drop shadow, no box
    return dict(weight="ExtraBold", border=1, outline=max(3, fs * 0.085), outline_col=ass_color("#000000"),
                back=ass_color("#000000", 0x78), shadow=max(2, fs * 0.05), primary=t.color)


def _accent_for(t: TextItem, look: dict) -> str:
    """The accent colour actually drawn: never the same as the shape or box behind it."""
    fill = look.get("fill")
    if fill and abs(_luma(t.accent) - _luma(fill)) < 0.25:
        readable = [c for c in (t.color, "#FFFFFF", "#0B0B0C") if c != look["primary"]
                    and abs(_luma(c) - _luma(fill)) > 0.35]
        return readable[0] if readable else look["primary"]
    return t.accent


def _layout_one(t: TextItem, width: int, height: int, total: float) -> tuple[float, float, float, dict] | None:
    """Size and wrap one text. Returns (start, end, block height, parts) or None if it isn't on screen."""
    start, end = t.start, min(t.start + t.duration, total if total else t.start + t.duration)
    if end - start < 0.2:
        return None
    short, vertical = min(width, height), height > width
    boxed_name = t.kind == "lower_third" and t.style in ("box", "highlight")  # already small: boxes only shrink popups
    fs = short * KIND_SIZE[t.kind] * SIZE_MUL[t.size] * (1.0 if boxed_name else STYLE_MUL.get(t.style, 1.0))
    text = t.text.upper() if t.uppercase else t.text
    if t.style != "list":
        text = " ".join(text.replace("|", " ").split())
    if t.style == "list":  # one ticked line per item
        mark = f":{t.icon or 'check_circle'}:"
        items = [[(mark, False)] + words_with_accent(x) for x in text.split("|") if x.strip()][:6]
    else:
        lead = [(f":{t.icon}:", False)] if t.icon else []
        items = [lead + words_with_accent(text)]
    if not any(len(it) for it in items):
        return None
    shaped = t.style in SHAPES
    usable = width * ((0.84 if vertical else 0.72) if t.kind != "lower_third" else (0.80 if vertical else 0.55))
    max_lines = 6 if t.style == "list" else 1 if t.style == "button" else 2 if t.kind == "lower_third" or t.style == "tag" else 3
    while True:  # shrink until it fits and no single word is wider than the frame
        look = _text_look(t, fs, short)
        pad_x = fs * (0.9 if t.style == "button" else 0.65) if shaped else 0
        room = usable - 2 * pad_x - 2 * (look["outline"] if look["border"] == 3 else look["outline"] + look["shadow"])
        # headers and popups hug their words (libass draws at ascent + descent, so measured widths run a fifth wide)
        hug = 1 / ASS_EM if t.style in ("tag", "box", "highlight") else 1.0
        measure = functools.partial(lambda txt, f, wt: text_width(txt, wt, f) * hug, f=fs, wt=look["weight"])
        lines = [ln for it in items for ln in wrap_words(it, room, measure)]
        widest = max(measure(w[0]) for it in items for w in it)
        if (len(lines) <= max_lines and widest <= room) or fs < short * (0.045 if t.style == "button" else 0.03):
            break
        fs *= 0.92
    line_w = max(measure(" ".join(w[0] for w in ln)) for ln in lines)
    text_h = len(lines) * fs * LINE_H
    sub_fs = max(short * 0.042, fs * (0.62 if shaped else 0.5))
    sub_measure = functools.partial(lambda txt, f: text_width(txt, "SemiBold", f), f=sub_fs)
    sub_words = words_with_accent(t.subtitle)
    sub_lines = wrap_words(sub_words, room if shaped else usable, sub_measure) if sub_words else []
    sub_w = max((sub_measure(" ".join(w[0] for w in ln)) for ln in sub_lines), default=0)
    sub_h = len(sub_lines) * sub_fs * 1.25
    if shaped:
        pad_y = fs * (0.42 if t.style == "button" else 0.55)
        inside = t.style != "button"  # a button's subtitle sits under the pill
        gap = fs * 0.25 if (sub_lines and inside) else 0
        shape_w = max(line_w, sub_w if inside else 0) + 2 * pad_x
        shape_h = text_h + gap + (sub_h if inside else 0) + 2 * pad_y
        block = shape_h
        full = shape_h + (0 if inside or not sub_lines else sub_h + fs * 0.35)
    else:
        pad = fs * 0.08
        block = text_h + 2 * pad
        full = block + ((sub_h + fs * 0.35) if sub_lines else 0)
        shape_w = shape_h = 0.0
    return start, end, full, dict(fs=fs, lines=lines, block=block, line_w=line_w, sub_fs=sub_fs,
                                  sub_lines=sub_lines, shaped=shaped, shape_w=shape_w, shape_h=shape_h)


def place_texts(plan: EditPlan, width: int, height: int) -> list[tuple[TextItem, float, float, tuple[float, float], dict]]:
    """Where every text goes: (text, start, end, (top, bottom) in pixels, layout). Its chosen position, moved to the
    nearest free spot when it would cover another text. The renderer and the in-browser preview both use this."""
    pos_map, safe = (POS_V, SAFE_V) if height > width else (POS_H, SAFE_H)
    total = plan.total_duration()
    out: list[tuple[TextItem, float, float, tuple[float, float], dict]] = []
    for t in sorted(plan.texts, key=lambda x: (x.start, x.id)):
        if t.follow:  # drawn where the person is (_follow_events), or not at all when they can't be found
            continue
        laid = _layout_one(t, width, height, total)
        if not laid:
            continue
        start, end, h, L = laid
        want = t.position or ("top" if t.anchor == "whole" else DEFAULT_POS[t.kind])
        if t.y is not None:  # an exact height: that's where it goes
            top = min(max(t.y * height - h / 2, safe[0] * height), safe[1] * height - h)
            out.append((t, start, end, (top, top + h), L))
            continue
        order = [want] + sorted((p for p in pos_map if p != want), key=lambda p: abs(pos_map[p] - pos_map[want]))
        band = (0.0, 0.0)
        for name in order:
            cy = pos_map[name] * height
            top = min(max(cy - h / 2, safe[0] * height), safe[1] * height - h)  # whole block inside the safe area
            band = (top, top + h)
            if not any(start < x[2] and end > x[1] and _overlaps(band, x[3]) for x in out):
                break
        out.append((t, start, end, band, L))
    return out


def layout_texts(plan: EditPlan, width: int, height: int) -> list[Placed]:
    short, vertical = min(width, height), height > width
    side = int(width * (0.08 if vertical else 0.06))
    return [_events_for(t, start, end, band, L, width, height, side, short)
            for t, start, end, band, L in place_texts(plan, width, height)]


def rounded_rect(w: float, h: float, r: float) -> str:
    """ASS drawing of a w x h rectangle with round corners (r = h/2 makes a pill)."""
    r = max(0.0, min(r, w / 2, h / 2))
    k = r * 0.5523  # bezier handle for a quarter circle
    n = lambda v: f"{v:.1f}".rstrip("0").rstrip(".")  # noqa: E731
    return (f"m {n(r)} 0 l {n(w - r)} 0 b {n(w - r + k)} 0 {n(w)} {n(r - k)} {n(w)} {n(r)} l {n(w)} {n(h - r)} "
            f"b {n(w)} {n(h - r + k)} {n(w - r + k)} {n(h)} {n(w - r)} {n(h)} l {n(r)} {n(h)} "
            f"b {n(r - k)} {n(h)} 0 {n(h - r + k)} 0 {n(h - r)} l 0 {n(r)} b 0 {n(r - k)} {n(r - k)} 0 {n(r)} 0")


def _events_for(t: TextItem, start: float, end: float, band: tuple[float, float], L: dict, width: int, height: int,
                side: int, short: int) -> Placed:
    fs = L["fs"]
    look = _text_look(t, fs, short)
    name, sub_name, shape_name = f"T_{t.id}", f"S_{t.id}", f"D_{t.id}"
    font = text_font(look["weight"])
    base = ass_color(look["primary"])
    accent = _accent_for(t, look)
    left = t.kind == "lower_third"
    shaped = L["shaped"]
    main_h = L["shape_h"] if shaped else L["block"]
    cy = int(band[0] + main_h / 2)
    if shaped:
        cx = int(side + L["shape_w"] / 2) if left else width // 2
    else:
        cx = side if left else width // 2
    dur_ms = int((end - start) * 1000)
    anim, moves = _anim(t.animation, cx, cy, height, dur_ms)
    turn = rf"\frz5\org({cx},{cy})" if t.style == "sticker" else ""
    styles = [_style_line(name, font, int(fs), base, look["outline_col"], look["back"], look["weight"] == "Bold",
                          look["border"], look["outline"], look["shadow"], 5, 0, side, side,
                          -0.5 if t.style in ("statement", "bold") else 0)]
    events: list[str] = []
    type_ms = min(900, dur_ms // 3) if t.animation == "typewriter" else 0
    body = _render_words(L["lines"], ass_color(accent), base, font, fs, type_ms,
                         (ass_color("#0B0B0C"), look["outline_col"]) if t.style == "outline" else None)
    if shaped:
        w, h = L["shape_w"], L["shape_h"]
        radius = min(h / 2, fs * 0.9) if t.style in PILLS else fs * (0.3 if t.style == "tag" else 0.45)
        path = rounded_rect(w, h, radius)
        styles.append(_style_line(shape_name, font, 20, ass_color(look["fill"]), ass_color(look["fill"]),
                                  ass_color("#000000"), False, 1, 0, 0, 5, 0, 0, 0))
        drop = max(4, int(fs * 0.12))
        shadow_anim, _ = _anim(t.animation, cx, cy + drop, height, dur_ms)
        spos = "" if moves else rf"\pos({cx},{cy + drop})"
        events.append(f"Dialogue: 1,{ass_time(start)},{ass_time(end)},{shape_name},,0,0,0,,"
                      + "{" + spos + shadow_anim + turn + rf"\p1\c&H000000&\1a&H90&\blur{max(6, int(fs * 0.3))}" + "}"
                      + path)
        pos = "" if moves else rf"\pos({cx},{cy})"
        events.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},{shape_name},,0,0,0,,"
                      + "{" + pos + anim + turn + rf"\p1\1a&H{look['fill_alpha']:02X}&" + "}" + path)
        if L["sub_lines"] and t.style == "button":
            sub_y = int(band[0] + h + fs * 0.35)
            styles.append(_style_line(sub_name, text_font("SemiBold"), int(L["sub_fs"]), ass_color("#FFFFFF"),
                                      ass_color("#000000", 0x30), ass_color("#000000", 0x60), False, 1,
                                      max(1, L["sub_fs"] * 0.06), max(1, L["sub_fs"] * 0.06), 8, 0, side, side))
            sub = _render_words(L["sub_lines"], ass_color(t.accent), ass_color("#FFFFFF"), text_font("SemiBold"),
                                L["sub_fs"])
            events.append(f"Dialogue: 3,{ass_time(min(end, start + 0.18))},{ass_time(end)},{sub_name},,0,0,0,,"
                          + r"{\pos(" + f"{cx},{sub_y}" + r")\fad(220,180)}" + sub)
        elif L["sub_lines"]:  # the subtitle sits inside the shape, under the main lines
            sub = _render_words(L["sub_lines"], ass_color(accent), ass_color(look["primary"]), text_font("SemiBold"),
                                L["sub_fs"])
            body += r"\N{\fn" + text_font("SemiBold") + rf"\fs{int(L['sub_fs'])}\1a&H20&" + "}" + sub
        if t.style == "list":  # ticked lines read left-aligned, the block stays centred in its shape
            lx = int(cx - L["line_w"] / 2)
            list_anim, _ = _anim(t.animation, lx, cy, height, dur_ms)
            events.append(f"Dialogue: 3,{ass_time(start)},{ass_time(end)},{name},,0,0,0,,"
                          + "{" + (rf"\an4\pos({lx},{cy})" if not moves else r"\an4") + list_anim + turn + "}"
                          + body)
        else:
            events.append(f"Dialogue: 3,{ass_time(start)},{ass_time(end)},{name},,0,0,0,,"
                          + "{" + pos + anim + turn + "}" + body)
        return Placed(start, end, band, styles, events)
    pos = "" if moves else (rf"\an4\pos({cx},{cy})" if left else rf"\pos({cx},{cy})")
    events.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},{name},,0,0,0,,"
                  + "{" + (r"\an4" if left and moves else "") + pos + anim + "}" + body)
    if L["sub_lines"]:
        sub_y = int(band[0] + L["block"] + fs * 0.35)
        sub_align = 7 if left else 8
        styles.append(_style_line(sub_name, text_font("SemiBold"), int(L["sub_fs"]), ass_color("#FFFFFF"),
                                  ass_color("#000000", 0x30), ass_color("#000000", 0x60), False, 1,
                                  max(1, L["sub_fs"] * 0.06), max(1, L["sub_fs"] * 0.06), sub_align, 0, side, side))
        sub = _render_words(L["sub_lines"], ass_color(t.accent), ass_color("#FFFFFF"), text_font("SemiBold"),
                            L["sub_fs"])
        events.append(f"Dialogue: 2,{ass_time(min(end, start + 0.18))},{ass_time(end)},{sub_name},,0,0,0,,"
                      + r"{\pos(" + f"{cx},{sub_y}" + r")\fad(220,180)}" + sub)
    return Placed(start, end, band, styles, events)


TAG_SIZE = {"s": 0.036, "m": 0.044, "l": 0.054, "xl": 0.064}  # name size as a share of the frame's short side


def _follow_events(t: TextItem, path: list, width: int, height: int) -> tuple[list[str], list[str]]:
    """A name tag on someone: a rounded card (the name, the role smaller under it) with a pointer at the face,
    re-positioned every sample along the path (\\move between neighbouring samples, so it glides), fading in when
    they appear and out when they leave. It sits above the head, or under the chin when the head is near the top of
    the frame (the pointer then points up)."""
    short = min(width, height)
    fs = short * TAG_SIZE[t.size]
    sub_fs = fs * 0.7
    name_txt = t.text.upper() if t.uppercase else t.text
    name_w = text_width(name_txt, "ExtraBold", fs)
    sub_w = text_width(t.subtitle, "SemiBold", sub_fs) if t.subtitle else 0.0
    if max(name_w, sub_w) > width * 0.8:  # a long name: shrink to fit
        k = width * 0.8 / max(name_w, sub_w)
        fs, sub_fs, name_w, sub_w = fs * k, sub_fs * k, name_w * k, sub_w * k
    pad_x, pad_y = fs * 0.7, fs * 0.42
    w = max(name_w, sub_w) + 2 * pad_x
    h = fs * 1.15 + (sub_fs * 1.25 if t.subtitle else 0) + 2 * pad_y
    fill = t.background or "#FFFFFF"
    ink = _ink_on(fill, t.color)
    name, shape_name = f"T_{t.id}", f"D_{t.id}"
    styles = [_style_line(name, text_font("ExtraBold"), int(fs), ass_color(ink), ass_color(fill),
                          ass_color("#000000", 0xFF), False, 1, 0, 0, 5, 0, 0, 0),
              _style_line(shape_name, text_font("ExtraBold"), 20, ass_color(fill), ass_color(fill),
                          ass_color("#000000"), False, 1, 0, 0, 7, 0, 0, 0)]
    accent = ass_color(t.accent)
    body = "".join(rf"{{\c{accent}}}{esc(wd)}{{\c{ass_color(ink)}}}" if hi else esc(wd)
                   for wd, hi in [(x[0] + " ", x[1]) for x in words_with_accent(name_txt)]).rstrip()
    if t.subtitle:
        body += r"\N{\fn" + text_font("SemiBold") + rf"\fs{int(sub_fs)}\1a&H38&" + "}" + esc(t.subtitle)
    pointer = max(6.0, fs * 0.32)
    card = rounded_rect(w, h, min(h / 2, fs * 0.55))
    down = f"m {w / 2 - pointer:.1f} {h - 1:.1f} l {w / 2 + pointer:.1f} {h - 1:.1f} l {w / 2:.1f} {h + pointer:.1f}"
    up = f"m {w / 2 - pointer:.1f} 1 l {w / 2 + pointer:.1f} 1 l {w / 2:.1f} {-pointer:.1f}"
    margin = w / 2 + short * 0.02
    runs: list[list] = [[]]  # stretches where the person is on screen
    for p in path:
        if p is None:
            if runs[-1]:
                runs.append([])
        else:
            runs[-1].append(p)
    events: list[str] = []
    for run in (r for r in runs if len(r) >= 2):
        # above the head if the whole card fits there for most of the run, else under the chin; decided once per
        # run so the tag doesn't flip back and forth
        room = sorted(p[2] for p in run)[len(run) // 2]
        above = room - pointer - h - max(fs * 0.3, run[0][3] * 0.12) > short * 0.03

        def place(p: tuple) -> tuple[float, float]:
            gap = max(fs * 0.3, p[3] * 0.12) + pointer
            cx = min(max(p[1], margin), width - margin)
            cy = p[2] - gap - h / 2 if above else p[2] + p[3] * 1.08 + gap + h / 2
            return cx, min(max(cy, h / 2 + 4), height - h / 2 - 4)
        for i, (a, b) in enumerate(zip(run, run[1:])):
            (x0, y0), (x1, y1) = place(a), place(b)
            last = i == len(run) - 2
            fade = rf"\fad({180 if i == 0 else 0},{180 if last else 0})"
            t0, t1 = ass_time(a[0]), ass_time(b[0])
            shadow = rf"\move({x0 - w / 2:.0f},{y0 - h / 2 + fs * 0.12:.0f},{x1 - w / 2:.0f},{y1 - h / 2 + fs * 0.12:.0f})"
            events.append(f"Dialogue: 4,{t0},{t1},{shape_name},,0,0,0,,{{" + shadow + fade
                          + rf"\p1\c&H000000&\1a&HA0&\blur{max(4, int(fs * 0.35))}" + "}" + card)
            events.append(f"Dialogue: 5,{t0},{t1},{shape_name},,0,0,0,,{{"
                          + rf"\move({x0 - w / 2:.0f},{y0 - h / 2:.0f},{x1 - w / 2:.0f},{y1 - h / 2:.0f})" + fade
                          + r"\p1}" + card + " " + (down if above else up))
            events.append(f"Dialogue: 6,{t0},{t1},{name},,0,0,0,,{{"
                          + rf"\move({x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f})" + fade + "}" + body)
    return styles, events
