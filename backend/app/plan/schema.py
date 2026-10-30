"""The edit plan: a JSON document that fully describes the output video.

Times in segments are *source* seconds; times in texts are *output* seconds.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

Aspect = Literal["source", "16:9", "9:16", "1:1", "4:5"]
ASPECT_RATIOS: dict[str, float] = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5}
TRANSITIONS = ("cut", "crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom")
COLOR_PRESETS = ("none", "natural", "warm", "cool", "bw", "film", "punchy", "golden", "moody", "teal_orange", "vintage", "vibrant")
CAPTION_STYLES = ("bold", "clean", "boxed", "karaoke", "minimal", "pop")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Segment(Strict):
    id: str
    asset_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    speed: float = Field(1.0, ge=0.25, le=4.0)
    volume: float = Field(1.0, ge=0.0, le=3.0)
    muted: bool = False
    note: str = ""

    @model_validator(mode="after")
    def _order(self) -> "Segment":
        if self.end - self.start < 0.1:
            raise ValueError(f"segment {self.id}: end must be at least 0.1s after start")
        return self

    @property
    def src_duration(self) -> float:
        return self.end - self.start

    @property
    def duration(self) -> float:
        return (self.end - self.start) / self.speed


class Transition(Strict):
    type: Literal["cut", "crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom"] = "cut"
    duration: float = Field(0.4, ge=0.1, le=2.0)


class Reframe(Strict):
    aspect: Aspect = "source"
    mode: Literal["subject", "center", "fit"] = "subject"


class Captions(Strict):
    enabled: bool = False
    style: Literal["bold", "clean", "boxed", "karaoke", "minimal", "pop"] = "bold"
    color: str = "#FFFFFF"
    highlight: str = "#FFE14D"
    size: Literal["s", "m", "l", "xl"] = "m"
    position: Literal["bottom", "middle", "top"] = "bottom"
    uppercase: bool = True
    corrections: list[CaptionFix] = Field(default_factory=list, max_length=500)

    @field_validator("color", "highlight")
    @classmethod
    def _hex(cls, v: str) -> str:
        v = v.strip()
        if not (len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
            raise ValueError("colours must be #RRGGBB")
        return v.upper()


class CaptionFix(Strict):
    """A corrected word in the captions: the transcript word of `asset_id` that starts at source time `t`."""
    asset_id: str
    t: float = Field(ge=0)
    text: str = Field("", max_length=60)  # empty = hide the word in captions


class Watermark(Strict):
    """The user's brand logo over the video (the image comes from their brand kit at render time)."""
    enabled: bool = False
    position: Literal["tl", "tr", "bl", "br"] = "tr"
    size: Literal["s", "m", "l"] = "m"
    opacity: float = Field(0.85, ge=0.1, le=1.0)


def hex_color(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    if not (len(v) == 7 and v.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in v[1:])):
        raise ValueError("colours must be #RRGGBB")
    return v.upper()


TEXT_POSITIONS = ("top", "upper", "center", "lower", "bottom")
TEXT_STYLES = ("bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker", "list")
TEXT_ANIMATIONS = ("pop", "fade", "slide_up", "typewriter", "bounce", "pulse", "none")


class TextItem(Strict):
    """On-screen text (titles, popups/cards, lower thirds, end cards). Words wrapped in *asterisks* are drawn in the
    accent colour and :name: is an icon. A text tied to a clip (`segment`) moves with that clip when the edit changes.
    Styles button / panel / sticker / list are drawn on a rounded shape; list splits the text on "|" into ticked
    lines."""
    id: str
    kind: Literal["title", "lower_third", "end_card", "card"] = "title"
    text: str = Field(min_length=1, max_length=160)
    subtitle: str = Field("", max_length=160)
    start: float = Field(0.0, ge=0)
    duration: float = Field(3.0, ge=0.5, le=30)
    anchor: Literal["start", "end", "time", "segment"] = "start"  # end: from the end; segment: with that clip
    segment: str | None = None  # segment id when anchor == "segment"
    offset: float = Field(0.0, ge=0, le=30)  # seconds into that clip
    position: Literal["top", "upper", "center", "lower", "bottom"] | None = None  # None: the kind's default
    style: Literal["bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker",
                   "list"] = "box"
    color: str = "#FFFFFF"
    accent: str = "#FFE14D"
    background: str | None = None  # box / highlight fill; None: the style's default
    size: Literal["s", "m", "l", "xl"] = "m"
    animation: Literal["pop", "fade", "slide_up", "typewriter", "bounce", "pulse", "none"] = "fade"
    uppercase: bool = False
    icon: str | None = Field(None, max_length=40)  # Material Icons name shown before the text

    _colors = field_validator("color", "accent", "background")(classmethod(lambda cls, v: hex_color(v)))


class Music(Strict):
    track: str | None = None  # library id, or "asset:<asset_id>" for an uploaded audio file
    volume: float = Field(0.35, ge=0.0, le=1.5)
    duck: bool = True
    beat_sync: bool = False
    fade_out: float = Field(2.0, ge=0, le=10)


class Color(Strict):
    preset: Literal["none", "natural", "warm", "cool", "bw", "film", "punchy", "golden", "moody", "teal_orange", "vintage", "vibrant"] = "none"
    brightness: float = Field(0.0, ge=-0.5, le=0.5)
    contrast: float = Field(1.0, ge=0.5, le=2.0)
    saturation: float = Field(1.0, ge=0.0, le=3.0)
    warmth: float = Field(0.0, ge=-1.0, le=1.0)


class Audio(Strict):
    normalize: bool = True
    target_lufs: float = Field(-14.0, ge=-30, le=-8)
    denoise: bool = False
    voice_boost: bool = False


class Cleanup(Strict):
    """Re-applied after every edit, so new segments also lose fillers/pauses."""
    fillers: bool = False
    silences: bool = False
    min_pause: float = Field(0.6, ge=0.2, le=3.0)


class PunchIn(Strict):
    """Jump cuts inside one take alternate between the normal framing and a tighter one (centred on the face), so
    each cut reads as a deliberate camera change instead of a skip. Worked out at render time, so it survives
    every edit."""
    enabled: bool = False
    amount: float = Field(1.15, ge=1.05, le=1.5)  # zoom of the tighter framing


class EditPlan(Strict):
    schema_version: int = 1
    segments: list[Segment] = Field(default_factory=list)
    transition: Transition = Field(default_factory=Transition)
    reframe: Reframe = Field(default_factory=Reframe)
    captions: Captions = Field(default_factory=Captions)
    texts: list[TextItem] = Field(default_factory=list)
    music: Music = Field(default_factory=Music)
    color: Color = Field(default_factory=Color)
    audio: Audio = Field(default_factory=Audio)
    cleanup: Cleanup = Field(default_factory=Cleanup)
    stabilize: bool = False
    punch_in: PunchIn = Field(default_factory=PunchIn)
    watermark: Watermark = Field(default_factory=Watermark)
    target_duration: float | None = None
    next_id: int = 1

    @model_validator(mode="after")
    def _unique_ids(self) -> "EditPlan":
        ids = [s.id for s in self.segments]
        if len(ids) != len(set(ids)):
            raise ValueError("segment ids must be unique")
        tids = [t.id for t in self.texts]
        if len(tids) != len(set(tids)):
            raise ValueError("text ids must be unique")
        return self

    def new_id(self, prefix: str = "s") -> str:
        i = self.next_id
        self.next_id += 1
        return f"{prefix}{i}"

    def seg(self, ref: str | int) -> Segment:
        """Find a segment by id ('s3') or 1-based position (2 / '2')."""
        if isinstance(ref, int) or (isinstance(ref, str) and ref.isdigit()):
            i = int(ref) - 1
            if 0 <= i < len(self.segments):
                return self.segments[i]
            raise KeyError(f"there is no clip {ref} (the edit has {len(self.segments)})")
        for s in self.segments:
            if s.id == ref:
                return s
        raise KeyError(f"unknown segment {ref!r}")

    def effective_transition(self) -> float:
        """Transition overlap in seconds, clamped so it never eats more than 40% of the shortest segment."""
        if self.transition.type == "cut" or len(self.segments) < 2:
            return 0.0
        shortest = min(s.duration for s in self.segments)
        return round(max(0.0, min(self.transition.duration, shortest * 0.4)), 3)

    def timeline(self) -> list[tuple[Segment, float]]:
        """(segment, output start time) pairs, accounting for transition overlap."""
        td = self.effective_transition()
        out, t = [], 0.0
        for s in self.segments:
            out.append((s, t))
            t += s.duration - td
        return out

    def total_duration(self) -> float:
        if not self.segments:
            return 0.0
        td = self.effective_transition()
        return round(sum(s.duration for s in self.segments) - td * (len(self.segments) - 1), 3)

    def output_aspect(self, source_aspect: float = 16 / 9) -> float:
        if self.reframe.aspect == "source":
            return snap_aspect(source_aspect)
        return ASPECT_RATIOS[self.reframe.aspect]


def snap_aspect(ratio: float) -> float:
    return min(ASPECT_RATIOS.values(), key=lambda r: abs(r - ratio))


def aspect_name(ratio: float) -> str:
    return min(ASPECT_RATIOS, key=lambda k: abs(ASPECT_RATIOS[k] - ratio))


def output_size(aspect: float, short_side: int) -> tuple[int, int]:
    """Even width/height with the given short side, e.g. (16/9, 1080) -> (1920, 1080)."""
    if aspect >= 1:
        h = short_side
        w = int(round(short_side * aspect / 2)) * 2
    else:
        w = short_side
        h = int(round(short_side / aspect / 2)) * 2
    return w, h
