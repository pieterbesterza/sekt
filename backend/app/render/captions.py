"""Captions and on-screen text as an ASS subtitle script, burned in by ffmpeg's libass filter.

Word times come from the transcript and are mapped onto the output timeline through the plan's segments.
"""
from __future__ import annotations

import functools
import re
import subprocess

from ..plan.footage import FootageIndex
from ..plan.schema import Captions, EditPlan, TextItem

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


def chunk_words(words: list[tuple[str, float, float]], max_words: int, max_chars: int) -> list[list]:
    """Group words into short caption lines, breaking on pauses and sentence ends."""
    chunks: list[list] = []
    cur: list = []
    for w in words:
        if cur:
            gap = w[1] - cur[-1][2]
            text_len = sum(len(x[0]) + 1 for x in cur) + len(w[0])
            if len(cur) >= max_words or gap > 0.6 or text_len > max_chars or re.search(r"[.!?]$", cur[-1][0]):
                chunks.append(cur)
                cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    return chunks


# -------------------------------------------------------------- styles

SIZE_SCALE = {"s": 0.75, "m": 1.0, "l": 1.25, "xl": 1.5}


def _style_line(name: str, font: str, size: int, primary: str, outline_col: str, back: str, bold: bool,
                border_style: int, outline: float, shadow: float, align: int, mv: int, ml: int = 40,
                mr: int = 40, spacing: float = 0, secondary: str | None = None) -> str:
    return (f"Style: {name},{font},{size},{primary},{secondary or primary},{outline_col},{back},{-1 if bold else 0},0,0,0,"
            f"100,100,{spacing},0,{border_style},{outline},{shadow},{align},{ml},{mr},{mv},1")


def build_ass(plan: EditPlan, index: FootageIndex, width: int, height: int) -> str:
    font = font_family()
    short = min(width, height)
    vertical = height > width
    c = plan.captions
    scale = SIZE_SCALE[c.size]
    base = short * (0.075 if vertical else 0.062) * scale
    styles = []
    align = {"bottom": 2, "middle": 2, "top": 8}[c.position]
    # keep clear of platform UI (TikTok/Shorts overlay the bottom ~20% and the right edge); "middle" sits a bit below
    # centre so it doesn't cover mouths in talking-head framing
    mv = {"bottom": int(height * (0.24 if vertical else 0.08)), "middle": int(height * 0.34),
          "top": int(height * 0.12)}[c.position]
    side = int(width * (0.09 if vertical else 0.06))
    white = ass_color(c.color)
    black = ass_color("#000000")
    if c.style == "bold":
        styles.append(_style_line("Cap", font, int(base * 1.1), white, black, ass_color("#000000", 0x60), True, 1,
                                  max(2, short * 0.006 * scale), max(1, short * 0.003), align, mv, side, side))
    elif c.style == "clean":
        styles.append(_style_line("Cap", font, int(base * 0.82), white, ass_color("#000000", 0x40),
                                  ass_color("#000000", 0x80), False, 1, max(1, short * 0.0025),
                                  max(1, short * 0.002), align, mv, side, side))
    elif c.style == "boxed":
        styles.append(_style_line("Cap", font, int(base * 0.85), white, ass_color("#101010", 0x30),
                                  ass_color("#101010", 0x30), True, 3, max(4, short * 0.012), 0, align, mv, side,
                                  side))
    elif c.style == "karaoke":
        styles.append(_style_line("Cap", font, int(base), ass_color(c.highlight), black,
                                  ass_color("#000000", 0x60), True, 1, max(2, short * 0.005), 1, align, mv,
                                  side, side, secondary=white))
    elif c.style == "pop":
        # TikTok-style: one or two big words at a time, the current word in the highlight colour, popping in
        styles.append(_style_line("Cap", font, int(base * 1.35), white, black, ass_color("#000000", 0x40), True, 1,
                                  max(3, short * 0.008 * scale), max(1, short * 0.004), align, mv, side, side))
    else:  # minimal
        styles.append(_style_line("Cap", font, int(base * 0.7), white, ass_color("#000000", 0x50),
                                  ass_color("#000000", 0x90), False, 1, max(1, short * 0.002), 1, align,
                                  int(mv * 0.6), side, side))
    styles.append(_style_line("Title", font, int(short * (0.125 if vertical else 0.09)), ass_color("#FFFFFF"),
                              ass_color("#0B0B14", 0x48), ass_color("#000000", 0xFF), True, 3,
                              max(10, short * 0.03), 0, 5, 0, side, side, 0.5))
    styles.append(_style_line("Sub", font, int(short * (0.045 if vertical else 0.04)), ass_color("#FFFFFF", 0x10),
                              ass_color("#000000", 0x40), ass_color("#000000", 0x80), False, 1,
                              max(1, short * 0.003), 1, 5, 0, side, side, 1))
    styles.append(_style_line("Lower", font, int(short * 0.05), ass_color("#FFFFFF"), ass_color("#000000", 0x58),
                              ass_color("#000000", 0x58), True, 3, max(6, short * 0.014), 0, 1,
                              int(height * (0.30 if vertical else 0.12)), int(width * 0.06), side))
    events: list[str] = []
    total = plan.total_duration()
    big = [(t.start, t.start + t.duration) for t in plan.texts if t.kind in ("title", "card", "end_card")]
    if c.enabled:
        dodge_y = int(height * (0.82 if vertical else 0.90))
        for start, end, style, text in _caption_events(c, output_words(plan, index), vertical):
            if any(start < b_end and end > b_start for b_start, b_end in big):
                text = r"{\an2\pos(" + f"{width // 2},{dodge_y}" + r")}" + text  # move under the title card
            events.append(f"Dialogue: 0,{ass_time(start)},{ass_time(end)},{style},,0,0,0,,{text}")
    for t in plan.texts:
        events.extend(_text_events(t, width, height, total))
    return "\n".join([
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}",
        "WrapStyle: 0", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
        "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding",
        *styles, "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        *events, "",
    ])


def _caption_events(c: Captions, words: list, vertical: bool) -> list[tuple[float, float, str, str]]:
    max_words = {"bold": 3 if vertical else 4, "karaoke": 5, "clean": 7, "boxed": 6, "minimal": 8, "pop": 2}[c.style]
    max_chars = {"bold": 18 if vertical else 26, "karaoke": 30, "clean": 42, "boxed": 36, "minimal": 50,
                 "pop": 14}[c.style]
    hl = ass_color(c.highlight)
    events = []
    chunks = chunk_words(words, max_words, max_chars)
    for i, ch in enumerate(chunks):
        start = ch[0][1]
        nxt = chunks[i + 1][0][1] if i + 1 < len(chunks) else ch[-1][2] + 0.6
        end = min(ch[-1][2] + 0.35, nxt)
        texts = [esc(w[0].upper() if c.uppercase and c.style in ("bold", "karaoke", "boxed", "pop") else w[0])
                 for w in ch]
        if c.style == "bold":
            # one event per word: the whole line, current word highlighted and popped slightly
            for j, w in enumerate(ch):
                ws = w[1]
                we = ch[j + 1][1] if j + 1 < len(ch) else end
                parts = []
                for k, tx in enumerate(texts):
                    if k == j:
                        parts.append(r"{\c" + hl + r"&\fscx108\fscy108}" + tx + r"{\r}")
                    else:
                        parts.append(tx)
                pop = r"{\fad(40,0)}" if j == 0 else ""
                events.append((ws, we, "Cap", f"{pop}{' '.join(parts)}"))
        elif c.style == "pop":
            # each word pops in (scale 70% -> 112% -> 100%) in the highlight colour; earlier words stay white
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
                events.append((ws, we, "Cap", " ".join(shown)))
        elif c.style == "karaoke":
            parts = []
            for j, w in enumerate(ch):
                dur_cs = int(round(((ch[j + 1][1] if j + 1 < len(ch) else w[2]) - w[1]) * 100))
                parts.append(r"{\kf" + str(max(1, dur_cs)) + "}" + texts[j])
            events.append((start, end, "Cap", " ".join(parts)))
        else:
            events.append((start, end, "Cap", " ".join(texts)))
    return events


def _text_events(t: TextItem, width: int, height: int, total: float) -> list[str]:
    start, end = t.start, min(t.start + t.duration, total if total else t.start + t.duration)
    if end - start < 0.2:
        return []
    fade = r"{\fad(350,350)}"
    out = []
    if t.kind in ("title", "end_card", "card"):
        cy = height * (0.42 if t.subtitle else 0.5)
        out.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},Title,,0,0,0,,"
                   + r"{\pos(" + f"{width // 2},{int(cy)}" + r")}" + fade + esc(t.text))
        if t.subtitle:
            out.append(f"Dialogue: 2,{ass_time(start + 0.15)},{ass_time(end)},Sub,,0,0,0,,"
                       + r"{\pos(" + f"{width // 2},{int(height * 0.52)}" + r")}" + fade + esc(t.subtitle))
    else:  # lower third
        body = esc(t.text) + (r"\N{\b0\fs" + str(int(min(width, height) * 0.035)) + "}" + esc(t.subtitle)
                              if t.subtitle else "")
        out.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},Lower,,0,0,0,,{fade}{body}")
    return out
