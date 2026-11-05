"""Draws graphic elements (plan/elements.py) frame by frame with Skia and writes them as transparent video that the
final render lays over the picture. Everything is sized from the frame's short side, so previews and exports match.

Pure drawing: the input is validated data, nothing here reads user paths or runs anything from the plan.
"""
from __future__ import annotations

import functools
import hashlib
import math
import random
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import skia

from ..config import settings
from ..plan.schema import Element
from . import icons
from .icons import FONTS_DIR

FONT_FILES = {"black": "Montserrat-Black", "extrabold": "Montserrat-ExtraBold", "bold": "Montserrat-Bold",
              "semibold": "Montserrat-SemiBold", "medium": "Montserrat-Medium", "anton": "Anton-Regular",
              "bebas": "BebasNeue-Regular", "serif": "DMSerifDisplay-Regular", "serif_i": "DMSerifDisplay-Italic",
              "marker": "PermanentMarker-Regular", "icons": "MaterialIcons-Regular"}
TIERS = ["#FF6B6B", "#FFA94D", "#FFD43B", "#8CE99A", "#74C0FC", "#B197FC"]
# natural size in hundredths of the frame's short side (width, height)
SIZES: dict[str, tuple[float, float]] = {
    "line_chart": (84, 62), "bar_chart": (84, 62), "donut": (46, 46), "counter": (66, 34), "progress_bar": (80, 20),
    "gauge": (60, 40), "stat_card": (60, 30), "comparison": (84, 46), "tier_list": (84, 80), "ranked": (82, 70),
    "checklist": (80, 60), "steps": (82, 66), "timeline": (86, 38), "profile_card": (82, 22), "subscribe": (74, 18),
    "notification": (86, 20), "chat_bubble": (80, 60), "comment": (82, 22), "poll": (80, 50), "rating": (64, 22),
    "price_tag": (54, 34), "arrow": (24, 24), "circle": (34, 34), "callout": (54, 16), "countdown": (40, 40),
    "hud_stat": (30, 10), "map_pin": (50, 26), "quote": (84, 44), "title_reveal": (90, 46), "lower_third": (72, 16),
    "scoreboard": (78, 16), "custom": (60, 60),
}
FULL_FRAME = {"confetti", "burst", "story_bar", "ticker"}
NO_GROUP_ANIM = {"confetti", "burst", "story_bar", "ticker", "circle", "censor"}


def ease_out(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 1 - (1 - p) ** 3


def ease_in_out(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 4 * p ** 3 if p < .5 else 1 - (-2 * p + 2) ** 3 / 2


def ease_back(p: float) -> float:
    p = min(1.0, max(0.0, p))
    c = 1.70158
    return 1 + (c + 1) * (p - 1) ** 3 + c * (p - 1) ** 2


def ease_bounce(p: float) -> float:
    p = min(1.0, max(0.0, p))
    n, d = 7.5625, 2.75
    if p < 1 / d:
        return n * p * p
    if p < 2 / d:
        p -= 1.5 / d
        return n * p * p + .75
    if p < 2.5 / d:
        p -= 2.25 / d
        return n * p * p + .9375
    p -= 2.625 / d
    return n * p * p + .984375


EASE = {"linear": lambda p: min(1.0, max(0.0, p)), "out": ease_out, "in_out": ease_in_out, "back": ease_back,
        "bounce": ease_bounce}


def rgba(hex_rgb: str, a: float = 1.0) -> int:
    return skia.ColorSetARGB(int(max(0, min(1, a)) * 255), int(hex_rgb[1:3], 16), int(hex_rgb[3:5], 16),
                             int(hex_rgb[5:7], 16))


@functools.cache
def typeface(name: str) -> skia.Typeface:
    return skia.Typeface.MakeFromFile(str(FONTS_DIR / f"{FONT_FILES[name]}.ttf"))


def luma(h: str) -> float:
    return (0.2126 * int(h[1:3], 16) + 0.7152 * int(h[3:5], 16) + 0.0722 * int(h[5:7], 16)) / 255


def ink_on(fill: str) -> str:
    return "#0B0B0C" if luma(fill) > .55 else "#FFFFFF"


def mix(a: str, b: str, k: float) -> str:
    va = [int(a[i:i + 2], 16) for i in (1, 3, 5)]
    vb = [int(b[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x + (y - x) * k):02X}" for x, y in zip(va, vb))


def number(v: float, prefix: str = "", suffix: str = "", decimals: int = 0) -> str:
    return f"{prefix}{v:,.{decimals}f}{suffix}"


def plain(s: str) -> str:
    return icons.emoji_to_tokens(s).replace("*", "")


class Cx:
    """Drawing helpers for one element at one moment. w/h is its box, u is 1% of the frame's short side."""

    def __init__(self, canvas: skia.Canvas, w: float, h: float, u: float, t: float, dur: float, el: Element) -> None:
        self.c, self.w, self.h, self.u, self.t, self.dur = canvas, w, h, u, t, dur
        self.accent, self.ink, self.bg = el.accent, el.color, el.background
        self.el = el

    def p(self, delay: float = 0.0, length: float = .5, fn=ease_out) -> float:
        return fn((self.t - delay) / max(.01, length))

    def paint(self, color: str, a: float = 1.0, **kw) -> skia.Paint:
        return skia.Paint(AntiAlias=True, Color=rgba(color, a), **kw)

    def stroke(self, color: str, width: float, a: float = 1.0, cap=None, **kw) -> skia.Paint:
        return skia.Paint(AntiAlias=True, Color=rgba(color, a), Style=skia.Paint.kStroke_Style, StrokeWidth=width,
                          StrokeCap=cap if cap is not None else skia.Paint.kRound_Cap,
                          StrokeJoin=skia.Paint.kRound_Join, **kw)

    def card(self, x: float, y: float, w: float, h: float, r: float | None = None, fill: str | None = None,
             a: float = .94) -> None:
        r = self.u * 2.6 if r is None else r
        rect = skia.Rect.MakeXYWH(x, y + self.u * .7, w, h)
        self.c.drawRoundRect(rect, r, r, skia.Paint(AntiAlias=True, Color=rgba("#000000", .34 * a),
                                                    MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, self.u * 1.6)))
        self.c.drawRoundRect(skia.Rect.MakeXYWH(x, y, w, h), r, r, self.paint(fill or self.bg, a))

    def rrect(self, x: float, y: float, w: float, h: float, r: float, color: str, a: float = 1.0) -> None:
        self.c.drawRoundRect(skia.Rect.MakeXYWH(x, y, max(0.0, w), max(0.0, h)), r, r, self.paint(color, a))

    def width(self, s: str, size: float, font: str = "extrabold") -> float:
        return skia.Font(typeface(font), size).measureText(s)

    def fit(self, s: str, size: float, max_w: float, font: str = "extrabold") -> float:
        w = self.width(s, size, font)
        return size * max_w / w if w > max_w else size

    def text(self, s: str, x: float, y: float, size: float, color: str | None = None, font: str = "extrabold",
             align: str = "l", a: float = 1.0, max_w: float | None = None) -> float:
        """y is the vertical centre of the line. Returns the width drawn."""
        s = plain(s)
        if not s:
            return 0.0
        if max_w:
            size = self.fit(s, size, max_w, font)
        f = skia.Font(typeface(font), size)
        f.setSubpixel(True)
        f.setEdging(skia.Font.Edging.kSubpixelAntiAlias if False else skia.Font.Edging.kAntiAlias)
        w = f.measureText(s)
        m = f.getMetrics()
        bx = x - (w / 2 if align == "c" else w if align == "r" else 0)
        self.c.drawString(s, bx, y - (m.fAscent + m.fDescent) / 2, f, self.paint(color or self.ink, a))
        return w

    def wrap(self, s: str, size: float, max_w: float, font: str = "semibold") -> list[str]:
        lines, cur = [], ""
        for word in plain(s).split():
            test = f"{cur} {word}".strip()
            if cur and self.width(test, size, font) > max_w:
                lines.append(cur)
                cur = word
            else:
                cur = test
        return lines + ([cur] if cur else [])

    def icon(self, name: str, x: float, y: float, size: float, color: str | None = None, a: float = 1.0) -> None:
        g = icons.glyph(name)
        if not g:
            return
        f = skia.Font(typeface("icons"), size)
        m = f.getMetrics()
        w = f.measureText(g)
        self.c.drawString(g, x - w / 2, y - (m.fAscent + m.fDescent) / 2, f, self.paint(color or self.ink, a))


# ------------------------------------------------------------------ the kinds

def _head(c: Cx, title: str, y: float | None = None) -> float:
    """A title row at the top of a card; returns where the content can start."""
    if not title:
        return c.u * 3
    y = c.u * 5 if y is None else y
    c.text(title, c.u * 4, y, c.u * 4.4, max_w=c.w - c.u * 8)
    return y + c.u * 4.6


def line_chart(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    top = _head(c, p["title"]) + c.u * 2
    px, pw = c.u * 5, c.w - c.u * 10
    py, ph = top + c.u * 3, c.h - top - c.u * (10 if p["labels"] else 6)
    vals = p["points"]
    lo, hi = min(vals), max(vals)
    if hi - lo < 1e-9:
        hi = lo + 1
    pts = [(px + pw * .86 * i / (len(vals) - 1), py + ph * (1 - (v - lo) / (hi - lo))) for i, v in enumerate(vals)]
    for k in range(4):  # quiet grid
        gy = py + ph * k / 3
        c.c.drawLine(px, gy, px + pw, gy, c.stroke(c.ink, max(1, c.u * .14), .1))
    prog = c.p(.25, min(1.6, c.dur * .55), ease_in_out)
    path = skia.Path()
    path.moveTo(*pts[0])
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        mx = (x0 + x1) / 2
        path.cubicTo(mx, y0, mx, y1, x1, y1)
    length = skia.PathMeasure(path, False).getLength()
    drawn = length * prog
    tip = pts[0]
    pm = skia.PathMeasure(path, False)
    pos = pm.getPosTan(max(.1, drawn))
    if pos:
        tip = (pos[0].fX, pos[0].fY) if hasattr(pos[0], "fX") else (pos[0][0], pos[0][1])
    if p["area"] and prog > 0:
        area = skia.Path(path)
        area.lineTo(pts[-1][0], py + ph)
        area.lineTo(pts[0][0], py + ph)
        area.close()
        c.c.save()
        c.c.clipRect(skia.Rect.MakeLTRB(px - 2, py - c.u * 4, tip[0], py + ph))
        shader = skia.GradientShader.MakeLinear(points=[(0, py), (0, py + ph)],
                                                colors=[rgba(c.accent, .42), rgba(c.accent, 0)])
        c.c.drawPath(area, skia.Paint(AntiAlias=True, Shader=shader))
        c.c.restore()
    glow = c.stroke(c.accent, c.u * 1.6, .4, PathEffect=skia.DashPathEffect.Make([drawn + .01, length * 2], 0),
                    MaskFilter=skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, c.u * 1.1))
    c.c.drawPath(path, glow)
    c.c.drawPath(path, c.stroke(c.accent, c.u * 1.05, PathEffect=skia.DashPathEffect.Make([drawn + .01, length * 2], 0)))
    c.c.drawCircle(tip[0], tip[1], c.u * 1.9, c.paint(c.accent, .3))
    c.c.drawCircle(tip[0], tip[1], c.u * 1.1, c.paint("#FFFFFF"))
    val = lo + (vals[-1] - lo) * prog if vals[-1] >= vals[0] else vals[0] + (vals[-1] - vals[0]) * prog
    decimals = 1 if abs(vals[-1]) < 100 and any(v % 1 for v in vals) else 0
    label = number(val, p["prefix"], p["suffix"], decimals)
    size = c.u * 5.2
    lw = c.width(label, size)
    lx = min(max(tip[0] - lw - c.u * 3, px), c.w - lw - c.u * 7)
    ly = max(tip[1] - c.u * 5.5, top + c.u * 2.5)
    c.rrect(lx - c.u * 1.6, ly - c.u * 3.6, lw + c.u * 3.2, c.u * 7.2, c.u * 1.7, c.accent)
    c.text(label, lx, ly, size, ink_on(c.accent))
    for i, lb in enumerate(p["labels"][: len(pts)]):
        if lb:
            c.text(lb, pts[i][0], c.h - c.u * 5, c.u * 3, font="semibold", align="c", a=.7)


def bar_chart(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    top = _head(c, p["title"]) + c.u * 2
    bars = p["bars"]
    hi = max(max(b["value"] for b in bars), 1e-9)
    hl = p["highlight"] if p["highlight"] is not None else len(bars) - 1
    n = len(bars)
    if p["horizontal"]:
        row = (c.h - top - c.u * 4) / n
        for i, b in enumerate(bars):
            pr = c.p(.2 + i * .12, .7, ease_out)
            y = top + i * row
            c.text(b["label"], c.u * 4, y + row * .25, c.u * 3.2, font="semibold", max_w=c.w * .8)
            bw = (c.w - c.u * 8) * b["value"] / hi * pr
            col = c.accent if i == hl else mix(c.ink, c.bg, .55)
            c.rrect(c.u * 4, y + row * .47, c.w - c.u * 8, row * .36, row * .18, c.ink, .07)
            c.rrect(c.u * 4, y + row * .47, max(bw, row * .36), row * .36, row * .18, col)
            c.text(number(b["value"] * pr, p["prefix"], p["suffix"]), c.w - c.u * 4, y + row * .25, c.u * 3.2, align="r")
        return
    area_top, base = top + c.u * 7, c.h - c.u * 9
    slot = (c.w - c.u * 8) / n
    bw = min(slot * .66, c.u * 14)
    for i, b in enumerate(bars):
        pr = c.p(.2 + i * .12, .8, ease_back)
        cx = c.u * 4 + slot * (i + .5)
        bh = (base - area_top) * b["value"] / hi * pr
        col = c.accent if i == hl else mix(c.ink, c.bg, .6)
        c.rrect(cx - bw / 2, base - bh, bw, bh, c.u * 1.2, col)
        c.text(number(b["value"] * min(1, pr), p["prefix"], p["suffix"]), cx, base - bh - c.u * 3, c.u * 3.3, align="c",
               max_w=slot * .98)
        c.text(b["label"], cx, c.h - c.u * 5, c.u * 2.9, font="semibold", align="c", a=.8, max_w=slot * .95)


def donut(c: Cx, p: dict) -> None:
    c.c.drawCircle(c.w / 2, c.h / 2, c.w / 2, c.paint(c.bg, .94))
    r = c.w * .36
    sw = c.w * .11
    rect = skia.Rect.MakeLTRB(c.w / 2 - r, c.h / 2 - r, c.w / 2 + r, c.h / 2 + r)
    c.c.drawArc(rect, 0, 360, False, c.stroke(c.ink, sw, .1))
    pr = c.p(.2, 1.1, ease_in_out)
    v = p["value"] * pr
    c.c.drawArc(rect, -90, 3.6 * v, False, c.stroke(c.accent, sw))
    c.text(number(v, suffix=p["suffix"]), c.w / 2, c.h / 2 - (c.u * 2 if p["label"] else 0), c.w * .19, align="c", font="black")
    if p["label"]:
        c.text(p["label"], c.w / 2, c.h / 2 + c.w * .12, c.w * .07, font="semibold", align="c", a=.75, max_w=r * 1.5)


def counter(c: Cx, p: dict) -> None:
    pr = c.p(.1, min(1.5, c.dur * .6), ease_out)
    v = p["start"] + (p["value"] - p["start"]) * pr
    label = number(v, p["prefix"], p["suffix"], p["decimals"])
    final = number(p["value"], p["prefix"], p["suffix"], p["decimals"])
    if p["panel"]:
        c.card(0, 0, c.w, c.h, fill="#0B0E14")
        c.rrect(c.u * 2, c.u * 2, c.w - c.u * 4, c.h - c.u * 4, c.u * 1.8, c.accent, .06)
    size = c.fit(final, c.h * (.5 if p["label"] else .62), c.w * .86, "black")
    cy = c.h * (.42 if p["label"] else .5)
    if not p["panel"]:
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            c.text(label, c.w / 2 + dx * c.u * .5, cy + dy * c.u * .5, size, "#000000", "black", "c", .75)
    c.text(label, c.w / 2, cy, size, c.accent if p["panel"] else c.ink, "black", "c")
    if p["label"]:
        c.text(p["label"], c.w / 2, c.h * .8, c.u * 3.6, font="bold", align="c", a=.85, max_w=c.w * .9)


def progress_bar(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    pr = c.p(.2, 1.1, ease_in_out)
    c.text(p["label"], c.u * 4, c.h * .3, c.u * 3.8, max_w=c.w * .66)
    c.text(number(p["value"] * pr, suffix=p["suffix"]), c.w - c.u * 4, c.h * .3, c.u * 4.2, c.accent, "black", "r")
    bh = c.h * .24
    c.rrect(c.u * 4, c.h * .58, c.w - c.u * 8, bh, bh / 2, c.ink, .1)
    c.rrect(c.u * 4, c.h * .58, max(bh, (c.w - c.u * 8) * p["value"] / 100 * pr), bh, bh / 2, c.accent)


def gauge(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    cx, cy, r = c.w / 2, c.h * .74, c.w * .36
    rect = skia.Rect.MakeLTRB(cx - r, cy - r, cx + r, cy + r)
    sw = c.u * 3.2
    span = p["max"] - p["min"] or 1
    frac = min(1.0, max(0.0, (p["value"] - p["min"]) / span))
    pr = c.p(.2, 1.1, ease_back)
    c.c.drawArc(rect, 180, 180, False, c.stroke(c.ink, sw, .12))
    c.c.drawArc(rect, 180, 180 * min(1, frac * pr), False, c.stroke(c.accent, sw))
    ang = math.radians(180 + 180 * frac * pr)
    c.c.drawLine(cx, cy, cx + math.cos(ang) * r * .82, cy + math.sin(ang) * r * .82, c.stroke(c.ink, c.u * 1.1))
    c.c.drawCircle(cx, cy, c.u * 1.8, c.paint(c.ink))
    c.text(number(p["min"] + span * frac * min(1, pr), suffix=p["suffix"]), cx, c.h * .9, c.u * 4.6, align="c", font="black")
    if p["label"]:
        c.text(p["label"], cx, c.u * 4.4, c.u * 3.2, font="bold", align="c", a=.8, max_w=c.w * .86)


def stat_card(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    x = c.u * 4
    if p["icon"]:
        d = c.h * .56
        c.rrect(x, (c.h - d) / 2, d, d, c.u * 2, c.accent, .18)
        c.icon(p["icon"], x + d / 2, c.h / 2, d * .62, c.accent)
        x += d + c.u * 3.5
    room = c.w - x - c.u * 4
    c.text(p["value"], x, c.h * .4, c.h * .36, font="black", max_w=room * (.68 if p["delta"] else 1))
    c.text(p["label"], x, c.h * .74, c.u * 3.3, font="semibold", a=.75, max_w=room)
    if p["delta"]:
        s = c.u * 3.2
        w = c.width(p["delta"], s) + c.u * 2.8
        c.rrect(c.w - c.u * 3.5 - w, c.h * .23, w, c.u * 5.4, c.u * 2.7, c.accent, .2 * c.p(.4, .3) + .001)
        c.text(p["delta"], c.w - c.u * 3.5 - w / 2, c.h * .23 + c.u * 2.7, s, c.accent, align="c", a=c.p(.4, .3))


def comparison(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    top = _head(c, p["title"]) + c.u * 2
    hi = max(p["left_value"], p["right_value"], 1e-9)
    row = (c.h - top - c.u * 3) / 2
    for i, (name, val) in enumerate(((p["left"], p["left_value"]), (p["right"], p["right_value"]))):
        pr = c.p(.2 + i * .25, .9, ease_out)
        y = top + i * row
        win = val >= hi
        c.text(name, c.u * 4, y + row * .22, c.u * 3.6, font="bold", max_w=c.w * .58)
        c.text(number(val * pr, p["prefix"], p["suffix"]), c.w - c.u * 4, y + row * .22, c.u * 4.2,
               c.accent if win else c.ink, "black", "r")
        bh = row * .34
        c.rrect(c.u * 4, y + row * .46, c.w - c.u * 8, bh, bh / 2, c.ink, .08)
        c.rrect(c.u * 4, y + row * .46, max(bh, (c.w - c.u * 8) * val / hi * pr), bh, bh / 2,
                c.accent if win else mix(c.ink, c.bg, .55))


def tier_list(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h, a=.96)
    top = _head(c, p["title"]) if p["title"] else c.u * 3
    rows = p["rows"]
    gap = c.u * .9
    rh = (c.h - top - c.u * 3 - gap * (len(rows) - 1)) / len(rows)
    tw = rh * .95
    total = sum(len(r["items"]) for r in rows)
    times = p["reveal"] or [c.dur * .12 + c.dur * .72 * i / max(1, total) for i in range(total)]
    k = 0
    for i, r in enumerate(rows):
        y = top + i * (rh + gap)
        col = TIERS[i % len(TIERS)]
        c.rrect(c.u * 3, y, tw, rh, c.u * 1.2, col)
        c.text(r["tier"], c.u * 3 + tw / 2, y + rh / 2, rh * .5, "#0B0B0C", "black", "c")
        c.rrect(c.u * 3 + tw + gap, y, c.w - c.u * 6 - tw - gap, rh, c.u * 1.2, c.ink, .06)
        x = c.u * 3 + tw + gap * 2
        room = c.w - c.u * 3 - x
        slot = room / max(1, len(r["items"]))
        for item in r["items"]:
            at = times[k] if k < len(times) else c.dur
            k += 1
            pr = c.p(at, .35, ease_back)
            if pr <= 0:
                x += slot
                continue
            size = c.fit(plain(item), rh * .34, slot - c.u * 2.6, "bold")
            w = c.width(plain(item), size, "bold") + c.u * 2.4
            c.c.save()
            c.c.translate(x + w / 2, y + rh / 2)
            c.c.scale(pr, pr)
            c.rrect(-w / 2, -rh * .36, w, rh * .72, c.u * 1, c.ink, .95)
            c.text(item, 0, 0, size, ink_on(c.ink), "bold", "c")
            c.c.restore()
            x += slot


def ranked(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    top = _head(c, p["title"]) + c.u
    items = p["items"]
    row = (c.h - top - c.u * 3) / len(items)
    step = min(.5, c.dur * .7 / len(items))
    for i, it in enumerate(items):
        pr = c.p(.2 + (len(items) - 1 - i) * step, .4, ease_back)
        if pr <= 0:
            continue
        y = top + i * row
        c.c.save()
        c.c.translate((1 - pr) * c.u * 10, 0)
        col = c.accent if i == 0 else mix(c.ink, c.bg, .75)
        d = row * .74
        c.rrect(c.u * 4, y + (row - d) / 2, d, d, c.u * 1.3, col)
        c.text(str(i + 1), c.u * 4 + d / 2, y + row / 2, d * .56, ink_on(col), "black", "c")
        val = p["values"][i] if i < len(p["values"]) else ""
        vw = c.width(val, row * .34) + c.u * 2 if val else 0
        c.text(it, c.u * 5.5 + d, y + row / 2, row * .36, font="bold", max_w=c.w - d - c.u * 10 - vw)
        if val:
            c.text(val, c.w - c.u * 4, y + row / 2, row * .34, c.accent, "black", "r")
        c.c.restore()


def checklist(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    top = _head(c, p["title"]) + c.u
    items = p["items"]
    row = (c.h - top - c.u * 3) / len(items)
    step = min(.45, c.dur * .7 / len(items))
    col = "#FF5252" if p["cross"] else c.accent
    for i, it in enumerate(items):
        at = .2 + i * step
        pr = c.p(at, .35, ease_back)
        if pr <= 0:
            continue
        y = top + i * row + row / 2
        d = min(row * .68, c.u * 7)
        c.c.save()
        c.c.translate(c.u * 4 + d / 2, y)
        c.c.scale(pr, pr)
        c.c.drawCircle(0, 0, d / 2, c.paint(col))
        c.icon("close" if p["cross"] else "check", 0, 0, d * .76, ink_on(col))
        c.c.restore()
        c.text(it, c.u * 7 + d, y, min(row * .4, c.u * 4.4), font="bold", a=min(1, pr), max_w=c.w - d - c.u * 11)


def steps(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    top = _head(c, p["title"]) + c.u
    items = p["items"]
    row = (c.h - top - c.u * 3) / len(items)
    step = min(.7, c.dur * .75 / len(items))
    d = min(row * .66, c.u * 8)
    x = c.u * 4 + d / 2
    for i, it in enumerate(items):
        pr = c.p(.2 + i * step, .4, ease_back)
        y = top + i * row + row / 2
        if i < len(items) - 1:
            c.c.drawLine(x, y, x, y + row * min(1, c.p(.5 + i * step, step)), c.stroke(c.accent, c.u * .5, .45))
        if pr <= 0:
            continue
        c.c.save()
        c.c.translate(x, y)
        c.c.scale(pr, pr)
        c.c.drawCircle(0, 0, d / 2, c.paint(c.accent))
        c.text(str(i + 1), 0, 0, d * .56, ink_on(c.accent), "black", "c")
        c.c.restore()
        lines = c.wrap(it, c.u * 3.8, c.w - d - c.u * 11, "bold")[:2]
        for k, ln in enumerate(lines):
            c.text(ln, c.u * 6.5 + d, y + (k - (len(lines) - 1) / 2) * c.u * 4.6, c.u * 3.8, font="bold", a=min(1, pr))


def timeline(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    items = p["items"]
    y = c.h * .42
    x0, x1 = c.u * 8, c.w - c.u * 8
    pr = c.p(.2, min(1.8, c.dur * .7), ease_in_out)
    c.c.drawLine(x0, y, x1, y, c.stroke(c.ink, c.u * .8, .15))
    c.c.drawLine(x0, y, x0 + (x1 - x0) * pr, y, c.stroke(c.accent, c.u * .8))
    for i, it in enumerate(items):
        k = i / (len(items) - 1)
        x = x0 + (x1 - x0) * k
        on = pr >= k - .01
        c.c.drawCircle(x, y, c.u * (1.8 if on else 1.3), c.paint(c.accent if on else mix(c.ink, c.bg, .7)))
        slot = (x1 - x0) / (len(items) - 1) * .95
        c.text(it["label"], x, y - c.u * 6, c.u * 3.2, font="black", align="c", a=1 if on else .4, max_w=slot)
        if i < len(p["captions"]):
            c.text(p["captions"][i], x, y + c.u * 6, c.u * 2.6, font="semibold", align="c", a=.85 if on else .3, max_w=slot)


def profile_card(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h, c.h * .24, a=.97)
    d = c.h * .64
    cx = c.u * 3.5 + d / 2
    c.c.drawCircle(cx, c.h / 2, d / 2, c.paint(c.accent))
    c.text(plain(p["name"])[:1].upper(), cx, c.h / 2, d * .54, ink_on(c.accent), "black", "c")
    x = c.u * 6 + d
    btn = c.width(p["button"], c.u * 3) + c.u * 5
    room = c.w - x - btn - c.u * 6
    w = c.text(p["name"], x, c.h * (.36 if p["count"] or p["handle"] else .5), c.u * 3.8, max_w=room)
    if p["verified"]:
        c.icon("verified", x + w + c.u * 2.4, c.h * .36, c.u * 3.4, "#3B9DFF")
    sub = " · ".join(x2 for x2 in (p["handle"], p["count"]) if x2)
    c.text(sub, x, c.h * .66, c.u * 2.8, font="semibold", a=.7, max_w=room)
    click = c.dur * .55
    done = c.t >= click
    pulse = 1 - .1 * math.sin(min(1, max(0, (c.t - click) / .22)) * math.pi)
    bx = c.w - btn / 2 - c.u * 3.5
    c.c.save()
    c.c.translate(bx, c.h / 2)
    c.c.scale(pulse, pulse)
    col = mix(c.ink, c.bg, .75) if done else c.accent
    c.rrect(-btn / 2, -c.u * 3.6, btn, c.u * 7.2, c.u * 3.6, col)
    c.text("Following" if done and p["button"].lower() == "follow" else p["button"], 0, 0, c.u * 3, ink_on(col), align="c",
           max_w=btn - c.u * 2)
    c.c.restore()


def subscribe(c: Cx, p: dict) -> None:
    click = c.dur * .45
    done = c.t >= click
    c.card(0, 0, c.w, c.h, c.h / 2, a=.97)
    h = c.h * .6
    w = c.w * .58
    x = c.u * 3
    pulse = 1 - .08 * math.sin(min(1, max(0, (c.t - click) / .22)) * math.pi)
    c.c.save()
    c.c.translate(x + w / 2, c.h / 2)
    c.c.scale(pulse, pulse)
    col = mix(c.ink, c.bg, .78) if done else "#FF2D2D"
    c.rrect(-w / 2, -h / 2, w, h, h / 2, col)
    c.text(p["done"] if done else p["label"], 0, 0, h * .46, ink_on(col), align="c", max_w=w * .86)
    c.c.restore()
    for i, nm in enumerate(("thumb_up", "notifications")):
        on = c.t >= click + .3 + i * .25
        pr = ease_back(min(1, max(0, (c.t - click - .3 - i * .25) / .3))) if on else 1
        ix = x + w + c.u * (6 + i * 9)
        c.icon(nm, ix, c.h / 2, c.h * .46 * (.9 + .1 * pr), c.accent if on else c.ink, 1 if on else .6)
    # the pointer that clicks
    k = ease_in_out(c.t / max(.1, click))
    if c.t < click + .3:
        px, py = c.w * (1 - .55 * k), c.h * (1.25 - .55 * k)
        c.icon("near_me", px, py, c.u * 7, "#FFFFFF")


def notification(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h, c.u * 4, a=.97)
    d = c.h * .56
    x = c.u * 3.5
    c.rrect(x, (c.h - d) / 2, d, d, d * .24, c.accent)
    if p["icon"]:
        c.icon(p["icon"], x + d / 2, c.h / 2, d * .64, ink_on(c.accent))
    x += d + c.u * 3
    room = c.w - x - c.u * 4
    if p["app"]:
        c.text(p["app"].upper(), x, c.h * .24, c.u * 2.3, font="bold", a=.6, max_w=room * .7)
        c.text("now", c.w - c.u * 4, c.h * .24, c.u * 2.3, font="semibold", align="r", a=.5)
    c.text(p["title"], x, c.h * (.47 if p["app"] else .36), c.u * 3.5, max_w=room)
    if p["body"]:
        c.text(p["body"], x, c.h * .73, c.u * 2.9, font="semibold", a=.75, max_w=room)


def chat_bubble(c: Cx, p: dict) -> None:
    msgs = p["messages"]
    step = min(.9, c.dur * .75 / len(msgs))
    size = c.u * 3.7
    y = c.u * 1
    for i, m in enumerate(msgs):
        pr = c.p(.1 + i * step, .32, ease_back)
        if pr <= 0:
            break
        mine = i % 2 == 1
        lines = c.wrap(m, size, c.w * .66, "semibold")[:3]
        bw = max(c.width(x, size, "semibold") for x in lines) + c.u * 6
        bh = len(lines) * size * 1.3 + c.u * 3.6
        x = c.w - bw if mine else 0
        col = c.accent if mine else "#F2F3F5"
        ink = ink_on(col)
        c.c.save()
        c.c.translate(x + bw / 2, y + bh / 2)
        c.c.scale(pr, pr)
        c.card(-bw / 2, -bh / 2, bw, bh, c.u * 3.2, col, 1)
        for k, ln in enumerate(lines):
            c.text(ln, -bw / 2 + c.u * 3, -bh / 2 + c.u * 1.8 + size * .65 + k * size * 1.3, size, ink, "semibold")
        c.c.restore()
        y += bh + c.u * 1.6


def comment(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h, c.u * 3, "#FFFFFF", .98)
    ink = "#0B0B0C"
    d = c.u * 9
    x = c.u * 3
    y0 = c.u * 3
    col = c.accent
    c.c.drawCircle(x + d / 2, y0 + d / 2, d / 2, c.paint(col))
    c.text(plain(p["user"])[:1].upper(), x + d / 2, y0 + d / 2, d * .5, ink_on(col), "black", "c")
    tx = x + d + c.u * 2.5
    c.text(p["user"], tx, y0 + c.u * 1.6, c.u * 2.7, ink, "bold", a=.65, max_w=c.w - tx - c.u * 12)
    lines = c.wrap(p["text"], c.u * 3.4, c.w - tx - c.u * 4, "semibold")[:3]
    for k, ln in enumerate(lines):
        c.text(ln, tx, y0 + c.u * 6 + k * c.u * 4.3, c.u * 3.4, ink, "semibold")
    if p["likes"]:
        c.icon("favorite", c.w - c.u * 10, y0 + c.u * 1.6, c.u * 3, "#FF3B5C")
        c.text(p["likes"], c.w - c.u * 3, y0 + c.u * 1.6, c.u * 2.6, ink, "bold", "r", .7)


def poll(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    lines = c.wrap(p["question"], c.u * 4.2, c.w - c.u * 8, "extrabold")[:2]
    for k, ln in enumerate(lines):
        c.text(ln, c.u * 4, c.u * 5.5 + k * c.u * 5.2, c.u * 4.2)
    top = c.u * 5 + len(lines) * c.u * 5.2
    opts = p["options"]
    row = (c.h - top - c.u * 3) / len(opts)
    best = max(o["value"] for o in opts)
    total = sum(o["value"] for o in opts) or 1
    pct = [o["value"] / total * 100 if total > 101 or total < 99 else o["value"] for o in opts]
    for i, o in enumerate(opts):
        pr = c.p(.5, .9, ease_out)
        y = top + i * row
        h = row * .8
        c.rrect(c.u * 4, y, c.w - c.u * 8, h, h * .3, c.ink, .08)
        c.rrect(c.u * 4, y, max(h * .6, (c.w - c.u * 8) * pct[i] / 100 * pr), h, h * .3,
                c.accent if o["value"] == best else mix(c.ink, c.bg, .65))
        c.text(o["label"], c.u * 6.5, y + h / 2, h * .4, ink_on(c.accent) if o["value"] == best and pct[i] > 50 else c.ink, "bold",
               max_w=c.w * .62)
        c.text(f"{pct[i] * pr:.0f}%", c.w - c.u * 6, y + h / 2, h * .42, align="r", font="black")


def rating(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    size = c.w / 6
    x0 = (c.w - size * 5) / 2
    y = c.h * (.4 if p["label"] else .5)
    for i in range(5):
        pr = c.p(.15 + i * .1, .3, ease_back)
        cx = x0 + size * (i + .5)
        c.icon("star", cx, y, size * .96, c.ink, .16)
        fill = min(1.0, max(0.0, p["stars"] - i))
        if fill > 0 and pr > 0:
            c.c.save()
            c.c.clipRect(skia.Rect.MakeLTRB(cx - size / 2, 0, cx - size / 2 + size * fill, c.h))
            c.c.translate(cx, y)
            c.c.scale(pr, pr)
            c.icon("star", 0, 0, size * .96, "#FFC531")
            c.c.restore()
    if p["label"]:
        c.text(p["label"], c.w / 2, c.h * .78, c.u * 3.2, font="bold", align="c", a=.85, max_w=c.w * .9)


def price_tag(c: Cx, p: dict) -> None:
    c.c.save()
    c.c.translate(c.w / 2, c.h / 2)
    c.c.rotate(-4)
    c.c.translate(-c.w / 2, -c.h / 2)
    c.card(0, 0, c.w, c.h, c.u * 3, c.accent, 1)
    ink = ink_on(c.accent)
    has_was = bool(p["was"])
    if p["label"]:
        c.text(p["label"].upper(), c.w / 2, c.h * .2, c.u * 2.8, ink, "bold", "c", .85, max_w=c.w * .86)
    c.text(p["price"], c.w / 2, c.h * (.54 if has_was else .58), c.h * .4, ink, "black", "c", max_w=c.w * .86)
    if has_was:
        s = c.u * 3.2
        w = c.text(p["was"], c.w / 2, c.h * .85, s, ink, "bold", "c", .75)
        pr = c.p(.35, .3)
        c.c.drawLine(c.w / 2 - w / 2 - c.u, c.h * .85, c.w / 2 - w / 2 - c.u + (w + c.u * 2) * pr, c.h * .85,
                     c.stroke("#FF2D2D" if luma(c.accent) > .4 else "#FFFFFF", c.u * .55))
    c.c.restore()


ARROW_ANGLE = {"right": 0, "down_right": 45, "down": 90, "down_left": 135, "left": 180, "up_left": 225, "up": 270,
               "up_right": 315}


def arrow(c: Cx, p: dict) -> None:
    ang = ARROW_ANGLE[p["direction"]]
    nudge = math.sin(max(0, c.t - .3) * 7) * c.u * 1.1
    c.c.save()
    c.c.translate(c.w / 2, c.h / 2)
    c.c.rotate(ang)
    c.c.translate(nudge, 0)
    L, T = (c.w * .24, c.w * .075) if p["label"] else (c.w * .42, c.w * .13)
    path = skia.Path()
    for x, y in ((-L, -T * .55), (L * .15, -T * .55), (L * .15, -T * 1.45), (L, 0), (L * .15, T * 1.45), (L * .15, T * .55),
                 (-L, T * .55)):
        path.lineTo(x, y) if path.countPoints() else path.moveTo(x, y)
    path.close()
    c.c.drawPath(path, c.stroke("#FFFFFF", c.u * 1.3, .95))
    c.c.drawPath(path, c.paint(c.accent))
    c.c.restore()
    if p["label"]:
        rad = math.radians(ang)
        tw = c.width(plain(p["label"]), c.u * 3.3, "extrabold") + c.u * 3
        lx = min(max(c.w / 2 - math.cos(rad) * c.w * .36, tw / 2), c.w - tw / 2)
        ly = c.h / 2 - math.sin(rad) * c.h * .36
        c.rrect(lx - tw / 2, ly - c.u * 3, tw, c.u * 6, c.u * 1.5, c.accent)
        c.text(p["label"], lx, ly, c.u * 3.3, ink_on(c.accent), align="c")


def circle(c: Cx, p: dict) -> None:
    rx, ry = c.w * .44, c.w * .44 / p["ratio"]
    rng = random.Random(7)
    path = skia.Path()
    n = 44
    for i in range(n + 5):  # a hand-drawn loop: it overshoots where it started, slightly wobbling
        a = -2.0 + i / n * 2 * math.pi
        k = 1 + .025 * math.sin(i * .7) + rng.uniform(-.006, .006) + i / n * .05
        pt = (c.w / 2 + math.cos(a) * rx * k, c.h / 2 + math.sin(a) * ry * k)
        path.lineTo(*pt) if i else path.moveTo(*pt)
    length = skia.PathMeasure(path, False).getLength()
    drawn = length * c.p(.05, .55, ease_in_out) * (1 if c.t < c.dur - .25 else max(0, (c.dur - c.t) / .25))
    c.c.drawPath(path, c.stroke(c.accent, c.u * 1.1, PathEffect=skia.DashPathEffect.Make([drawn + .01, length * 2], 0)))


def callout(c: Cx, p: dict) -> None:
    right = p["side"] == "right"
    dot = c.u * 4 if right else c.w - c.u * 4
    y = c.h / 2
    pr = c.p(.05, .35)
    size = c.u * 3.8
    tw = c.width(plain(p["label"]), size) + c.u * 4
    lx = dot + (1 if right else -1) * c.u * 12
    c.c.drawCircle(dot, y, c.u * 2.2 * (1 + .25 * math.sin(c.t * 5)), c.paint(c.accent, .3))
    c.c.drawCircle(dot, y, c.u * 1.2, c.paint(c.accent))
    c.c.drawLine(dot, y, dot + (lx - dot) * pr, y, c.stroke(c.accent, c.u * .55))
    a = c.p(.3, .25)
    x = lx if right else lx - tw
    c.c.save()
    c.c.translate(0, (1 - a) * c.u * 2)
    c.rrect(x, y - c.u * 4, tw, c.u * 8, c.u * 2, c.bg, .95 * a)
    c.text(p["label"], x + tw / 2, y, size, align="c", a=a)
    c.c.restore()


def countdown(c: Cx, p: dict) -> None:
    left = max(0.0, p["seconds"] * (1 - c.t / max(.1, c.dur)))
    n = math.ceil(left) if left > 0 else 0
    frac = left - math.floor(left) if left else 0
    c.c.drawCircle(c.w / 2, c.h / 2, c.w / 2, c.paint(c.bg, .92))
    r = c.w * .42
    rect = skia.Rect.MakeLTRB(c.w / 2 - r, c.h / 2 - r, c.w / 2 + r, c.h / 2 + r)
    c.c.drawArc(rect, -90, 360 * (left / p["seconds"]), False, c.stroke(c.accent, c.u * 1.6))
    k = 1 + .18 * max(0, frac - .75) / .25
    c.c.save()
    c.c.translate(c.w / 2, c.h / 2)
    c.c.scale(k, k)
    c.text(str(n), 0, 0, c.w * .46, font="black", align="c")
    c.c.restore()
    if p["label"]:
        c.text(p["label"], c.w / 2, c.h * .8, c.u * 2.8, font="bold", align="c", a=.8, max_w=c.w * .7)


CONFETTI = ["#FF4D6D", "#FFD43B", "#4DABF7", "#51CF66", "#FF922B", "#CC5DE8", "#FFFFFF"]


def confetti(c: Cx, p: dict) -> None:
    rng = random.Random(int(hashlib.sha256(c.el.id.encode()).hexdigest()[:8], 16))
    n = {"s": 50, "m": 110, "l": 200}[p["amount"]]
    for _ in range(n):
        x0 = rng.uniform(.05, .95) * c.w
        delay = rng.uniform(0, .5)
        vx = rng.uniform(-.12, .12) * c.w
        vy = rng.uniform(.25, .55) * c.h
        spin = rng.uniform(-500, 500)
        size = rng.uniform(.7, 1.6) * c.u
        col = rng.choice(CONFETTI)
        t = c.t - delay
        if t <= 0:
            continue
        y = -c.u * 4 + vy * .55 * t + .05 * c.h * t * t
        if y > c.h + c.u * 4:
            continue
        x = x0 + vx * t + math.sin(t * 5 + x0) * c.u * 2
        c.c.save()
        c.c.translate(x, y)
        c.c.rotate(spin * t)
        c.c.scale(1, abs(math.cos(t * 6 + x0)) * .8 + .2)
        c.rrect(-size, -size * .6, size * 2, size * 1.2, size * .2, col, min(1, (c.dur - c.t) / .4 + .001))
        c.c.restore()


def burst(c: Cx, p: dict) -> None:
    rng = random.Random(int(hashlib.sha256(c.el.id.encode()).hexdigest()[:8], 16))
    cx, cy = c.el.x * c.w, c.el.y * c.h
    for _ in range(p["count"]):
        ang = rng.uniform(0, 2 * math.pi)
        speed = rng.uniform(.25, .55) * min(c.w, c.h)
        delay = rng.uniform(0, .25)
        size = rng.uniform(4, 9) * c.u * c.el.scale
        t = c.t - delay
        if t <= 0:
            continue
        k = ease_out(t / max(.2, c.dur * .7))
        x, y = cx + math.cos(ang) * speed * k, cy + math.sin(ang) * speed * k + c.u * 16 * t * t
        c.icon(p["icon"], x, y, size, c.accent, max(0.0, min(1.0, (c.dur - c.t) / .5)))


def hud_stat(c: Cx, p: dict) -> None:
    v = p["values"]
    k = min(1.0, c.t / max(.1, c.dur)) * (len(v) - 1)
    i = min(len(v) - 2, int(k)) if len(v) > 1 else 0
    val = v[0] if len(v) == 1 else v[i] + (v[i + 1] - v[i]) * (k - i)
    label = f"{val:,.0f}{p['suffix']}"
    h = c.h
    size = h * .62
    iw = h * .9 if p["icon"] else 0
    w = c.width(label, size, "black") + h * .7 + iw
    x = (c.w - w) / 2
    c.card(x, 0, w, h, h * .32, "#0B0B0C", .88)
    c.c.drawRoundRect(skia.Rect.MakeXYWH(x, 0, w, h), h * .32, h * .32, c.stroke(c.accent, max(1.5, c.u * .3), .9))
    if p["icon"]:
        beat = 1 + .14 * max(0, math.sin(c.t * 7))
        c.icon(p["icon"], x + h * .58, h / 2, h * .6 * beat, c.accent)
    c.text(label, x + h * .3 + iw, h / 2, size, "#FFFFFF", "black")


def map_pin(c: Cx, p: dict) -> None:
    drop = c.p(0, .55, ease_bounce)
    py = c.h * .42
    c.c.save()
    c.c.translate(c.w / 2, -c.h * .6 * (1 - drop))
    c.icon("place", c.w / 2 * 0, py, c.h * .72, c.accent)
    c.c.restore()
    a = c.p(.45, .3)
    size = c.u * 3.6
    tw = max(c.width(plain(p["label"]), size), c.width(plain(p["sublabel"]), size * .72, "semibold")) + c.u * 5
    bh = c.u * (11 if p["sublabel"] else 8)
    x, y = (c.w - tw) / 2, c.h * .72
    c.c.save()
    c.c.translate(0, (1 - a) * c.u * 2)
    c.card(x, y, tw, bh, c.u * 2.2, a=.95 * a)
    c.text(p["label"], c.w / 2, y + c.u * (3.8 if p["sublabel"] else 4), size, align="c", a=a)
    if p["sublabel"]:
        c.text(p["sublabel"], c.w / 2, y + c.u * 7.6, size * .72, font="semibold", align="c", a=a * .75)
    c.c.restore()


def quote(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    c.text("“", c.u * 4, c.u * 8, c.u * 20, c.accent, "serif")
    size = c.u * 5.2
    lines = c.wrap(p["text"], size, c.w - c.u * 12, "serif")[:5]
    while len(lines) * size * 1.26 > c.h - c.u * 22 and size > c.u * 3:
        size *= .93
        lines = c.wrap(p["text"], size, c.w - c.u * 12, "serif")[:5]
    y = c.u * 15
    for i, ln in enumerate(lines):
        c.text(ln, c.u * 6, y + i * size * 1.26, size, font="serif", a=c.p(.15 + i * .12, .35))
    if p["author"]:
        c.text(f"— {p['author']}", c.u * 6, c.h - c.u * 5.5, c.u * 3.1, c.accent, "bold", a=c.p(.6, .3))


def title_reveal(c: Cx, p: dict) -> None:
    font = {"montserrat": "black", "anton": "anton", "bebas": "bebas", "serif": "serif", "marker": "marker"}[p["font"]]
    words: list[tuple[str, bool]] = []
    acc = False
    for part in re.split(r"(\*)", p["text"]):
        if part == "*":
            acc = not acc
        else:
            words += [(w, acc) for w in part.split()]
    size = c.h * .36
    gap = size * .24
    while True:  # wrap into at most 3 lines at the largest size
        lines: list[list] = [[]]
        for w, a in words:
            line_w = sum(c.width(x[0], size, font) + gap for x in lines[-1]) + c.width(w, size, font)
            if lines[-1] and line_w > c.w:
                lines.append([])
            lines[-1].append((w, a))
        if (len(lines) <= 3 and len(lines) * size * 1.08 <= c.h - c.u * 8
                and all(sum(c.width(x[0], size, font) + gap for x in ln) - gap <= c.w for ln in lines)) or size < c.u * 4:
            break
        size *= .93
    y = (c.h - len(lines) * size * 1.08) / 2 + size * .54
    if p["kicker"]:
        c.text(p["kicker"].upper(), c.w / 2, y - size * .78, c.u * 3, c.accent, "bold", "c", c.p(0, .3))
    k = 0
    for ln in lines:
        lw = sum(c.width(w, size, font) + gap for w, _ in ln) - gap
        x = (c.w - lw) / 2
        for w, a in ln:
            pr = c.p(k * .09, .3, ease_back)
            k += 1
            ww = c.width(w, size, font)
            if pr > 0:
                c.c.save()
                c.c.translate(x + ww / 2, y)
                c.c.scale(pr, pr)
                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1), (1, 1)):
                    c.text(w, dx * c.u * .55, dy * c.u * .55, size, "#000000", font, "c", .7)
                c.text(w, 0, 0, size, c.accent if a else c.ink, font, "c")
                c.c.restore()
            x += ww + gap
        y += size * 1.08


def lower_third(c: Cx, p: dict) -> None:
    pr = c.p(0, .4)
    w = c.w * pr
    c.c.save()
    c.c.clipRect(skia.Rect.MakeXYWH(0, -c.u * 2, w + c.u, c.h + c.u * 4))
    c.card(0, 0, c.w, c.h, c.u * 1.6)
    c.rrect(0, 0, c.u * 1.3, c.h, 0, c.accent)
    c.text(p["name"], c.u * 4, c.h * (.34 if p["role"] else .5), c.u * 4.2, max_w=c.w - c.u * 7)
    if p["role"]:
        c.text(p["role"], c.u * 4, c.h * .7, c.u * 2.9, c.accent, "semibold", max_w=c.w - c.u * 7)
    c.c.restore()


def ticker(c: Cx, p: dict) -> None:
    bh = c.u * 7.5
    y = c.h * c.el.y - bh / 2
    c.rrect(0, y, c.w, bh, 0, c.bg, .95)
    lab = c.width(p["label"].upper(), c.u * 3, "black") + c.u * 4 if p["label"] else 0
    text = f"{plain(p['text'])}     •     "
    tw = c.width(text, c.u * 3.4, "bold")
    c.c.save()
    c.c.clipRect(skia.Rect.MakeXYWH(lab, y, c.w - lab, bh))
    x = lab + c.w * .6 - (c.t * c.u * 16)
    while x < -tw:
        x += tw
    while x < c.w:
        c.text(text, x, y + bh / 2, c.u * 3.4, font="bold")
        x += tw
    c.c.restore()
    if lab:
        c.rrect(0, y, lab, bh, 0, c.accent)
        c.text(p["label"].upper(), lab / 2, y + bh / 2, c.u * 3, ink_on(c.accent), "black", "c")


def scoreboard(c: Cx, p: dict) -> None:
    c.card(0, 0, c.w, c.h)
    mid = c.w / 2
    bw = c.u * 15
    c.rrect(mid - bw / 2, 0, bw, c.h, c.u * 1.5, c.accent)
    pr = c.p(.2, .8)
    c.text(f"{round(p['left_score'] * pr)} : {round(p['right_score'] * pr)}", mid, c.h / 2, c.h * .42, ink_on(c.accent), "black", "c",
           max_w=bw * .92)
    side = mid - bw / 2 - c.u * 3
    c.text(p["left"], side, c.h / 2, c.u * 3.6, align="r", max_w=side - c.u * 2)
    c.text(p["right"], mid + bw / 2 + c.u * 3, c.h / 2, c.u * 3.6, max_w=side - c.u * 2)


def censor(c: Cx, p: dict) -> None:
    c.rrect(0, 0, c.w, c.h, c.u * .6, "#000000", 1)
    if p["label"]:
        c.text(p["label"].upper(), c.w / 2, c.h / 2, min(c.h * .5, c.u * 4), "#FFFFFF", "black", "c", max_w=c.w * .9)


def story_bar(c: Cx, p: dict) -> None:
    h = c.u * 1.1
    y = c.u * 1.2 if p["edge"] == "top" else c.h - c.u * 2.3
    c.rrect(c.u * 2, y, c.w - c.u * 4, h, h / 2, "#FFFFFF", .28)
    c.rrect(c.u * 2, y, (c.w - c.u * 4) * min(1, c.t / max(.1, c.dur)), h, h / 2, c.accent)


def _track(layer: dict, t: float) -> dict:
    """The layer's animated values at time t: straight between keys, shaped by its ease."""
    state = {"x": layer["x"], "y": layer["y"], "scale": 1.0, "rotate": 0.0, "opacity": layer["opacity"], "trim": 1.0}
    keys = sorted(layer["keys"], key=lambda k: k["t"])
    fn = EASE[layer["ease"]]
    for name in state:
        ks = [k for k in keys if k.get(name) is not None]
        if not ks:
            continue
        if t <= ks[0]["t"]:
            state[name] = ks[0][name]
        elif t >= ks[-1]["t"]:
            state[name] = ks[-1][name]
        else:
            for a, b in zip(ks, ks[1:]):
                if a["t"] <= t <= b["t"]:
                    state[name] = a[name] + (b[name] - a[name]) * fn((t - a["t"]) / max(1e-3, b["t"] - a["t"]))
                    break
    return state


def _smooth_path(pts: list[tuple[float, float]]) -> skia.Path:
    """A curve through every point (Catmull-Rom); points that end where they start make a closed loop with no corner."""
    closed = len(pts) > 3 and pts[0] == pts[-1]
    n = len(pts)

    def at(i: int) -> tuple[float, float]:
        return pts[(i % (n - 1)) if closed else min(max(i, 0), n - 1)]

    path = skia.Path()
    path.moveTo(*pts[0])
    for i in range(n - 1):
        (ax, ay), (bx, by), (cx, cy), (dx, dy) = at(i - 1), at(i), at(i + 1), at(i + 2)
        path.cubicTo(bx + (cx - ax) / 6, by + (cy - ay) / 6, cx - (dx - bx) / 6, cy - (dy - by) / 6, cx, cy)
    return path


def custom(c: Cx, p: dict) -> None:
    fx, fy = c.w / 100, c.h / 100
    for ly in p["layers"]:
        s = _track(ly, c.t)
        if s["opacity"] <= 0:
            continue
        x, y = s["x"] * fx, s["y"] * fy
        w, h = ly["w"] * fx, ly["h"] * fy
        a = s["opacity"]
        c.c.save()
        c.c.translate(x, y)
        c.c.rotate(s["rotate"])
        c.c.scale(s["scale"], s["scale"])
        fill = ly["fill"]
        mask = skia.MaskFilter.MakeBlur(skia.kNormal_BlurStyle, ly["glow"] * c.u * .2) if ly["glow"] else None

        def paint() -> skia.Paint:
            pt = skia.Paint(AntiAlias=True, Color=rgba(fill or c.ink, a))
            if ly["fill2"]:
                pt.setShader(skia.GradientShader.MakeLinear(points=[(0, -h / 2), (0, h / 2)],
                                                            colors=[rgba(fill or c.ink, a), rgba(ly["fill2"], a)]))
            return pt

        stroke = (c.stroke(ly["stroke"], ly["stroke_width"] * c.u * .2, a) if ly["stroke"] and ly["stroke_width"] else None)
        if ly["shape"] == "rect":
            r = skia.Rect.MakeXYWH(-w / 2, -h / 2, w, h)
            rad = min(w, h) / 2 * ly["radius"] / 100
            if ly["glow"]:
                c.c.drawRoundRect(r, rad, rad, skia.Paint(AntiAlias=True, Color=rgba(fill or c.accent, a * .6), MaskFilter=mask))
            if fill:
                c.c.drawRoundRect(r, rad, rad, paint())
            if stroke:
                c.c.drawRoundRect(r, rad, rad, stroke)
        elif ly["shape"] == "circle":
            oval = skia.Rect.MakeXYWH(-w / 2, -h / 2, w, h)
            if ly["glow"]:
                c.c.drawOval(oval, skia.Paint(AntiAlias=True, Color=rgba(fill or c.accent, a * .6), MaskFilter=mask))
            if fill:
                c.c.drawOval(oval, paint())
            if stroke:
                c.c.drawOval(oval, stroke)
        elif ly["shape"] in ("line", "path"):
            pts = [((px - s["x"]) * fx, (py - s["y"]) * fy) for px, py in ly["points"]] or [(-w / 2, 0), (w / 2, 0)]
            path = _smooth_path(pts) if ly["smooth"] else skia.Path()
            if not ly["smooth"]:
                path.moveTo(*pts[0])
                for pt in pts[1:]:
                    path.lineTo(*pt)
            if ly["shape"] == "path" and fill:
                c.c.drawPath(path, paint())
            length = skia.PathMeasure(path, False).getLength()
            trim = skia.DashPathEffect.Make([length * s["trim"] + .01, length * 2], 0)
            col = ly["stroke"] or fill or c.accent
            width = max(.5, ly["stroke_width"]) * c.u * .2
            if ly["glow"]:
                c.c.drawPath(path, c.stroke(col, width * 2, a * .5, PathEffect=trim, MaskFilter=mask))
            c.c.drawPath(path, c.stroke(col, width, a, PathEffect=trim))
        elif ly["shape"] == "text":
            font = {"montserrat": "extrabold", "anton": "anton", "bebas": "bebas", "serif": "serif", "marker": "marker"}[ly["font"]]
            c.text(ly["text"], 0, 0, ly["size"] * c.u, fill or c.ink, font, "c", a)
        elif ly["shape"] == "icon" and ly["icon"]:
            c.icon(ly["icon"], 0, 0, ly["size"] * c.u, fill or c.ink, a)
        c.c.restore()


DRAW = {"line_chart": line_chart, "bar_chart": bar_chart, "donut": donut, "counter": counter, "progress_bar": progress_bar,
        "gauge": gauge, "stat_card": stat_card, "comparison": comparison, "tier_list": tier_list, "ranked": ranked,
        "checklist": checklist, "steps": steps, "timeline": timeline, "profile_card": profile_card, "subscribe": subscribe,
        "notification": notification, "chat_bubble": chat_bubble, "comment": comment, "poll": poll, "rating": rating,
        "price_tag": price_tag, "arrow": arrow, "circle": circle, "callout": callout, "countdown": countdown,
        "confetti": confetti, "burst": burst, "hud_stat": hud_stat, "map_pin": map_pin, "quote": quote,
        "title_reveal": title_reveal, "lower_third": lower_third, "ticker": ticker, "scoreboard": scoreboard,
        "censor": censor, "story_bar": story_bar, "custom": custom}


# ------------------------------------------------------------------ placing and rendering

@dataclass
class Box:
    x: float  # top-left in the frame
    y: float
    w: float
    h: float


def element_size(el: Element, W: int, H: int) -> tuple[float, float]:
    """The graphic's width and height in pixels, shrunk to fit the frame."""
    if el.kind in FULL_FRAME:
        return float(W), float(H)
    u = min(W, H) / 100
    if el.kind == "censor":
        return el.props["width"] / 100 * W, el.props["height"] / 100 * H
    bw, bh = SIZES[el.kind]
    if el.kind == "custom":
        bw, bh = 60, 60 / el.props.get("aspect", 1.0)
    if el.kind == "chat_bubble":
        bh = min(70, 10 + 13 * len(el.props.get("messages", [])))
    if el.kind == "arrow" and el.props.get("label"):
        bw = bh = 46  # room for the label behind the tail
    w, h = bw * u * el.scale, bh * u * el.scale
    k = min(1.0, W * .96 / w, H * .9 / h)
    return w * k, h * k


def element_box(el: Element, W: int, H: int) -> Box:
    w, h = element_size(el, W, H)
    if el.kind in FULL_FRAME:
        return Box(0, 0, w, h)
    x, y = el.x * W - w / 2, el.y * H - h / 2
    if el.kind not in ("arrow", "circle", "censor", "custom", "hud_stat", "callout"):  # those point at things: free
        x = min(max(x, W * .02), W - w - W * .02)
        y = min(max(y, H * .04), H - h - H * .06)
    return Box(x, y, w, h)


MARGIN = 0.05  # room around the box for shadows and overshoot, share of the short side


def draw_element(canvas: skia.Canvas, el: Element, t: float, dur: float, w: float, h: float, u: float) -> None:
    """One frame of the element into a canvas whose origin is the box's top-left."""
    cx = Cx(canvas, w, h, u, t, dur, el)
    if el.kind in NO_GROUP_ANIM:
        DRAW[el.kind](cx, el.props)
        return
    pop = ease_back(t / .32)
    out = max(0.0, min(1.0, (dur - t) / .22))
    a = min(1.0, t / .1) * out
    k = (.72 + .28 * pop) * (.94 + .06 * out)
    canvas.save()
    canvas.translate(w / 2, h / 2)
    canvas.scale(k, k)
    canvas.translate(-w / 2, -h / 2)
    canvas.saveLayerAlpha(None, int(255 * a))
    DRAW[el.kind](cx, el.props)
    canvas.restore()
    canvas.restore()


def _pixels(surface) -> np.ndarray:
    """BGRA, premultiplied like the overlay expects (the default is straight alpha, which paints every faint glow solid)."""
    return surface.toarray(colorType=skia.kBGRA_8888_ColorType, alphaType=skia.kPremul_AlphaType)


def frame_rgba(el: Element, t: float, W: int, H: int) -> tuple[np.ndarray, Box]:
    """One frame of the element as a premultiplied BGRA array, with where its top-left goes."""
    box = element_box(el, W, H)
    u = min(W, H) / 100
    m = 0 if el.kind in FULL_FRAME else int(min(W, H) * MARGIN)
    sw, sh = int(math.ceil(box.w)) + 2 * m, int(math.ceil(box.h)) + 2 * m
    sw, sh = sw + sw % 2, sh + sh % 2
    surface = skia.Surface(sw, sh)
    with surface as canvas:
        canvas.clear(0)
        canvas.translate(m, m)
        draw_element(canvas, el, t, el.duration, box.w, box.h, u)
    return _pixels(surface), Box(box.x - m, box.y - m, sw, sh)


def render_element(el: Element, W: int, H: int, fps: int, out: Path,
                   path: list[tuple[float, float, float, float] | None] | None = None) -> Box:
    """Write the element as transparent video. Returns where it goes in the frame. `path` (an element riding on a
    person: time, head x, head top y, head height) makes the video full-frame, with the graphic moving inside it."""
    box = element_box(el, W, H)
    u = min(W, H) / 100
    frames = max(1, int(math.ceil(el.duration * fps)))
    m = 0 if el.kind in FULL_FRAME else int(min(W, H) * MARGIN)
    if path:
        sw, sh = W, H
        out_box = Box(0, 0, W, H)
    else:
        sw, sh = int(math.ceil(box.w)) + 2 * m, int(math.ceil(box.h)) + 2 * m
        sw, sh = sw + sw % 2, sh + sh % 2
        out_box = Box(box.x - m, box.y - m, sw, sh)
    proc = subprocess.Popen(
        [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s",
         f"{sw}x{sh}", "-r", str(fps), "-i", "-", "-c:v", "qtrle", "-pix_fmt", "argb", str(out)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    surface = skia.Surface(sw, sh)
    try:
        for i in range(frames):
            t = i / fps
            with surface as canvas:
                canvas.resetMatrix()  # the canvas keeps its transform between frames
                canvas.clear(0)
                if path:
                    p = path[min(len(path) - 1, int(t / max(.01, el.duration) * len(path)))]
                    if p is None:
                        proc.stdin.write(_pixels(surface).tobytes())  # type: ignore
                        continue
                    canvas.translate(p[1] - box.w / 2, max(4.0, p[2] - box.h - u * 2))
                else:
                    canvas.translate(m, m)
                draw_element(canvas, el, t, el.duration, box.w, box.h, u)
            proc.stdin.write(_pixels(surface).tobytes())  # type: ignore[union-attr]
    finally:
        err = proc.communicate()[1] if proc.stdin and not proc.stdin.closed else b""
    if proc.returncode != 0:
        raise RuntimeError(f"couldn't render element {el.kind}: {err.decode(errors='replace')[:200]}")
    return out_box


def rounded_mask(w: int, h: int, radius: float, path: Path) -> None:
    """A white rounded rectangle on black, for cutting picture-in-picture corners."""
    s = skia.Surface(w, h)
    with s as canvas:
        canvas.clear(skia.ColorBLACK)
        canvas.drawRoundRect(skia.Rect.MakeWH(w, h), radius, radius, skia.Paint(AntiAlias=True, Color=skia.ColorWHITE))
    s.makeImageSnapshot().save(str(path), skia.kPNG)
