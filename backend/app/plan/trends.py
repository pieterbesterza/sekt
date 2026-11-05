"""Trend recipes: how the most-watched short videos are actually edited, measured rather than guessed.

Sampled 2026-11-04: the top Shorts of six heavily edited channels (18 videos, 8M-300M views for the big ones), run
through media/reference.py and looked at frame by frame. scripts/trend_scan.py repeats the measurement. Recipes carry the
*style* (pace, caption look, graphics vocabulary, sound), never anyone's name, content or assets.

Each recipe works on any footage: `ops` dress the current cut; `playbook` tells the AI how to use the style well.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .footage import FootageIndex


@dataclass(frozen=True)
class Trend:
    id: str
    name: str
    blurb: str
    measured: str  # the evidence behind it
    playbook: str  # how an editor applies it; loaded by the AI when it uses this trend
    ops: tuple[dict, ...] = field(default_factory=tuple)
    speech_only: bool = False


def _cap(style: str, **kw) -> dict:
    return {"op": "captions", "enabled": True, "style": style, **kw}


TRENDS: dict[str, Trend] = {t.id: t for t in [
    Trend("explainer", "Fast explainer", "Small clean captions, big facts on screen, always moving.",
          "Top explainers: captions at 78% of the height changing 3-5 times a second, sentence case; 6-10 cuts a minute "
          "but constant motion; big number displays and red arrows.",
          "Small sentence-case captions low in the frame, word by word. Every fact gets a visual: a counter for numbers "
          "(panel display), red arrows at what's being described, a comparison for A vs B. Push-ins on most clips. First "
          "line states the surprising fact. Sound: whoosh on scene changes, tick on counters, pop on arrows.",
          (_cap("subtle", uppercase=False, position="bottom"), {"op": "auto_motion", "style": "subtle"},
           {"op": "color", "preset": "punchy"}, {"op": "auto_sfx", "on": "both", "volume": .45})),
    Trend("challenge", "High-energy challenge", "Rapid cuts, huge moments, hardly any text.",
          "Top challenge videos: 29-36 cuts a minute, median shot 1.4 s, first cut under 2 s, text on under 10% of frames.",
          "Open in the middle of the action, no intro. Cut every 1-2 s, drop anything that isn't a reaction or a result. "
          "Text only for stakes (a scoreboard, a counter of money). Short word pops near whoever is talking. Impact on big "
          "moments, confetti or a burst at the payoff.",
          (_cap("boxword", position="bottom", size="m"), {"op": "punch_in", "enabled": True, "amount": 1.18},
           {"op": "color", "preset": "vibrant"}, {"op": "transition", "type": "cut"},
           {"op": "auto_sfx", "on": "cuts", "volume": .4})),
    Trend("story_doc", "Mini documentary", "Cinematic push-ins, story beats, live data on screen.",
          "Top science/story shorts: 35-46 cuts a minute, median shot 0.9-1.5 s, 11-13 clear camera moves per video, "
          "text on 3-28% of frames.",
          "Cold open on the most dramatic shot. Fast story beats with a slow push on nearly every shot. Live readouts "
          "(hud_stat riding on a person, gauge at the top) make numbers feel real. Captions small and low. Riser into "
          "reveals, boom on the reveal.",
          (_cap("subtle", uppercase=False), {"op": "auto_motion", "style": "strong"}, {"op": "color", "preset": "teal_orange"},
           {"op": "finish_look", "vignette": .3}, {"op": "auto_sfx", "on": "cuts", "volume": .4})),
    Trend("ranked", "Ranking board", "One running header and a board that fills in as you talk.",
          "Top finance shorts: a pinned white header on 76-85% of frames, a tier board filling in, 16-20 cuts a minute with "
          "b-roll cutaways, flashes on the transitions.",
          "Pinned title at the top for the whole video (style tag, at whole). A tier_list fills in as each item is named: "
          "set `reveal` from the transcript times. Cut to b-roll on the layer above whenever an item is mentioned, then "
          "back. Tick or pop as each item lands.",
          (_cap("subtle", uppercase=False, y=.5), {"op": "punch_in", "enabled": True, "amount": 1.12},
           {"op": "color", "preset": "natural"})),
    Trend("editorial", "Editorial talking head", "Serif type, soft colour, considered pace.",
          "Top educators: 7-26 cuts a minute, serif headlines with italic accents, word-lit captions, typography behind and "
          "beside the speaker.",
          "Serif everywhere. Big statements as text at the top in the serif font, accent word in *asterisks*. Captions "
          "either serif or spotlight (the said word lit). Numbered points as steps. Warm, soft colour. Gentle push-ins, no "
          "flashes, very few sound effects.",
          (_cap("serif", uppercase=False, position="bottom", highlight="#FFD98A"), {"op": "auto_motion", "style": "subtle"},
           {"op": "color", "preset": "warm"}, {"op": "finish_look", "grain": .15}), True),
    Trend("podcast", "Podcast clip", "The said word lit up, cutting to whoever's talking.",
          "Talking clips: 14-20 cuts a minute, word-lit captions in the middle of the frame, pinned topic header.",
          "Open on the boldest line, not the start of the answer. Word-lit captions mid-frame, jump cuts with punch-ins, "
          "pinned topic at the top. Quote card for the best line.",
          (_cap("spotlight", uppercase=False, position="middle", size="l"), {"op": "punch_in", "enabled": True},
           {"op": "remove_silences", "min_pause": .35}, {"op": "remove_fillers"}), True),
    Trend("bold_hook", "Bold word-by-word", "Big uppercase words, highlight colour, heavy pace.",
          "The classic business-reel look: 2-3 big words at a time, one highlight colour, punch-ins on every jump cut.",
          "Strip every pause. Big uppercase captions with keywords in the highlight colour. Punch-in on every jump cut. "
          "Emphasise numbers and money with a stat_card or counter. Ding on the payoff.",
          (_cap("bold", uppercase=True, position="middle", size="l", highlight="#FFE14D"),
           {"op": "punch_in", "enabled": True, "amount": 1.2}, {"op": "remove_silences", "min_pause": .3},
           {"op": "remove_fillers"}, {"op": "color", "preset": "punchy"}), True),
    Trend("cinematic", "Cinematic montage", "Slow moves, letterbox, film grain, music first.",
          "Montage and travel edits: long moves, soft grade, crossfades, words only at the start and end.",
          "Music leads. Slow push-ins and pans, crossfades, cut on the beat. Letterbox and grain. One title in the serif "
          "font, nothing else on screen.",
          ({"op": "auto_motion", "style": "subtle"}, {"op": "color", "preset": "film"},
           {"op": "finish_look", "grain": .3, "letterbox": .09, "vignette": .3}, {"op": "transition", "type": "crossfade", "duration": .6})),
]}


def recipe_ops(t: Trend, index: FootageIndex) -> list[dict]:
    speech = any(a.is_speech for a in index.assets.values())
    ops = []
    for o in t.ops:
        if o["op"] in ("captions", "remove_silences", "remove_fillers", "punch_in") and not speech:
            continue
        ops.append(dict(o))
    return ops


def public_trends() -> list[dict]:
    return [{"id": t.id, "name": t.name, "blurb": t.blurb} for t in TRENDS.values()]


def dna_ops(dna: dict, index: FootageIndex, strength: float = 1.0) -> list[dict]:
    """Turn a measured style (media/reference.py) into edit operations for the user's own footage."""
    ops: list[dict] = []
    speech = any(a.is_speech for a in index.assets.values())
    rate = dna.get("caption_changes_per_s") or 0
    y = dna.get("caption_y")
    if speech and y is not None and (dna.get("text_cover") or 0) >= .15:
        style = "subtle" if rate >= 2.5 and (dna.get("caption_h") or 0) < .05 else "bold" if rate >= 1 else "clean"
        if (dna.get("text_boxed") or 0) > .5:
            style = "boxed"
        cap: dict = {"op": "captions", "enabled": True, "style": style, "uppercase": style == "bold",
                     "y": max(.1, min(.9, y))}
        if dna.get("caption_accent"):
            cap["highlight"] = dna["caption_accent"]
        ops.append(cap)
    cuts = dna.get("cuts_per_min") or 0
    if speech and cuts >= 12:
        ops += [{"op": "remove_silences", "min_pause": .3 if cuts >= 25 else .45}, {"op": "remove_fillers"},
                {"op": "punch_in", "enabled": True, "amount": round(1 + .2 * strength, 2)}]
    moves = dna.get("zoom_moves") or 0
    if moves >= max(3, (dna.get("cuts") or 0) * .2):
        ops.append({"op": "auto_motion", "style": "strong" if strength > .6 and moves >= 8 else "subtle"})
    sat, warmth, contrast = dna.get("saturation") or 0, dna.get("warmth") or 0, dna.get("contrast") or 0
    preset = "vibrant" if sat > .42 else "bw" if sat < .03 else "warm" if warmth > .35 else "cool" if warmth < -.3 \
        else "punchy" if contrast > .55 else "natural"
    ops.append({"op": "color", "preset": preset})
    if dna.get("flashes"):
        ops.append({"op": "transition", "type": "flash", "duration": .15})
    return ops
