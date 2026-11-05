"""The bundled sound-effect library (assets/sfx, made by scripts/make_sfx.py)."""
from __future__ import annotations

import functools
import json
from pathlib import Path

from .config import ROOT

SFX_DIR = ROOT / "assets" / "sfx"


@functools.cache
def load() -> dict[str, dict]:
    try:
        return {s["id"]: s for s in json.loads((SFX_DIR / "manifest.json").read_text())}
    except (OSError, ValueError):
        return {}


def path_for(sound: str) -> Path | None:
    s = load().get(sound)
    return SFX_DIR / s["file"] if s else None
