"""Glyph widths of the bundled text fonts and the icon names of the icon font (assets/fonts) as JSON, so the renderer can wrap and size on-screen text exactly
without a font library at runtime. Run after adding or changing a font:

    .venv/bin/pip install fonttools && .venv/bin/python scripts/font_metrics.py
"""
from __future__ import annotations

import json
from pathlib import Path

from fontTools.ttLib import TTFont

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
CHARS = [chr(c) for c in range(0x20, 0x250)] + list("‘’“”–—…€£•✓→")


def main() -> None:
    out = {}
    display = {"Anton-Regular": "Anton", "BebasNeue-Regular": "Bebas", "DMSerifDisplay-Regular": "DMSerif",
               "PermanentMarker-Regular": "Marker"}
    for path in [*sorted(FONTS.glob("Montserrat-*.ttf")), *(FONTS / f"{n}.ttf" for n in display)]:
        f = TTFont(path)
        upm = f["head"].unitsPerEm
        cmap, hmtx = f.getBestCmap(), f["hmtx"]
        widths = {ch: round(hmtx[cmap[ord(ch)]][0] / upm, 4) for ch in CHARS if ord(ch) in cmap}
        out[display.get(path.stem) or path.stem.split("-", 1)[1]] = widths  # "Montserrat-ExtraBold" -> "ExtraBold"
    (FONTS / "metrics.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(out)} fonts, {sum(len(w) for w in out.values())} glyphs -> {FONTS / 'metrics.json'}")
    # icon names -> codepoints, only those the bundled Material Icons font really contains
    font = TTFont(FONTS / "MaterialIcons-Regular.ttf")
    have = set(font.getBestCmap())
    icons = {}
    for line in (FONTS / "MaterialIcons-Regular.codepoints").read_text().splitlines():
        name, _, cp = line.partition(" ")
        if cp and int(cp, 16) in have:
            icons[name] = int(cp, 16)
    (FONTS / "icons.json").write_text(json.dumps(icons, separators=(",", ":"), sort_keys=True))
    print(f"{len(icons)} icons -> {FONTS / 'icons.json'}")
    sekt_icons(font)


def sekt_icons(font: TTFont) -> None:
    """A copy of Material Icons ("SEKT Icons") with every glyph moved down 0.15 em, so an icon sits centred on
    Montserrat's capitals instead of floating above them (ASS has no per-glyph baseline shift)."""
    from fontTools.pens.transformPen import TransformPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    upm = font["head"].unitsPerEm
    dy = -round(0.15 * upm)
    glyf, gs = font["glyf"], font.getGlyphSet()
    for name in font.getGlyphOrder():
        if glyf[name].isComposite():
            continue
        pen = TTGlyphPen(gs)
        gs[name].draw(TransformPen(pen, (1, 0, 0, 1, 0, dy)))
        glyf[name] = pen.glyph()
    font["hhea"].ascent, font["hhea"].descent = round(0.968 * upm), -round(0.251 * upm)  # Montserrat's
    os2 = font["OS/2"]
    os2.sTypoAscender, os2.sTypoDescender = font["hhea"].ascent, font["hhea"].descent
    os2.usWinAscent, os2.usWinDescent = font["hhea"].ascent, -font["hhea"].descent
    for rec in font["name"].names:  # a new family name: modified copies must not reuse the original's (Apache-2.0 s4)
        if rec.nameID in (1, 3, 4, 6, 16):
            rec.string = {1: "SEKT Icons", 3: "SEKT Icons Regular", 4: "SEKT Icons", 6: "SEKTIcons-Regular",
                          16: "SEKT Icons"}[rec.nameID]
    font.save(FONTS / "SEKTIcons-Regular.ttf")
    print(f"SEKT Icons (Material Icons, moved {dy} units) -> {FONTS / 'SEKTIcons-Regular.ttf'}")


if __name__ == "__main__":
    main()
