"""Glyph widths of the bundled fonts (assets/fonts) as JSON, so the renderer can wrap and size on-screen text exactly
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
    for path in sorted(FONTS.glob("*.ttf")):
        f = TTFont(path)
        upm = f["head"].unitsPerEm
        cmap, hmtx = f.getBestCmap(), f["hmtx"]
        widths = {ch: round(hmtx[cmap[ord(ch)]][0] / upm, 4) for ch in CHARS if ord(ch) in cmap}
        out[path.stem.split("-", 1)[1]] = widths  # "Montserrat-ExtraBold" -> "ExtraBold"
    (FONTS / "metrics.json").write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    print(f"{len(out)} fonts, {sum(len(w) for w in out.values())} glyphs -> {FONTS / 'metrics.json'}")


if __name__ == "__main__":
    main()
