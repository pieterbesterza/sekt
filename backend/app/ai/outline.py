"""Story-first planning: a 3-6 beat outline (hook, middle, call to action) the user edits before the cut is built.

An outline and the build that follows count as one AI edit: the credit is taken when the outline arrives, and the
build of that outline is free (api/editor.py)."""
from __future__ import annotations

import re
from typing import Any

from ..plan.footage import FootageIndex
from . import guard

BEATS = ("hook", "middle", "cta")
MAX_BEATS = 6
MAX_SHOTS = 4

PROMO_WORDS = re.compile(r"\b(promo|promotion|promote|advert|advertisement|ad|ads|commercial|product|launch|sale|sales|"
                         r"offer|discount|brand|business|shop|store|menu|service|services|book now|sign up|buy)\b", re.I)


def clean_beats(raw: Any, index: FootageIndex, least: int = 3) -> list[dict]:
    """Checked beats, or ValueError saying what's wrong. Shots must be this project's clips, inside the clip."""
    if not isinstance(raw, list) or not (least <= len(raw) <= MAX_BEATS):
        raise ValueError(f"outline needs {least}-{MAX_BEATS} beats")
    out = []
    for i, b in enumerate(raw):
        if not isinstance(b, dict):
            raise ValueError(f"beat {i + 1} must be an object")
        kind = str(b.get("beat") or "middle").lower()
        if kind not in BEATS:
            raise ValueError(f"beat {i + 1}: beat must be one of {', '.join(BEATS)}")
        text = guard.clean(b.get("text"), 160)
        if not text:
            raise ValueError(f"beat {i + 1} needs text")
        shots = []
        for sh in (b.get("shots") or [])[:MAX_SHOTS]:
            if not isinstance(sh, dict) or str(sh.get("asset_id")) not in index.assets:
                raise ValueError(f"beat {i + 1}: shots must name this project's clips (asset_id, start, end)")
            a = index.assets[str(sh["asset_id"])]
            try:
                s, e = float(sh.get("start") or 0), float(sh.get("end") or a.duration)
            except (TypeError, ValueError) as err:
                raise ValueError(f"beat {i + 1}: shot times must be numbers") from err
            s, e = max(0.0, min(s, a.duration)), max(0.0, min(e, a.duration))
            if e - s < 0.2:
                raise ValueError(f"beat {i + 1}: a shot must run at least 0.2 s inside its clip")
            shots.append({"asset_id": a.asset_id, "start": round(s, 2), "end": round(e, 2)})
        beat = {"beat": kind, "text": text, "shots": shots}
        quote = guard.clean(b.get("quote"), 240)
        if quote:
            beat["quote"] = quote
        out.append(beat)
    return out


def speech_share(index: FootageIndex) -> float:
    """How much of the video footage has someone talking (0-1)."""
    vids = [a for a in index.assets.values() if a.kind == "video"]
    total = sum(a.duration for a in vids)
    talk = sum(min(a.duration, sum(w.e - w.s for w in a.words)) for a in vids)
    return talk / total if total > 0 else 0.0


def wanted(explicit: bool | None, *, first_ai_edit: bool, index: FootageIndex, style: str | None, message: str) -> bool:
    """Outline first? The user's toggle wins; otherwise yes on the first AI edit of a talking-head or promo project."""
    if explicit is not None:
        return explicit
    if not first_ai_edit:
        return False
    talking = speech_share(index) >= 0.35 or style in ("talking", "tutorial")
    promo = style in ("ugc", "product") or bool(PROMO_WORDS.search(message or ""))
    return talking or promo
