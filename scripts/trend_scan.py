"""Measure how videos are edited, the same way the app studies a reference upload (media/reference.py).

    .venv/bin/python scripts/trend_scan.py clip1.mp4 clip2.mp4 ...

Prints each video's style numbers and their medians, to compare with the recipes in backend/app/plan/trends.py. Only run
it on videos you may download; nothing of them goes into the app, only the numbers a person copies into a recipe.
"""
from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.media.reference import analyze_style  # noqa: E402

FIELDS = ("cuts_per_min", "median_shot", "first_cut", "open_cuts_5s", "text_cover", "caption_y", "caption_changes_per_s",
          "text_boxed", "flashes", "zoom_moves", "saturation", "warmth")


def main(paths: list[str]) -> int:
    if not paths:
        print(__doc__)
        return 2
    rows = []
    for p in paths:
        dna = analyze_style(Path(p)).public()
        rows.append(dna)
        print(Path(p).name, json.dumps({k: dna[k] for k in FIELDS}))
    if len(rows) > 1:
        mid = {k: round(statistics.median(v), 3) for k in FIELDS if (v := [r[k] for r in rows if r[k] is not None])}
        print("median", json.dumps(mid))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
