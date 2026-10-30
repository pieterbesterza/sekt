"""One-click edit styles (UGC, talking head, lifestyle, ...). Each style is a recipe of ordinary edit operations, so it
works without the AI, lands as a normal version (undo, refine by chat) and the AI can use it as a starting point.

Shared rules from short-form research (see RESEARCH.md): get to the point in the first second (fillers, pauses and slow
openings cut), captions readable with the sound off, cuts on the beat for montages.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .footage import FootageIndex


@dataclass(frozen=True)
class Style:
    id: str
    name: str
    blurb: str
    best_for: str
    aspect: str
    speech: bool  # built around people talking (keeps the words) rather than a montage of the best shots
    recipe: Callable[[str, bool], list[dict]]  # (project title, footage has speech) -> ops


def _title(name: str) -> str:
    t = (name or "").strip()
    return t[:60] if t and t.lower() not in ("untitled", "new project", "my project") else ""


def _speech_cleanup(min_pause: float = 0.5) -> list[dict]:
    return [{"op": "remove_fillers"}, {"op": "remove_silences", "min_pause": min_pause},
            {"op": "audio", "normalize": True, "voice_boost": True}]


def _ugc(name: str, speech: bool) -> list[dict]:
    ops = [{"op": "reframe", "aspect": "9:16", "mode": "subject"}]
    ops += _speech_cleanup(0.35) if speech else [{"op": "assemble", "target_seconds": 25, "pace": "fast"}]
    return ops + [
        {"op": "captions", "enabled": speech, "style": "karaoke", "size": "l", "position": "middle", "uppercase": True},
        {"op": "transition", "type": "cut"}, {"op": "color", "preset": "natural"},
        {"op": "music", "mood": "upbeat", "volume": 0.12 if speech else 0.6, "duck": True, "beat_sync": not speech},
        {"op": "punch_in", "enabled": speech}]


def _talking(name: str, speech: bool) -> list[dict]:
    body = _speech_cleanup(0.45) if speech else [{"op": "assemble", "target_seconds": 30, "pace": "medium"}]
    return [{"op": "reframe", "aspect": "9:16", "mode": "subject"}, *body,
            {"op": "captions", "enabled": True, "style": "bold", "size": "l", "position": "middle"},
            {"op": "transition", "type": "cut"}, {"op": "color", "preset": "natural"}, {"op": "music", "track": "none"},
            {"op": "punch_in", "enabled": speech}]


def _tutorial(name: str, speech: bool) -> list[dict]:
    body = _speech_cleanup(0.7) if speech else [
        {"op": "assemble", "target_seconds": 60, "strategy": "chronological", "pace": "slow"}]
    ops = [{"op": "reframe", "aspect": "16:9", "mode": "fit"}, *body,
           {"op": "captions", "enabled": True, "style": "clean", "size": "m", "position": "bottom"},
           {"op": "transition", "type": "cut"}, {"op": "color", "preset": "natural"},
           {"op": "music", "mood": "chill", "volume": 0.08, "duck": True}]
    if _title(name):
        ops.append({"op": "add_text", "kind": "title", "text": _title(name), "duration": 2.5})
    return ops


def _vlog(name: str, speech: bool) -> list[dict]:
    ops = [{"op": "reframe", "aspect": "9:16", "mode": "subject"},
           {"op": "assemble", "target_seconds": 45, "strategy": "chronological", "pace": "fast"}]
    if speech:
        ops += [{"op": "remove_fillers"}, {"op": "remove_silences", "min_pause": 0.5}]
    ops += [{"op": "captions", "enabled": speech, "style": "clean", "size": "m", "position": "bottom"},
            {"op": "transition", "type": "cut"}, {"op": "color", "preset": "warm"},
            {"op": "music", "mood": "upbeat", "volume": 0.2 if speech else 0.6, "duck": True, "beat_sync": True}]
    if _title(name):
        ops.append({"op": "add_text", "kind": "title", "text": _title(name), "duration": 2.0})
    return ops


def _lifestyle(name: str, speech: bool) -> list[dict]:
    return [{"op": "reframe", "aspect": "9:16", "mode": "subject"},
            {"op": "assemble", "target_seconds": 20, "strategy": "best", "pace": "medium"},
            {"op": "captions", "enabled": False}, {"op": "transition", "type": "crossfade", "duration": 0.4},
            {"op": "color", "preset": "golden"}, {"op": "stabilize"},
            {"op": "music", "mood": "chill", "volume": 0.7, "beat_sync": True}]


def _product(name: str, speech: bool) -> list[dict]:
    ops = [{"op": "reframe", "aspect": "4:5", "mode": "subject"},
           {"op": "assemble", "target_seconds": 15, "strategy": "best", "pace": "fast"},
           {"op": "captions", "enabled": speech, "style": "boxed", "size": "m", "position": "bottom"},
           {"op": "transition", "type": "zoom", "duration": 0.3}, {"op": "color", "preset": "punchy"},
           {"op": "music", "mood": "energetic", "volume": 0.7, "duck": True, "beat_sync": True}]
    if _title(name):
        ops.append({"op": "add_text", "kind": "end_card", "text": _title(name), "at": "end", "duration": 2.0})
    return ops


def _cinematic(name: str, speech: bool) -> list[dict]:
    ops = [{"op": "reframe", "aspect": "16:9", "mode": "subject"},
           {"op": "assemble", "target_seconds": 45, "strategy": "best", "pace": "slow"},
           {"op": "captions", "enabled": False}, {"op": "transition", "type": "dip_black", "duration": 0.6},
           {"op": "color", "preset": "film"}, {"op": "stabilize"},
           {"op": "music", "mood": "cinematic", "volume": 0.8, "beat_sync": True}]
    if _title(name):
        ops.append({"op": "add_text", "kind": "title", "text": _title(name), "duration": 3.0})
    return ops


def _highlights(name: str, speech: bool) -> list[dict]:
    ops = [{"op": "reframe", "aspect": "16:9", "mode": "subject"},
           {"op": "assemble", "target_seconds": 40, "strategy": "best", "pace": "fast"},
           {"op": "captions", "enabled": False}, {"op": "transition", "type": "cut"},
           {"op": "color", "preset": "punchy"}, {"op": "music", "mood": "energetic", "volume": 0.8, "beat_sync": True}]
    if _title(name):
        ops.append({"op": "add_text", "kind": "title", "text": _title(name), "duration": 2.5})
    return ops


def _property(name: str, speech: bool) -> list[dict]:
    ops = [{"op": "reframe", "aspect": "16:9", "mode": "fit"},
           {"op": "assemble", "target_seconds": 60, "strategy": "chronological", "pace": "slow"},
           {"op": "captions", "enabled": speech, "style": "clean", "size": "m", "position": "bottom"},
           {"op": "transition", "type": "crossfade", "duration": 0.6}, {"op": "color", "preset": "natural"},
           {"op": "stabilize"}, {"op": "music", "mood": "calm", "volume": 0.5, "duck": True}]
    if _title(name):
        ops.append({"op": "add_text", "kind": "title", "text": _title(name), "duration": 3.0})
    return ops


STYLES: dict[str, Style] = {s.id: s for s in [
    Style("ugc", "UGC / Ad", "Authentic, fast and to the point, like a creator talking to camera.",
          "Product reviews, testimonials, TikTok and Reels ads", "9:16", True, _ugc),
    Style("talking", "Talking head", "Tight cuts, no ums or pauses, big captions you can read on mute.",
          "Podcasts clips, advice, commentary, Shorts", "9:16", True, _talking),
    Style("tutorial", "Tutorial / How-to", "Clear and steady, with clean captions and a title.",
          "How-tos, explainers, courses, YouTube", "16:9", True, _tutorial),
    Style("vlog", "Vlog / Day in the life", "Your day in order, quick cuts, warm colour, upbeat music.",
          "Day-in-the-life, behind the scenes, travel diaries", "9:16", False, _vlog),
    Style("lifestyle", "Lifestyle / Aesthetic", "Your best shots, soft crossfades, golden colour, chill music.",
          "Lifestyle, fashion, food, wellness", "9:16", False, _lifestyle),
    Style("product", "Product promo", "15 seconds of your best shots, punchy colour, cut to the beat.",
          "Product launches, e-commerce, Instagram feed", "4:5", False, _product),
    Style("cinematic", "Cinematic / Travel", "Slow, wide and filmic, with a title and cinematic music.",
          "Travel films, weddings, brand stories", "16:9", False, _cinematic),
    Style("highlights", "Event highlights", "The best moments of the day, fast and on the beat.",
          "Events, sports, parties, conferences", "16:9", False, _highlights),
    Style("property", "Property tour", "A steady walkthrough in order, gentle crossfades and calm music.",
          "Real estate, Airbnb, venues", "16:9", False, _property),
]}


def has_speech(index: FootageIndex) -> bool:
    videos = [a for a in index.assets.values() if a.kind == "video"]
    words = sum(len(a.words) for a in videos)
    return words >= 25 or any(a.speech_ratio >= 0.4 and len(a.words) >= 8 for a in videos)


def style_ops(style_id: str, project_name: str, index: FootageIndex) -> list[dict]:
    return STYLES[style_id].recipe(project_name, has_speech(index))


def public_styles() -> list[dict]:
    return [{"id": s.id, "name": s.name, "blurb": s.blurb, "best_for": s.best_for, "aspect": s.aspect}
            for s in STYLES.values()]
