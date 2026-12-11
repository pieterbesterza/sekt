"""The edit plan: a JSON document that fully describes the output video.

Times in segments are *source* seconds; times in texts are *output* seconds.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .schema_base import hex_color

Aspect = Literal["source", "16:9", "9:16", "1:1", "4:5"]
ASPECT_RATIOS: dict[str, float] = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 4 / 5}
TRANSITIONS = ("cut", "crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom", "whip", "flash", "slide_up",
               "blur", "pixelize", "circle", "squeeze")
TransitionType = Literal["cut", "crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom", "whip", "flash",
                         "slide_up", "blur", "pixelize", "circle", "squeeze"]
COLOR_PRESETS = ("none", "natural", "warm", "cool", "bw", "film", "punchy", "golden", "moody", "teal_orange", "vintage", "vibrant")
CAPTION_STYLES = ("bold", "clean", "boxed", "karaoke", "minimal", "pop", "subtle", "spotlight", "serif", "boxword")
CaptionStyle = Literal["bold", "clean", "boxed", "karaoke", "minimal", "pop", "subtle", "spotlight", "serif", "boxword"]
ColorPreset = Literal["none", "natural", "warm", "cool", "bw", "film", "punchy", "golden", "moody", "teal_orange",
                      "vintage", "vibrant"]
Font = Literal["montserrat", "anton", "bebas", "serif", "marker"]
# a clip's camera move, and what can be done to its picture
MOTIONS = ("none", "push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "shake", "pulse")
Motion = Literal["none", "push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "shake", "pulse"]
CLIP_FX = ("bw", "sepia", "blur", "pixelate", "rgb_split", "glitch", "vhs", "grain", "flash_in", "mirror", "flip",
           "invert", "vignette", "sharpen")
ClipFx = Literal["bw", "sepia", "blur", "pixelate", "rgb_split", "glitch", "vhs", "grain", "flash_in", "mirror", "flip",
                 "invert", "vignette", "sharpen"]
CARD = "card"  # a segment with no footage: a generated background (Segment.bg)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Transition(Strict):
    type: TransitionType = "cut"
    duration: float = Field(0.4, ge=0.1, le=2.0)


class Segment(Strict):
    id: str
    asset_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    speed: float = Field(1.0, ge=0.25, le=4.0)
    volume: float = Field(1.0, ge=0.0, le=3.0)
    muted: bool = False
    hold: float = Field(0.0, ge=0.0, le=10.0)  # freeze-frame: the last frame stays on screen this long (sound pauses)
    note: str = ""
    motion: Motion = "none"  # a camera move across the clip
    motion_amount: float = Field(1.0, ge=0.2, le=3.0)
    fx: list[ClipFx] = Field(default_factory=list, max_length=6)
    look: ColorPreset | None = None  # this clip's own grade, on top of the video's
    transition_in: Transition | None = None  # how this clip arrives; None: the video's transition
    bg: str | None = None  # card segments: #RRGGBB, or #RRGGBB,#RRGGBB for a moving gradient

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
        return (self.end - self.start) / self.speed + self.hold

    @property
    def play_duration(self) -> float:
        """Output seconds of moving picture, before any freeze-frame hold."""
        return (self.end - self.start) / self.speed


class Reframe(Strict):
    aspect: Aspect = "source"
    mode: Literal["subject", "center", "fit", "manual"] = "subject"
    x: float | None = Field(None, ge=0, le=1)  # manual: where the crop is centred in the source (0..1)
    y: float | None = Field(None, ge=0, le=1)


class Captions(Strict):
    enabled: bool = False
    style: CaptionStyle = "bold"
    color: str = "#FFFFFF"
    highlight: str = "#FFE14D"
    size: Literal["s", "m", "l", "xl"] = "m"
    position: Literal["bottom", "middle", "top"] = "bottom"
    uppercase: bool = True
    corrections: list[CaptionFix] = Field(default_factory=list, max_length=500)
    font: Font | None = None  # None: the style's own
    y: float | None = Field(None, ge=0.05, le=0.95)  # exact height of the captions (0 top .. 1 bottom), beats position
    keywords: list[str] = Field(default_factory=list, max_length=60)  # words always drawn in the highlight colour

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


TEXT_POSITIONS = ("top", "upper", "center", "lower", "bottom")
TEXT_STYLES = ("bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker", "list",
               "tag")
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
    duration: float = Field(3.0, ge=0.5, le=1800)
    anchor: Literal["start", "end", "time", "segment", "whole"] = "start"  # end: from the end; segment: with that clip;
    # whole: pinned for the entire video (a running header)
    segment: str | None = None  # segment id when anchor == "segment"
    offset: float = Field(0.0, ge=0, le=600)  # seconds into that clip
    position: Literal["top", "upper", "center", "lower", "bottom"] | None = None  # None: the kind's default
    style: Literal["bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker",
                   "list", "tag"] = "box"
    color: str = "#FFFFFF"
    accent: str = "#FFE14D"
    background: str | None = None  # box / highlight fill; None: the style's default
    size: Literal["s", "m", "l", "xl"] = "m"
    animation: Literal["pop", "fade", "slide_up", "typewriter", "bounce", "pulse", "none"] = "fade"
    uppercase: bool = False
    icon: str | None = Field(None, max_length=40)  # Material Icons name shown before the text
    follow: str | None = Field(None, max_length=8)  # a person ("P2"): the text rides above their head (name tags)
    font: Font | None = None  # None: the style's own
    y: float | None = Field(None, ge=0.03, le=0.97)  # exact height (0 top .. 1 bottom), beats position

    _colors = field_validator("color", "accent", "background")(classmethod(lambda cls, v: hex_color(v)))


class Element(Strict):
    """An animated graphic over the video (plan/elements.py lists the kinds and their fields)."""
    id: str
    kind: str
    props: dict = Field(default_factory=dict)
    start: float = Field(0.0, ge=0)
    duration: float = Field(3.0, ge=0.3, le=1800)
    anchor: Literal["start", "end", "time", "segment", "whole"] = "time"
    segment: str | None = None
    offset: float = Field(0.0, ge=0, le=600)
    x: float = Field(0.5, ge=-0.2, le=1.2)  # centre of the graphic, 0..1 of the frame
    y: float = Field(0.45, ge=-0.2, le=1.2)
    scale: float = Field(1.0, ge=0.2, le=3.0)
    accent: str = "#22C55E"
    color: str = "#FFFFFF"
    background: str = "#121214"
    follow: str | None = Field(None, max_length=8)  # a person ("P2"): the graphic rides above their head
    sound: str | None = Field(None, max_length=24)  # a sound effect as it arrives

    _colors = field_validator("accent", "color", "background")(classmethod(lambda cls, v: hex_color(v)))


class Overlay(Strict):
    """B-roll on a layer above the main edit: the sound and the story underneath keep going. Times like segments
    (src_*) and texts (start)."""
    id: str
    asset_id: str
    src_start: float = Field(0.0, ge=0)
    src_end: float = Field(gt=0)
    start: float = Field(0.0, ge=0)
    anchor: Literal["time", "segment"] = "time"
    segment: str | None = None
    offset: float = Field(0.0, ge=0, le=600)
    layout: Literal["full", "pip_tl", "pip_tr", "pip_bl", "pip_br", "top", "bottom", "left", "right",
                    "card"] = "full"
    size: float = Field(0.42, ge=0.15, le=0.9)  # width of a picture-in-picture, share of the frame
    volume: float = Field(0.0, ge=0, le=2)  # its own sound; 0: silent
    speed: float = Field(1.0, ge=0.25, le=4.0)

    @property
    def duration(self) -> float:
        return (self.src_end - self.src_start) / self.speed


class SfxCue(Strict):
    """A sound effect at a moment (assets/sfx)."""
    id: str
    sound: str = Field(max_length=24)
    start: float = Field(0.0, ge=0)
    anchor: Literal["time", "segment", "element", "text"] = "time"
    ref: str | None = None  # the clip, element or text it's tied to
    offset: float = Field(0.0, ge=-5, le=600)
    volume: float = Field(0.8, ge=0, le=2)


VOICES = ("aria", "nova", "leo", "max")  # SEKT's narrators; app/tts.py maps them to real voices


class VoiceLine(Strict):
    """A line of AI voiceover (paid plans). The audio is made when the edit is saved (app/tts.py)."""
    id: str
    text: str = Field(min_length=1, max_length=600)
    voice: Literal["aria", "nova", "leo", "max"] = "aria"
    start: float = Field(0.0, ge=0)
    anchor: Literal["time", "segment"] = "time"
    ref: str | None = None  # the clip it's tied to
    offset: float = Field(0.0, ge=-5, le=600)
    volume: float = Field(1.0, ge=0, le=2)
    audio: str = ""  # storage key of the spoken line, set by app/tts.py
    duration: float = Field(0.0, ge=0)
    duck: bool = True  # lower the clips' own sound while the narrator talks


class Finish(Strict):
    """Touches over the whole picture."""
    grain: float = Field(0.0, ge=0, le=1)
    vignette: float = Field(0.0, ge=0, le=1)
    letterbox: float = Field(0.0, ge=0, le=0.3)  # black bars, share of the height (each)
    sharpen: float = Field(0.0, ge=0, le=1)


class Music(Strict):
    track: str | None = None  # library id, or "asset:<asset_id>" for an uploaded audio file
    volume: float = Field(0.35, ge=0.0, le=1.5)
    duck: bool = True
    beat_sync: bool = False
    fade_out: float = Field(2.0, ge=0, le=10)


class Color(Strict):
    preset: ColorPreset = "none"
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
    elements: list[Element] = Field(default_factory=list)
    overlays: list[Overlay] = Field(default_factory=list)
    sfx: list[SfxCue] = Field(default_factory=list)
    voiceover: list[VoiceLine] = Field(default_factory=list)
    finish: Finish = Field(default_factory=Finish)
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
        tids = [t.id for t in self.texts] + [e.id for e in self.elements] + [o.id for o in self.overlays] \
            + [c.id for c in self.sfx] + [v.id for v in self.voiceover]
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
        """The video-wide transition overlap in seconds, clamped so it never eats more than 40% of the shortest
        segment."""
        if self.transition.type == "cut" or len(self.segments) < 2:
            return 0.0
        shortest = min(s.duration for s in self.segments)
        return round(max(0.0, min(self.transition.duration, shortest * 0.4)), 3)

    def cut_into(self, i: int) -> tuple[str, float]:
        """(transition type, overlap seconds) of the cut into segment i. A clip's own transition beats the video's."""
        s = self.segments[i]
        if i == 0:
            return "cut", 0.0
        if s.transition_in is None:
            return self.transition.type, self.effective_transition()
        if s.transition_in.type == "cut":
            return "cut", 0.0
        room = min(s.duration, self.segments[i - 1].duration) * 0.4
        return s.transition_in.type, round(max(0.0, min(s.transition_in.duration, room)), 3)

    def timeline(self) -> list[tuple[Segment, float]]:
        """(segment, output start time) pairs, accounting for transition overlap."""
        out, t = [], 0.0
        for i, s in enumerate(self.segments):
            t -= self.cut_into(i)[1]
            out.append((s, t))
            t += s.duration
        return out

    def total_duration(self) -> float:
        if not self.segments:
            return 0.0
        return round(sum(s.duration for s in self.segments)
                     - sum(self.cut_into(i)[1] for i in range(len(self.segments))), 3)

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
