"""The fixed set of edit operations. The planner (rules or LLM) may only return these; each is validated
by pydantic and applied to a copy of the plan. Nothing here touches files or runs commands."""
from __future__ import annotations

from typing import Annotated, Callable, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from . import auto, elements as el
from .footage import FootageIndex
from .. import sfx as sfx_lib
from ..render import icons
from .schema import (CARD, CaptionFix, CaptionStyle, ClipFx, ColorPreset, EditPlan, Element, Font, Motion, Overlay, Segment,
                     SfxCue, TextItem, Transition, TransitionType, VoiceLine, hex_color)

SegRef = Union[str, int]


class Op(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Assemble(Op):
    op: Literal["assemble"]
    target_seconds: float | None = Field(None, ge=3, le=1800)
    strategy: Literal["best", "chronological"] = "best"
    pace: Literal["fast", "medium", "slow"] = "medium"
    asset_ids: list[str] | None = None


class SetSegments(Op):
    """Explicit cut list chosen by the planner (e.g. 'keep only the part about X')."""
    op: Literal["set_segments"]

    class Item(BaseModel):
        model_config = ConfigDict(extra="forbid")
        asset_id: str
        start: float = Field(ge=0)
        end: float = Field(gt=0)
        note: str = ""

    segments: list[Item] = Field(min_length=1, max_length=300)


class SelectBest(Op):
    op: Literal["select_best"]
    min_score: float = Field(0.35, ge=0, le=1)


class Trim(Op):
    op: Literal["trim"]
    segment: SegRef
    start_delta: float = 0.0  # + moves the in-point later (cuts the start)
    end_delta: float = 0.0  # - moves the out-point earlier (cuts the end)
    start: float | None = Field(None, ge=0)  # or the exact in-point, in SOURCE seconds of that clip
    end: float | None = Field(None, gt=0)  # the exact out-point, SOURCE seconds


class CutRange(Op):
    """Remove an output time range, e.g. 'cut 0:10 to 0:25'."""
    op: Literal["cut_range"]
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class KeepRange(Op):
    op: Literal["keep_range"]
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class CutSource(Op):
    op: Literal["cut_source"]
    asset_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class CutText(Op):
    op: Literal["cut_text"]
    text: str = Field(min_length=1, max_length=300)
    asset_id: str | None = None
    all: bool = True


class RemoveFillers(Op):
    op: Literal["remove_fillers"]
    enabled: bool = True


class RemoveSilences(Op):
    op: Literal["remove_silences"]
    enabled: bool = True
    min_pause: float = Field(0.6, ge=0.2, le=3.0)


class Reorder(Op):
    op: Literal["reorder"]
    order: list[SegRef] = Field(min_length=1)


class Move(Op):
    op: Literal["move"]
    segment: SegRef
    to_position: int = Field(ge=1)


class Swap(Op):
    op: Literal["swap"]
    a: SegRef
    b: SegRef


class Replace(Op):
    op: Literal["replace"]
    segment: SegRef
    asset_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class Insert(Op):
    op: Literal["insert"]
    position: int = Field(ge=1)
    asset_id: str
    start: float = Field(ge=0)
    end: float = Field(gt=0)


class Duplicate(Op):
    op: Literal["duplicate"]
    segment: SegRef


class Delete(Op):
    op: Literal["delete"]
    segments: list[SegRef] = Field(min_length=1)


class Reframe(Op):
    op: Literal["reframe"]
    aspect: Literal["source", "16:9", "9:16", "1:1", "4:5"]
    mode: Literal["subject", "center", "fit", "manual"] = "subject"
    x: float | None = Field(None, ge=0, le=1)  # manual: the crop's centre in the source frame, dragged in the viewer
    y: float | None = Field(None, ge=0, le=1)


class CaptionsOp(Op):
    op: Literal["captions"]
    enabled: bool | None = None
    style: CaptionStyle | None = None
    color: str | None = None
    highlight: str | None = None
    size: Literal["s", "m", "l", "xl"] | None = None
    position: Literal["bottom", "middle", "top"] | None = None
    uppercase: bool | None = None
    font: Font | None = None
    y: float | None = Field(None, ge=0.05, le=0.95)
    keywords: list[str] | None = Field(None, max_length=60)


Position = Literal["top", "upper", "center", "lower", "bottom"]
TextStyle = Literal["bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker", "list",
                    "tag"]
Animation = Literal["pop", "fade", "slide_up", "typewriter", "bounce", "pulse", "none"]
TextKind = Literal["title", "lower_third", "end_card", "card"]


class TextLook(Op):
    """How a text looks and where it sits. Omitted fields keep their current value."""
    position: Position | None = None
    style: TextStyle | None = None
    color: str | None = None
    accent: str | None = None
    background: str | None = None
    size: Literal["s", "m", "l", "xl"] | None = None
    animation: Animation | None = None
    uppercase: bool | None = None
    icon: str | None = None  # Material Icons name shown before the text; "none" removes it
    follow: str | None = Field(None, max_length=8)  # a person ("P2"): the text rides above their head; "none" stops
    font: Font | None = None
    y: float | None = Field(None, ge=0.03, le=0.97)  # exact height, 0 top .. 1 bottom

    @field_validator("color", "accent", "background")
    @classmethod
    def _hex(cls, v: str | None) -> str | None:
        return hex_color(v)

    @field_validator("icon")
    @classmethod
    def _icon(cls, v: str | None) -> str | None:
        if v in (None, "none"):
            return v
        icons.check(f":{v.strip(':')}:")
        return v.strip(":")


# a new text's look when the request doesn't say: modern short-form defaults
KIND_LOOK = {"title": {"style": "bold", "animation": "pop", "size": "l"},
             "card": {"style": "box", "animation": "pop"},  # a popup is a small rounded box
             "lower_third": {"style": "box", "animation": "slide_up", "size": "s"},
             "end_card": {"style": "statement", "animation": "pop", "size": "l"}}


class AddText(TextLook):
    op: Literal["add_text"]
    kind: TextKind = "title"
    text: str = Field(min_length=1, max_length=160)
    subtitle: str = Field("", max_length=160)
    at: Literal["start", "end", "whole"] | float = "start"  # whole: pinned for the entire video
    segment: str | int | None = None  # show it while this clip plays (id like "s7" or 1-based position)
    offset: float = Field(0.0, ge=0, le=600)  # seconds into that clip
    duration: float = Field(3.0, ge=0.5, le=1800)
    said: str | None = Field(None, max_length=120)  # or: the moment these words are spoken in the edit
    occurrence: int = Field(1, ge=1, le=50)  # which time they're said, when said more than once


class UpdateText(TextLook):
    op: Literal["update_text"]
    id: str
    text: str | None = Field(None, min_length=1, max_length=160)
    subtitle: str | None = Field(None, max_length=160)
    duration: float | None = Field(None, ge=0.5, le=1800)
    at: Literal["start", "end", "whole"] | float | None = None
    segment: str | int | None = None
    offset: float | None = Field(None, ge=0, le=600)
    said: str | None = Field(None, max_length=120)  # or: the moment these words are spoken in the edit
    occurrence: int = Field(1, ge=1, le=50)  # which time they're said, when said more than once


class Freeze(Op):
    """Pause the picture: one frame stays on screen for a few seconds, the sound pauses with it. At an output time
    (seconds into the video) or at the end of a clip."""
    op: Literal["freeze"]
    at: float | None = Field(None, ge=0)
    segment: SegRef | None = None
    seconds: float = Field(1.5, ge=0.3, le=10)


class PersonName(BaseModel):
    model_config = ConfigDict(extra="forbid")
    person: str = Field(min_length=2, max_length=8)  # "P1" from the footage's people list
    name: str = Field("", max_length=60)
    subtitle: str = Field("", max_length=80)  # a role or handle under the name


class Spotlight(TextLook):
    """Introduce the people on screen: at each person's first clear moment in the edit, pause on them and put a name
    tag on them that follows their head. people empty = everyone in the edit (each needs a name for a tag)."""
    op: Literal["spotlight"]
    people: list[PersonName] = Field(default_factory=list, max_length=12)
    pause: float = Field(1.5, ge=0, le=6)  # 0: no pause, the tag rides along while they move
    tag: bool = True
    tag_seconds: float = Field(3.0, ge=1, le=10)  # how long a tag stays when there's no pause


class TextStyleOp(TextLook):
    """Restyle or move many texts at once: all of them, one kind, or a list of ids."""
    op: Literal["text_style"]
    ids: list[str] | None = None
    kind: TextKind | None = None


class RemoveText(Op):
    op: Literal["remove_text"]
    id: str | None = None  # None removes all
    kind: TextKind | None = None


class TransitionOp(Op):
    """The video's transition, or (with `segment`) just the cut into that clip."""
    op: Literal["transition"]
    type: TransitionType
    duration: float | None = Field(None, ge=0.1, le=2.0)
    segment: SegRef | None = None


class AddElement(Op):
    """An animated graphic: a kind from plan/elements.py and its fields in props."""
    op: Literal["add_element"]
    kind: str
    props: dict = Field(default_factory=dict)
    at: Literal["start", "end", "whole"] | float = "start"
    segment: SegRef | None = None
    offset: float = Field(0.0, ge=0, le=600)
    duration: float | None = Field(None, ge=0.3, le=600)
    position: Literal["top", "upper", "center", "lower", "bottom"] | None = None
    x: float | None = Field(None, ge=-0.2, le=1.2)
    y: float | None = Field(None, ge=-0.2, le=1.2)
    scale: float | None = Field(None, ge=0.2, le=3)
    accent: str | None = None
    color: str | None = None
    background: str | None = None
    follow: str | None = Field(None, max_length=8)
    sound: str | None = Field(None, max_length=24)
    said: str | None = Field(None, max_length=120)  # or: the moment these words are spoken in the edit
    occurrence: int = Field(1, ge=1, le=50)  # which time they're said, when said more than once

    @field_validator("accent", "color", "background")
    @classmethod
    def _hex(cls, v: str | None) -> str | None:
        return hex_color(v)


class UpdateElement(AddElement):
    op: Literal["update_element"]  # type: ignore[assignment]
    id: str
    kind: str | None = None  # type: ignore[assignment]
    at: Literal["start", "end", "whole"] | float | None = None  # type: ignore[assignment]
    offset: float | None = Field(None, ge=0, le=600)  # type: ignore[assignment]


class RemoveElement(Op):
    op: Literal["remove_element"]
    id: str | None = None  # None with no kind removes all
    kind: str | None = None


class ClipFxOp(Op):
    """A clip's own camera move, effects and grade. Targets one clip, a range of output time, or every clip."""
    op: Literal["clip_fx"]
    segment: SegRef | None = None
    segments: list[SegRef] | None = None
    start: float | None = Field(None, ge=0)
    end: float | None = None
    motion: Motion | None = None
    amount: float | None = Field(None, ge=0.2, le=3)
    fx: list[ClipFx] | None = Field(None, max_length=6)  # replaces the clip's effects; [] clears them
    add_fx: list[ClipFx] | None = Field(None, max_length=6)
    look: ColorPreset | None = None  # "none" clears it


class AutoMotion(Op):
    """Keep the picture moving: slow push-ins and pull-outs across the clips, like the most-watched videos."""
    op: Literal["auto_motion"]
    style: Literal["subtle", "strong", "off"] = "subtle"


class AddOverlay(Op):
    """B-roll over the edit: the main sound carries on underneath. start/end are SOURCE seconds of the clip shown."""
    op: Literal["add_overlay"]
    asset_id: str
    start: float = Field(0.0, ge=0)
    end: float = Field(gt=0)
    at: float | None = Field(None, ge=0)  # output time it appears
    segment: SegRef | None = None  # or: while this clip plays
    offset: float = Field(0.0, ge=0, le=600)
    layout: Literal["full", "pip_tl", "pip_tr", "pip_bl", "pip_br", "top", "bottom", "left", "right", "card"] = "full"
    size: float = Field(0.42, ge=0.15, le=0.9)
    volume: float = Field(0.0, ge=0, le=2)
    speed: float = Field(1.0, ge=0.25, le=4)
    said: str | None = Field(None, max_length=120)  # or: the moment these words are spoken in the edit
    occurrence: int = Field(1, ge=1, le=50)  # which time they're said, when said more than once


class RemoveOverlay(Op):
    op: Literal["remove_overlay"]
    id: str | None = None  # None removes all


class SfxOp(Op):
    """A sound effect at a moment: an output time, or tied to a clip, an element or a text so it moves with it."""
    op: Literal["sfx"]
    sound: str = Field(max_length=24)
    at: float | None = Field(None, ge=0)
    segment: SegRef | None = None
    element: str | None = None
    text: str | None = None
    offset: float = Field(0.0, ge=-5, le=600)
    volume: float = Field(0.8, ge=0, le=2)
    said: str | None = Field(None, max_length=120)  # or: the moment these words are spoken in the edit
    occurrence: int = Field(1, ge=1, le=50)  # which time they're said, when said more than once


class RemoveSfx(Op):
    op: Literal["remove_sfx"]
    id: str | None = None  # None removes all


class VoiceoverOp(Op):
    """A line of AI voiceover (paid plans): SEKT speaks the text at a moment. With id, rewrites that line instead."""
    op: Literal["voiceover"]
    text: str = Field(min_length=1, max_length=600)
    id: str | None = None
    voice: Literal["aria", "nova", "leo", "max"] | None = None
    at: float | None = Field(None, ge=0)
    segment: SegRef | None = None
    said: str | None = Field(None, max_length=120)  # or: start when these words are spoken
    occurrence: int = Field(1, ge=1, le=50)
    offset: float = Field(0.0, ge=-5, le=600)
    volume: float | None = Field(None, ge=0, le=2)
    duck: bool | None = None


class RemoveVoiceover(Op):
    op: Literal["remove_voiceover"]
    id: str | None = None  # None removes all


class AutoSfx(Op):
    """Sound design in one go: whooshes on the cuts, pops on the popups."""
    op: Literal["auto_sfx"]
    on: Literal["cuts", "popups", "both", "off"] = "both"
    volume: float = Field(0.5, ge=0, le=2)


class AddScene(Op):
    """A generated clip with no footage: a coloured or gradient background for titles, graphics, chapters, end cards."""
    op: Literal["add_scene"]
    seconds: float = Field(3.0, ge=0.5, le=30)
    bg: str = "#0B0B0C"  # #RRGGBB, or #RRGGBB,#RRGGBB for a moving gradient
    position: int | None = Field(None, ge=1)  # 1-based; default: the end

    @field_validator("bg")
    @classmethod
    def _bg(cls, v: str) -> str:
        cols = [hex_color(c) for c in v.split(",")]
        if not 1 <= len(cols) <= 2:
            raise ValueError("bg is one or two colours")
        return ",".join(cols)  # type: ignore[arg-type]


class FinishLook(Op):
    """Touches over the whole picture."""
    op: Literal["finish_look"]
    grain: float | None = Field(None, ge=0, le=1)
    vignette: float | None = Field(None, ge=0, le=1)
    letterbox: float | None = Field(None, ge=0, le=0.3)
    sharpen: float | None = Field(None, ge=0, le=1)


class SpeedRamp(Op):
    """Ease a clip from one speed to another (fast into slow motion, or the reverse)."""
    op: Literal["speed_ramp"]
    segment: SegRef
    start_speed: float = Field(2.0, ge=0.25, le=4)
    end_speed: float = Field(0.5, ge=0.25, le=4)
    steps: int = Field(5, ge=2, le=8)


class ApplyTrend(Op):
    """Dress the edit in a measured trend recipe (plan/trends.py). Works on the current cut."""
    op: Literal["apply_trend"]
    id: str


class MatchReference(Op):
    """Dress the edit in the style measured from the project's reference video."""
    op: Literal["match_reference"]
    strength: float = Field(1.0, ge=0.2, le=1)


class MusicOp(Op):
    op: Literal["music"]
    track: str | None = None  # library id or "asset:<id>"; "none" removes music
    mood: str | None = None
    volume: float | None = Field(None, ge=0, le=1.5)
    duck: bool | None = None
    beat_sync: bool | None = None
    fade_out: float | None = Field(None, ge=0, le=10)  # seconds the music fades over at the end; 0: hard stop


class Speed(Op):
    op: Literal["speed"]
    factor: float = Field(ge=0.25, le=4.0)
    segment: SegRef | None = None  # None = whole video unless start/end given
    start: float | None = Field(None, ge=0)  # output-time range (split as needed)
    end: float | None = None


class AudioOp(Op):
    op: Literal["audio"]
    normalize: bool | None = None
    denoise: bool | None = None
    voice_boost: bool | None = None
    volume: float | None = Field(None, ge=0, le=3)
    segment: SegRef | None = None
    mute: bool | None = None


class ColorOp(Op):
    op: Literal["color"]
    preset: Literal["none", "natural", "warm", "cool", "bw", "film", "punchy", "golden", "moody", "teal_orange", "vintage", "vibrant"] | None = None
    brightness: float | None = Field(None, ge=-0.5, le=0.5)
    contrast: float | None = Field(None, ge=0.5, le=2)
    saturation: float | None = Field(None, ge=0, le=3)
    warmth: float | None = Field(None, ge=-1, le=1)
    relative: bool = False  # True: add to current values ("a bit warmer")


class Stabilize(Op):
    op: Literal["stabilize"]
    enabled: bool = True


class PunchIn(Op):
    """Alternate a tighter framing on every jump cut within one take."""
    op: Literal["punch_in"]
    enabled: bool = True
    amount: float | None = Field(None, ge=1.05, le=1.5)


class Length(Op):
    op: Literal["length"]
    seconds: float = Field(ge=2, le=1800)


class Hook(Op):
    """Open with the strongest moment: move the best-scoring clip to the front."""
    op: Literal["hook"]


class Split(Op):
    """Cut a clip in two at an output time (seconds into the video)."""
    op: Literal["split"]
    at: float = Field(gt=0)


class FixCaption(Op):
    """Correct (or hide, with empty text) one transcript word in the captions."""
    op: Literal["fix_caption"]
    asset_id: str
    t: float = Field(ge=0)
    text: str = Field("", max_length=60)


class WatermarkOp(Op):
    op: Literal["watermark"]
    enabled: bool = True
    position: Literal["tl", "tr", "bl", "br"] | None = None
    size: Literal["s", "m", "l"] | None = None


AnyOp = Annotated[Union[
    Assemble, SetSegments, SelectBest, Trim, CutRange, KeepRange, CutSource, CutText, RemoveFillers,
    RemoveSilences, Reorder, Move, Swap, Replace, Insert, Duplicate, Delete, Reframe, CaptionsOp, AddText,
    UpdateText, TextStyleOp, RemoveText, TransitionOp, MusicOp, Speed, AudioOp, ColorOp, Stabilize, Length, Hook, Split,
    FixCaption, WatermarkOp, PunchIn, Freeze, Spotlight, AddElement, UpdateElement, RemoveElement, ClipFxOp, AutoMotion,
    AddOverlay, RemoveOverlay, SfxOp, RemoveSfx, AutoSfx, VoiceoverOp, RemoveVoiceover, AddScene, FinishLook, SpeedRamp, ApplyTrend, MatchReference,
], Field(discriminator="op")]

OpsAdapter = TypeAdapter(list[AnyOp])

STRUCTURAL = {"assemble", "set_segments", "select_best", "trim", "cut_range", "keep_range", "cut_source",
              "cut_text", "reorder", "move", "swap", "replace", "insert", "duplicate", "delete", "speed", "hook",
              "split", "add_scene", "speed_ramp"}
MAX_TEXTS, MAX_OVERLAYS, MAX_SFX = 120, 30, 80
MAX_VOICE_LINES, MAX_VOICE_CHARS = 40, 5000  # per video
VOICE_UPSELL = ("AI voiceover comes with the Creator and Pro plans. Upgrade on the Pricing page and SEKT can narrate "
                "your videos in a natural voice.")


class OpError(ValueError):
    pass


class NoVisibleChange(OpError):
    """The AI's ops were valid but changed nothing on screen (shown to the user as-is if the retry fails too)."""


class Context:
    """What ops need besides the plan: the footage index and a beat lookup for music tracks."""

    def __init__(self, index: FootageIndex, beats_for: Callable[[str], list[float]] | None = None,
                 pick_track: Callable[[str | None], str | None] | None = None,
                 scope_asset: str | None = None, known_track: Callable[[str], bool] | None = None,
                 reference: dict | None = None, voice_allowed: bool = False) -> None:
        self.index = index
        self.voice_allowed = voice_allowed  # AI voiceover is for paid plans
        self.known_track = known_track or (lambda _t: True)
        self.reference = reference  # the measured style of the project's reference video
        self.beats_for = beats_for or (lambda _t: [])
        self.pick_track = pick_track or (lambda _m: None)
        self.scope_asset = scope_asset
        self.notes: list[str] = []
        self.said: list[tuple] = []  # things tied to spoken words, placed once the cut has settled (_place_said)
        self._people: dict[tuple[str, str], str] | None = None

    def people(self) -> dict[tuple[str, str], str]:
        """(asset id, clip person id) -> project person id ("P1" …), matched across clips by face."""
        if self._people is None:
            from ..media.people import project_people
            self._people = project_people(self.index.ordered())
        return self._people


def parse_ops(data: list[dict]) -> list[Op]:
    return OpsAdapter.validate_python(data)


def apply_ops(plan: EditPlan, ops: list[Op], ctx: Context) -> EditPlan:
    """Apply ops to a deep copy and return the new, validated plan."""
    p = plan.model_copy(deep=True)
    if not p.segments and not any(o.op in ("assemble", "set_segments") for o in ops):  # type: ignore[attr-defined]
        target = next((o.seconds for o in ops if o.op == "length"), None)  # type: ignore[attr-defined]
        if target is not None and not all(a.is_speech for a in ctx.index.ordered()):
            # "make it 30 seconds" on an empty edit means "make me a 30 s video", not "trim every whole clip"
            ops = [Assemble(op="assemble", target_seconds=target), *ops]
    structural = False
    length_target = None
    for op in ops:
        kind = op.op  # type: ignore[attr-defined]
        if kind in STRUCTURAL or kind == "length":
            auto.base_plan(p, ctx.index)
        try:
            _APPLY[kind](p, op, ctx)
        except KeyError as e:
            raise OpError(str(e).strip("'\"")) from e
        structural = structural or kind in STRUCTURAL or kind in ("remove_fillers", "remove_silences", "apply_trend",
                                                                  "match_reference")
        if kind == "length":
            length_target = op.seconds  # type: ignore[attr-defined]
        if kind == "assemble":
            length_target = p.target_duration
    if not p.segments and ops:
        auto.base_plan(p, ctx.index)
    if structural:
        auto.apply_cleanup(p, ctx.index)
    if length_target and structural or any(o.op == "length" for o in ops):  # type: ignore[attr-defined]
        auto.fit_length(p, ctx.index, length_target or p.target_duration or p.total_duration())
    if p.music.beat_sync and p.music.track and (structural or any(o.op == "music" for o in ops)):  # type: ignore
        auto.beat_snap(p, ctx.index, ctx.beats_for(p.music.track))
        if length_target and p.total_duration() > length_target + 0.3:
            auto.fit_length(p, ctx.index, length_target)
    _clamp_to_sources(p, ctx.index)
    _place_said(p, ctx)
    _place_texts(p)
    _place_layers(p)
    return EditPlan.model_validate(p.model_dump())


# ---------------------------------------------------------------- appliers

def _assemble(p: EditPlan, op: Assemble, ctx: Context) -> None:
    ids = op.asset_ids or ([ctx.scope_asset] if ctx.scope_asset else None)
    beats = ctx.beats_for(p.music.track) if (p.music.track and p.music.beat_sync) else None
    auto.assemble(p, ctx.index, op.target_seconds, strategy=op.strategy, asset_ids=ids, pace=op.pace,
                  beats=beats)


def _set_segments(p: EditPlan, op: SetSegments, ctx: Context) -> None:
    segs = []
    for it in op.segments:
        a = ctx.index.get(it.asset_id)
        end = min(it.end, a.duration) if a.kind == "video" else it.end
        if end - it.start < 0.1:
            raise OpError(f"range {it.start}-{it.end} is outside clip {a.name}")
        segs.append(Segment(id=p.new_id(), asset_id=it.asset_id, start=it.start, end=end, note=it.note))
    p.segments = segs


def _select_best(p: EditPlan, op: SelectBest, ctx: Context) -> None:
    scored = [(auto.segment_score(ctx.index, s), s) for s in p.segments]
    keep = [s for sc, s in scored if sc >= op.min_score]
    if len(keep) < max(1, len(p.segments) // 3):  # never throw away most of the edit
        keep = [s for _sc, s in sorted(scored, key=lambda x: -x[0])[:max(1, (len(p.segments) * 2) // 3)]]
        keep.sort(key=lambda s: p.segments.index(s))
    dropped = len(p.segments) - len(keep)
    p.segments = keep
    ctx.notes.append(f"dropped {dropped} weak shot(s)" if dropped else "every shot passed the quality check")


def _trim(p: EditPlan, op: Trim, ctx: Context) -> None:
    s = p.seg(op.segment)
    a = ctx.index.assets.get(s.asset_id)
    if op.start is not None:
        s.start = op.start
    if op.end is not None:
        s.end = op.end
    s.start = round(max(0.0, s.start + op.start_delta * s.speed), 3)
    s.end = round(s.end + op.end_delta * s.speed, 3)
    if a and a.kind == "video":
        if s.start >= a.duration - 0.2:
            raise OpError(f"clip {a.name[:40]} is only {a.duration:.1f}s long")
        s.end = round(min(s.end, a.duration), 3)
    if s.end - s.start < 0.2:
        raise OpError(f"that would remove all of clip {op.segment}")


def _output_to_source(p: EditPlan, t: float) -> tuple[int, float]:
    for i, (s, t0) in enumerate(p.timeline()):
        if t0 <= t < t0 + s.duration or i == len(p.segments) - 1:
            return i, min(s.end, s.start + (t - t0) * s.speed)  # during a freeze-frame: its last frame
    return len(p.segments) - 1, p.segments[-1].end


def _split_at_output(p: EditPlan, t: float) -> None:
    if t <= 0 or t >= p.total_duration():
        return
    i, src = _output_to_source(p, t)
    s = p.segments[i]
    if src - s.start < 0.05 or s.end - src < 0.05:
        return
    data = s.model_dump()
    data.update(id=p.new_id(), start=round(src, 3))  # a freeze-frame stays at the end, with the second half
    s.end = round(src, 3)
    s.hold = 0.0
    p.segments.insert(i + 1, Segment(**data))


def _segs_in_output(p: EditPlan, start: float, end: float) -> list[Segment]:
    _split_at_output(p, start)
    _split_at_output(p, end)
    return [s for s, t0 in p.timeline() if t0 >= start - 0.01 and t0 + s.duration <= end + 0.06]


def _cut_range(p: EditPlan, op: CutRange, ctx: Context) -> None:
    if op.end <= op.start:
        raise OpError("the cut must end after it starts")
    victims = _segs_in_output(p, op.start, op.end)
    if len(victims) == len(p.segments):
        raise OpError("that would cut the whole video")
    p.segments = [s for s in p.segments if s not in victims]


def _keep_range(p: EditPlan, op: KeepRange, ctx: Context) -> None:
    keep = _segs_in_output(p, op.start, op.end)
    if not keep:
        raise OpError("nothing in that range")
    p.segments = keep


def _cut_source(p: EditPlan, op: CutSource, ctx: Context) -> None:
    ctx.index.get(op.asset_id)
    auto.remove_spans(p, op.asset_id, [(op.start, op.end)], "cut on request")


def _cut_text(p: EditPlan, op: CutText, ctx: Context) -> None:
    hits = auto.find_text(ctx.index, op.text, op.asset_id or ctx.scope_asset)
    if not hits:
        raise OpError(f'I couldn\'t find "{op.text}" in the transcript')
    if not op.all:
        hits = hits[:1]
    for aid, s, e in hits:
        auto.remove_spans(p, aid, [(max(0, s - 0.05), e + 0.1)], f'removed "{op.text}"')
    ctx.notes.append(f'removed {len(hits)} occurrence(s) of "{op.text}"')


def _remove_fillers(p: EditPlan, op: RemoveFillers, ctx: Context) -> None:
    p.cleanup.fillers = op.enabled
    if op.enabled and not any(a.words for a in ctx.index.assets.values()):
        ctx.notes.append("no speech found, so there were no fillers to remove")


def _remove_silences(p: EditPlan, op: RemoveSilences, ctx: Context) -> None:
    p.cleanup.silences = op.enabled
    p.cleanup.min_pause = op.min_pause


def _reorder(p: EditPlan, op: Reorder, ctx: Context) -> None:
    picked = [p.seg(r) for r in op.order]
    rest = [s for s in p.segments if s not in picked]
    p.segments = picked + rest


def _move(p: EditPlan, op: Move, ctx: Context) -> None:
    s = p.seg(op.segment)
    p.segments.remove(s)
    p.segments.insert(min(op.to_position - 1, len(p.segments)), s)


def _swap(p: EditPlan, op: Swap, ctx: Context) -> None:
    a, b = p.seg(op.a), p.seg(op.b)
    i, j = p.segments.index(a), p.segments.index(b)
    p.segments[i], p.segments[j] = b, a


def _replace(p: EditPlan, op: Replace, ctx: Context) -> None:
    s = p.seg(op.segment)
    ctx.index.get(op.asset_id)
    i = p.segments.index(s)
    p.segments[i] = Segment(id=s.id, asset_id=op.asset_id, start=op.start, end=op.end, speed=s.speed,
                            note="replaced on request")


def _insert(p: EditPlan, op: Insert, ctx: Context) -> None:
    ctx.index.get(op.asset_id)
    p.segments.insert(min(op.position - 1, len(p.segments)),
                      Segment(id=p.new_id(), asset_id=op.asset_id, start=op.start, end=op.end, note="inserted"))


def _duplicate(p: EditPlan, op: Duplicate, ctx: Context) -> None:
    s = p.seg(op.segment)
    data = s.model_dump()
    data["id"] = p.new_id()
    p.segments.insert(p.segments.index(s) + 1, Segment(**data))


def _delete(p: EditPlan, op: Delete, ctx: Context) -> None:
    victims = [p.seg(r) for r in op.segments]
    if len(victims) >= len(p.segments):
        raise OpError("that would delete every clip")
    p.segments = [s for s in p.segments if s not in victims]


def _reframe(p: EditPlan, op: Reframe, ctx: Context) -> None:
    p.reframe.aspect = op.aspect
    p.reframe.mode = op.mode
    if op.mode == "manual":
        if op.x is None and op.y is None:
            raise OpError("a hand-placed crop needs x or y")
        p.reframe.x = op.x if op.x is not None else (p.reframe.x if p.reframe.x is not None else 0.5)
        p.reframe.y = op.y if op.y is not None else (p.reframe.y if p.reframe.y is not None else 0.5)
    else:
        p.reframe.x = p.reframe.y = None


def _captions(p: EditPlan, op: CaptionsOp, ctx: Context) -> None:
    data = op.model_dump(exclude_none=True, exclude={"op"})
    if "enabled" not in data and data:
        data["enabled"] = True  # styling captions implies you want them
    merged = p.captions.model_dump() | data
    p.captions = type(p.captions).model_validate(merged)
    if p.captions.enabled and not any(a.words for a in ctx.index.assets.values()):
        ctx.notes.append("captions are on, but I found no speech to caption")


LOOK_FIELDS = ("position", "style", "color", "accent", "background", "size", "animation", "uppercase", "icon",
               "follow", "font", "y")


def _set_look(t: TextItem, op: TextLook) -> None:
    for k in LOOK_FIELDS:
        v = getattr(op, k)
        if v is not None:
            setattr(t, k, None if (k in ("icon", "follow") and v == "none") else (v.upper() if k == "follow" else v))
    for words in (t.text, t.subtitle):
        try:
            icons.check(words)
        except ValueError as e:
            raise OpError(str(e)) from e


def _seg_id(p: EditPlan, ref: str | int) -> str:
    return p.seg(ref).id  # raises KeyError with a clear message for unknown clips


def _add_text(p: EditPlan, op: AddText, ctx: Context) -> None:
    if len(p.texts) >= MAX_TEXTS:
        raise OpError(f"a video can hold {MAX_TEXTS} texts; remove some first")
    if op.kind in ("title", "end_card"):
        p.texts = [t for t in p.texts if t.kind != op.kind]  # one title / end card at a time
    anchor = "time" if isinstance(op.at, float) else op.at
    if op.kind == "end_card" and anchor == "start":
        anchor = "end"
    start = op.at if isinstance(op.at, float) else 0.0
    t = TextItem(id=p.new_id("t"), kind=op.kind, text=op.text, subtitle=op.subtitle, start=start,
                 duration=op.duration, anchor=anchor, **KIND_LOOK[op.kind])
    if op.segment is not None:
        t.anchor, t.segment, t.offset = "segment", _seg_id(p, op.segment), op.offset
    elif op.said:
        _said(p, ctx, t, op.said, op.occurrence, op.offset)
    _set_look(t, op)
    p.texts.append(t)


def _find_text(p: EditPlan, tid: str) -> TextItem:
    t = next((t for t in p.texts if t.id == tid), None)
    if not t:
        raise OpError(f"no text {tid} (texts: {', '.join(x.id for x in p.texts) or 'none'})")
    return t


def _update_text(p: EditPlan, op: UpdateText, ctx: Context) -> None:
    t = _find_text(p, op.id)
    for k in ("text", "subtitle", "duration"):
        v = getattr(op, k)
        if v is not None:
            setattr(t, k, v)
    if op.segment is not None:
        t.anchor, t.segment, t.offset = "segment", _seg_id(p, op.segment), op.offset or 0.0
    elif op.said:
        _said(p, ctx, t, op.said, op.occurrence, op.offset or 0.0)
    elif op.at is not None:
        t.anchor, t.segment = ("time" if isinstance(op.at, float) else op.at), None
        t.start = op.at if isinstance(op.at, float) else t.start
    elif op.offset is not None and t.anchor == "segment":
        t.offset = op.offset
    _set_look(t, op)


def _text_style(p: EditPlan, op: TextStyleOp, ctx: Context) -> None:
    targets = [t for t in p.texts if (op.ids is None or t.id in op.ids) and (op.kind is None or t.kind == op.kind)]
    if op.ids:
        for tid in op.ids:
            _find_text(p, tid)
    if not targets:
        raise OpError("there is no on-screen text to change; add some with add_text first")
    for t in targets:
        _set_look(t, op)


def _remove_text(p: EditPlan, op: RemoveText, ctx: Context) -> None:
    p.texts = [t for t in p.texts if not ((op.id is None or t.id == op.id) and (op.kind is None or t.kind == op.kind))]


def _transition(p: EditPlan, op: TransitionOp, ctx: Context) -> None:
    if op.segment is not None:
        s = p.seg(op.segment)
        if p.segments.index(s) == 0:
            raise OpError("the first clip has nothing to transition from")
        s.transition_in = Transition(type=op.type, duration=op.duration or 0.4)
        return
    p.transition.type = op.type
    for s in p.segments:  # the video-wide choice wins over earlier one-off cuts
        s.transition_in = None
    if op.duration:
        p.transition.duration = op.duration


def _music(p: EditPlan, op: MusicOp, ctx: Context) -> None:
    if op.track == "none":
        p.music.track = None
        p.music.beat_sync = False
        return
    if op.track:
        if op.track.startswith("asset:"):
            ctx.index.get(op.track.split(":", 1)[1])
        elif not ctx.known_track(op.track):
            raise OpError(f"there is no track {op.track[:40]!r} in the music library")
        p.music.track = op.track
    elif op.mood or not p.music.track:
        picked = ctx.pick_track(op.mood)
        if not picked:
            raise OpError("there are no music tracks in the library yet")
        p.music.track = picked
    for k in ("volume", "duck", "beat_sync", "fade_out"):
        v = getattr(op, k)
        if v is not None:
            setattr(p.music, k, v)


def _speed(p: EditPlan, op: Speed, ctx: Context) -> None:
    if op.segment is not None:
        targets = [p.seg(op.segment)]
    elif op.start is not None and op.end is not None:
        targets = _segs_in_output(p, op.start, op.end)
    else:
        targets = list(p.segments)
    for s in targets:
        s.speed = op.factor


def _audio(p: EditPlan, op: AudioOp, ctx: Context) -> None:
    for k in ("normalize", "denoise", "voice_boost"):
        v = getattr(op, k)
        if v is not None:
            setattr(p.audio, k, v)
    targets = [p.seg(op.segment)] if op.segment is not None else (
        p.segments if (op.volume is not None or op.mute is not None) else [])
    for s in targets:
        if op.volume is not None:
            s.volume = op.volume
        if op.mute is not None:
            s.muted = op.mute


def _color(p: EditPlan, op: ColorOp, ctx: Context) -> None:
    c = p.color
    if op.preset is not None:
        c.preset = op.preset
        if not op.relative:
            c.brightness, c.contrast, c.saturation, c.warmth = 0.0, 1.0, 1.0, 0.0
    for k, lo, hi in (("brightness", -0.5, 0.5), ("contrast", 0.5, 2.0), ("saturation", 0.0, 3.0),
                      ("warmth", -1.0, 1.0)):
        v = getattr(op, k)
        if v is None:
            continue
        base = getattr(c, k)
        new = (base + v) if op.relative and k in ("brightness", "warmth") else (base * v if op.relative else v)
        setattr(c, k, round(max(lo, min(hi, new)), 3))


def _stabilize(p: EditPlan, op: Stabilize, ctx: Context) -> None:
    p.stabilize = op.enabled


def _punch_in(p: EditPlan, op: PunchIn, ctx: Context) -> None:
    p.punch_in.enabled = op.enabled
    if op.amount is not None:
        p.punch_in.amount = round(op.amount, 3)


def _length(p: EditPlan, op: Length, ctx: Context) -> None:
    p.target_duration = op.seconds


def _hook(p: EditPlan, op: Hook, ctx: Context) -> None:
    if len(p.segments) < 2:
        return
    best = max(p.segments, key=lambda s: auto.segment_score(ctx.index, s))
    if p.segments[0] is best:
        ctx.notes.append("the strongest shot already opens the video")
        return
    p.segments.remove(best)
    p.segments.insert(0, best)
    ctx.notes.append(f"opened with the strongest shot ({ctx.index.get(best.asset_id).name})")


def _split(p: EditPlan, op: Split, ctx: Context) -> None:
    for i, (s, t0) in enumerate(p.timeline()):
        if t0 < op.at < t0 + s.duration:
            cut = round(s.start + (op.at - t0) * s.speed, 3)
            if cut - s.start < 0.15 or s.end - cut < 0.15:
                raise OpError("too close to the edge of the clip to split there")
            second = s.model_copy(update={"id": p.new_id(), "start": cut, "transition_in": None})  # a freeze stays at the end
            s.end = cut
            s.hold = 0.0
            p.segments.insert(i + 1, second)
            return
    raise OpError(f"there's no clip at {op.at:.1f}s to split")


def _fix_caption(p: EditPlan, op: FixCaption, ctx: Context) -> None:
    ctx.index.get(op.asset_id)  # must be a clip of this project
    fixes = [f for f in p.captions.corrections if not (f.asset_id == op.asset_id and abs(f.t - op.t) < 0.01)]
    fixes.append(CaptionFix(asset_id=op.asset_id, t=round(op.t, 3), text=op.text.strip()))
    p.captions.corrections = fixes[-500:]


def _out_start(p: EditPlan, sid: str) -> float:
    return next(t0 for s, t0 in p.timeline() if s.id == sid)


def _freeze(p: EditPlan, op: Freeze, ctx: Context) -> None:
    if not p.segments:
        auto.base_plan(p, ctx.index)
    if op.segment is not None:
        p.seg(op.segment).hold = op.seconds
        return
    if op.at is None:
        raise OpError("say where to pause: at (seconds into the video) or segment")
    _split_at_output(p, op.at)
    # the clip that now ends at that moment holds its last frame
    s = min(p.segments, key=lambda x: abs(_out_start(p, x.id) + x.play_duration - op.at))  # type: ignore[operator]
    s.hold = op.seconds


def _spotlight(p: EditPlan, op: Spotlight, ctx: Context) -> None:
    from ..media.people import best_moment

    if not p.segments:
        auto.base_plan(p, ctx.index)
    pmap = ctx.people()
    if not pmap:
        raise OpError("I couldn't find anyone's face in this footage, so there's no one to pause on or tag.")
    wanted = {x.person.upper(): x for x in op.people}
    # person -> (segment id, source time of their clearest moment): their first proper appearance in the edit (on
    # screen for 1.5 s or more), else the longest one, so a pause never lands on a split-second glimpse
    seen: dict[str, list[tuple[str, float, float]]] = {}
    for s, _t0 in p.timeline():
        a = ctx.index.assets.get(s.asset_id)
        for person in (a.people or []) if a else []:
            pid = pmap.get((s.asset_id, person.id))
            if not pid or (wanted and pid not in wanted) or person.screen_time < 2.0:
                continue
            m = best_moment(person, s.start, s.end)
            if m is not None:
                shown = sum(max(0.0, min(tr.end, s.end) - max(tr.start, s.start)) for tr in person.tracks)
                seen.setdefault(pid, []).append((s.id, m, shown))
    first: dict[str, tuple[str, float]] = {}
    for pid, cands in seen.items():
        good = [c for c in cands if c[2] >= 1.5]
        sid, m, _ = good[0] if good else max(cands, key=lambda c: c[2])
        first[pid] = (sid, m)
    if not first:
        who = ", ".join(wanted) or "anyone"
        raise OpError(f"{who} isn't on screen long enough in the current edit to pause on.")
    if op.tag:
        unnamed = [pid for pid in first if not (wanted.get(pid) and wanted[pid].name.strip())]
        if unnamed:
            raise OpError(f"name tags need a name for {', '.join(sorted(unnamed))}: ask who they are, or pass "
                          "people=[{person, name}] (only the people you know)")
    p.texts = [t for t in p.texts if t.follow not in first]  # a new spotlight replaces the old tags
    order = sorted(first.items(), key=lambda kv: _out_start(p, kv[1][0]) + (kv[1][1] - p.seg(kv[1][0]).start))
    for pid, (sid, moment) in order:
        s = p.seg(sid)
        at = _out_start(p, sid) + (moment - s.start) / s.speed
        if op.pause > 0:
            _split_at_output(p, at)
            s = min(p.segments, key=lambda x: abs(_out_start(p, x.id) + x.play_duration - at))
            s.hold = op.pause
        if not op.tag:
            continue
        pn = wanted[pid]
        lead = min(1.0, s.play_duration)  # the tag arrives a moment before the pause
        t = TextItem(id=p.new_id("t"), kind="lower_third", text=pn.name.strip(), subtitle=pn.subtitle.strip(),
                     anchor="segment", segment=s.id, offset=round(max(0.0, s.play_duration - lead), 3),
                     duration=round(lead + op.pause + 1.2 if op.pause > 0 else op.tag_seconds, 3),
                     style="button", animation="fade", size="m", color="#0B0B0C", background="#FFFFFF", follow=pid)
        _set_look(t, op)
        p.texts.append(t)


def _watermark(p: EditPlan, op: WatermarkOp, ctx: Context) -> None:
    p.watermark.enabled = op.enabled
    if op.position:
        p.watermark.position = op.position
    if op.size:
        p.watermark.size = op.size


# a graphic's natural place and length when the request doesn't say: (y, seconds)
ELEMENT_DEFAULTS = {"notification": (.13, 3.0), "profile_card": (.16, 3.5), "subscribe": (.66, 3.5), "comment": (.2, 4.0),
                    "lower_third": (.68, 3.5), "hud_stat": (.14, 5.0), "tier_list": (.5, 10.0), "ranked": (.45, 6.0),
                    "checklist": (.45, 5.0), "steps": (.45, 6.0), "line_chart": (.42, 4.5), "bar_chart": (.42, 4.5),
                    "timeline": (.42, 4.5), "title_reveal": (.34, 2.5), "chat_bubble": (.4, 5.0), "poll": (.42, 4.5),
                    "ticker": (.74, 6.0), "scoreboard": (.12, 4.0), "confetti": (.5, 3.0), "burst": (.5, 2.0)}
ELEMENT_ACCENT = {"arrow": "#FF3B30", "circle": "#FF3B30", "callout": "#FFD43B", "burst": "#FF3B5C"}
POS_Y = {"top": .13, "upper": .28, "center": .45, "lower": .62, "bottom": .72}


def _place_op(target, op, p: EditPlan) -> None:
    """Timing shared by adding and updating a graphic."""
    if op.segment is not None:
        target.anchor, target.segment = "segment", _seg_id(p, op.segment)
        if op.offset is not None:
            target.offset = op.offset
    elif op.at is not None:
        target.segment = None
        target.anchor = op.at if isinstance(op.at, str) else "time"
        if not isinstance(op.at, str):
            target.start = float(op.at)


def _set_element(e: Element, op) -> None:
    for k in ("x", "y", "scale", "accent", "color", "background", "sound"):
        v = getattr(op, k)
        if v is not None:
            setattr(e, k, None if (k == "sound" and v == "none") else v)
    if op.position:
        e.y = POS_Y[op.position]
    if op.follow is not None:
        e.follow = None if op.follow == "none" else op.follow.upper()
    if e.sound and e.sound not in sfx_lib.load():
        raise OpError(_no_sound(e.sound))
    if op.duration is not None:
        e.duration = op.duration


def _no_sound(name: str) -> str:
    return f"there is no sound {name[:24]!r} (sounds: {', '.join(sfx_lib.load())})"


def _add_element(p: EditPlan, op: AddElement, ctx: Context) -> None:
    if len(p.elements) >= el.MAX_ELEMENTS:
        raise OpError(f"a video can hold {el.MAX_ELEMENTS} graphics; remove some first")
    if op.kind not in el.KINDS:
        raise OpError(f"there is no graphic {op.kind[:30]!r} (kinds: {', '.join(el.KINDS)})")
    try:
        props = el.validate_props(op.kind, op.props)
    except ValueError as e:
        raise OpError(f"{op.kind}: {str(e)[:300]}") from e
    y, seconds = ELEMENT_DEFAULTS.get(op.kind, (.45, 3.0))
    item = Element(id=p.new_id("e"), kind=op.kind, props=props, y=y, duration=seconds,
                   accent=ELEMENT_ACCENT.get(op.kind, "#22C55E"))
    if op.kind == "lower_third":
        item.x = .42
    if op.kind == "story_bar" and op.at == "start":
        item.anchor = "whole"
    else:
        item.anchor = "start"
        _place_op(item, op, p)
        if op.said and op.segment is None:
            _said(p, ctx, item, op.said, op.occurrence, op.offset)
    _set_element(item, op)
    p.elements.append(item)


def _find_element(p: EditPlan, eid: str) -> Element:
    e = next((x for x in p.elements if x.id == eid), None)
    if not e:
        raise OpError(f"no graphic {eid} (graphics: {', '.join(x.id for x in p.elements) or 'none'})")
    return e


def _update_element(p: EditPlan, op: UpdateElement, ctx: Context) -> None:
    e = _find_element(p, op.id)
    if op.props:
        try:
            e.props = el.validate_props(e.kind, {**e.props, **op.props})
        except ValueError as err:
            raise OpError(f"{e.kind}: {str(err)[:300]}") from err
    _place_op(e, op, p)
    if op.said and op.segment is None:
        _said(p, ctx, e, op.said, op.occurrence, op.offset or 0.0)
    _set_element(e, op)


def _remove_element(p: EditPlan, op: RemoveElement, ctx: Context) -> None:
    p.elements = [e for e in p.elements if not ((op.id is None or e.id == op.id) and (op.kind is None or e.kind == op.kind))]
    gone = {e.id for e in p.elements}
    p.sfx = [c for c in p.sfx if c.anchor != "element" or c.ref in gone]


def _clip_fx(p: EditPlan, op: ClipFxOp, ctx: Context) -> None:
    if op.segment is not None:
        targets = [p.seg(op.segment)]
    elif op.segments:
        targets = [p.seg(r) for r in op.segments]
    elif op.start is not None and op.end is not None:
        if op.end <= op.start:
            raise OpError("the range must end after it starts")
        targets = _segs_in_output(p, op.start, op.end)
    else:
        targets = list(p.segments)
    if not targets:
        raise OpError("no clips in that range")
    for s in targets:
        if op.motion is not None:
            s.motion = op.motion
        if op.amount is not None:
            s.motion_amount = op.amount
        if op.fx is not None:
            s.fx = list(op.fx)
        if op.add_fx:
            s.fx = list(dict.fromkeys([*s.fx, *op.add_fx]))[:6]
        if op.look is not None:
            s.look = None if op.look == "none" else op.look


def _auto_motion(p: EditPlan, op: AutoMotion, ctx: Context) -> None:
    amount = {"subtle": .6, "strong": 1.3}.get(op.style, 1.0)
    moves = ["push_in", "pull_out", "push_in", "pan_left", "push_in", "pan_right"]
    for i, s in enumerate(p.segments):
        if op.style == "off":
            s.motion = "none"
        elif s.motion == "none":
            s.motion, s.motion_amount = moves[i % len(moves)], amount


def _add_overlay(p: EditPlan, op: AddOverlay, ctx: Context) -> None:
    if len(p.overlays) >= MAX_OVERLAYS:
        raise OpError(f"a video can hold {MAX_OVERLAYS} b-roll layers; remove some first")
    a = ctx.index.get(op.asset_id)
    if a.kind not in ("video", "image"):
        raise OpError("only video clips and photos can go on the b-roll layer")
    end = min(op.end, a.duration) if a.kind == "video" else op.end
    if end - op.start < 0.2:
        raise OpError(f"range {op.start}-{op.end} is outside clip {a.name}")
    o = Overlay(id=p.new_id("o"), asset_id=op.asset_id, src_start=op.start, src_end=end, start=op.at or 0.0,
                layout=op.layout, size=op.size, volume=op.volume, speed=op.speed)
    if op.segment is not None:
        o.anchor, o.segment, o.offset = "segment", _seg_id(p, op.segment), op.offset
    elif op.said:
        _said(p, ctx, o, op.said, op.occurrence, op.offset)
    p.overlays.append(o)


def _remove_overlay(p: EditPlan, op: RemoveOverlay, ctx: Context) -> None:
    p.overlays = [o for o in p.overlays if op.id is not None and o.id != op.id]


def _sfx(p: EditPlan, op: SfxOp, ctx: Context) -> None:
    if op.sound not in sfx_lib.load():
        raise OpError(_no_sound(op.sound))
    if len(p.sfx) >= MAX_SFX:
        raise OpError(f"a video can hold {MAX_SFX} sound effects; remove some first")
    c = SfxCue(id=p.new_id("x"), sound=op.sound, start=op.at or 0.0, offset=op.offset, volume=op.volume)
    if op.segment is not None:
        c.anchor, c.ref = "segment", _seg_id(p, op.segment)
    elif op.element:
        _find_element(p, op.element)
        c.anchor, c.ref = "element", op.element
    elif op.text:
        _find_text(p, op.text)
        c.anchor, c.ref = "text", op.text
    elif op.said:
        _said(p, ctx, c, op.said, op.occurrence, op.offset)
    elif op.at is None:
        raise OpError("say when: at (seconds), segment, element, text or said (spoken words)")
    p.sfx.append(c)


def _voiceover(p: EditPlan, op: VoiceoverOp, ctx: Context) -> None:
    if not ctx.voice_allowed:
        raise OpError(VOICE_UPSELL)
    text = " ".join(op.text.split())
    if op.id is not None:
        v = next((v for v in p.voiceover if v.id == op.id), None)
        if v is None:
            raise OpError(f"there's no voiceover line {op.id}")
        if text != v.text:
            v.text, v.audio, v.duration = text, "", 0.0
    else:
        if len(p.voiceover) >= MAX_VOICE_LINES:
            raise OpError(f"a video can hold {MAX_VOICE_LINES} voiceover lines; remove some first")
        prev = p.voiceover[-1].voice if p.voiceover else "aria"  # one narrator unless asked otherwise
        v = VoiceLine(id=p.new_id("v"), text=text, voice=prev, start=op.at or 0.0, offset=op.offset)
        if op.segment is not None:
            v.anchor, v.ref = "segment", _seg_id(p, op.segment)
        elif op.said:
            _said(p, ctx, v, op.said, op.occurrence, op.offset)
        elif op.at is None:
            v.start = round(max((x.start + (x.duration or len(x.text) / 15) for x in p.voiceover), default=0.0), 3)
        p.voiceover.append(v)
    if op.voice and op.voice != v.voice:
        v.voice, v.audio, v.duration = op.voice, "", 0.0
    if op.volume is not None:
        v.volume = op.volume
    if op.duck is not None:
        v.duck = op.duck
    if sum(len(x.text) for x in p.voiceover) > MAX_VOICE_CHARS:
        raise OpError(f"that's more than {MAX_VOICE_CHARS:,} characters of voiceover for one video; shorten the script")


def _remove_voiceover(p: EditPlan, op: RemoveVoiceover, ctx: Context) -> None:
    if op.id is not None and not any(v.id == op.id for v in p.voiceover):
        raise OpError(f"there's no voiceover line {op.id}")
    p.voiceover = [v for v in p.voiceover if op.id is not None and v.id != op.id]


def _remove_sfx(p: EditPlan, op: RemoveSfx, ctx: Context) -> None:
    p.sfx = [c for c in p.sfx if op.id is not None and c.id != op.id]


ARRIVAL_SOUND = {"notification": "notification", "subscribe": "click", "profile_card": "swipe", "price_tag": "cash",
                 "counter": "tick", "confetti": "success", "line_chart": "riser", "bar_chart": "swipe", "arrow": "swipe",
                 "circle": "swipe", "title_reveal": "impact", "comment": "pop", "chat_bubble": "pop", "censor": "buzzer"}


def _auto_sfx(p: EditPlan, op: AutoSfx, ctx: Context) -> None:
    if op.on == "off":
        p.sfx = []
        return
    made = 0
    if op.on in ("cuts", "both"):
        taken = {c.ref for c in p.sfx if c.anchor == "segment"}
        # a whoosh on every cut of a fast edit is noise: only cuts between different shots, at least 1.5 s apart
        last = -9.0
        for i, (s, t0) in enumerate(p.timeline()):
            if i == 0 or s.id in taken or t0 - last < 1.5 or s.asset_id == p.segments[i - 1].asset_id:
                continue
            p.sfx.append(SfxCue(id=p.new_id("x"), sound="whoosh", anchor="segment", ref=s.id, offset=-.18, volume=op.volume))
            last = t0
            made += 1
    if op.on in ("popups", "both"):
        have = {c.ref for c in p.sfx if c.anchor in ("element", "text")}
        for e in p.elements:
            if e.id not in have and not e.sound and e.kind != "story_bar":
                p.sfx.append(SfxCue(id=p.new_id("x"), sound=ARRIVAL_SOUND.get(e.kind, "pop"), anchor="element", ref=e.id,
                                    volume=op.volume))
                made += 1
        for t in p.texts:
            if t.id not in have and t.anchor != "whole":
                p.sfx.append(SfxCue(id=p.new_id("x"), sound="pop", anchor="text", ref=t.id, volume=op.volume * .8))
                made += 1
    p.sfx = p.sfx[:MAX_SFX]
    if not made:
        ctx.notes.append("there were no new cuts or popups to add sounds to")


def _add_scene(p: EditPlan, op: AddScene, ctx: Context) -> None:
    s = Segment(id=p.new_id(), asset_id=CARD, start=0.0, end=op.seconds, bg=op.bg, note="generated scene")
    p.segments.insert(min((op.position or len(p.segments) + 1) - 1, len(p.segments)), s)


def _finish_look(p: EditPlan, op: FinishLook, ctx: Context) -> None:
    for k in ("grain", "vignette", "letterbox", "sharpen"):
        v = getattr(op, k)
        if v is not None:
            setattr(p.finish, k, v)


def _speed_ramp(p: EditPlan, op: SpeedRamp, ctx: Context) -> None:
    s = p.seg(op.segment)
    if s.src_duration < 0.6:
        raise OpError("that clip is too short to ramp")
    n = max(2, min(op.steps, int(s.src_duration / 0.25)))
    i = p.segments.index(s)
    pieces = []
    for k in range(n):
        a, b = s.start + s.src_duration * k / n, s.start + s.src_duration * (k + 1) / n
        data = s.model_dump()
        data.update(id=s.id if k == 0 else p.new_id(), start=round(a, 3), end=round(b, 3),
                    speed=round(op.start_speed + (op.end_speed - op.start_speed) * k / (n - 1), 3),
                    hold=s.hold if k == n - 1 else 0.0, transition_in=data["transition_in"] if k == 0 else
                    {"type": "cut", "duration": 0.4})
        pieces.append(Segment(**data))
    p.segments[i:i + 1] = pieces


def _apply_trend(p: EditPlan, op: ApplyTrend, ctx: Context) -> None:
    from . import trends

    recipe = trends.TRENDS.get(op.id)
    if not recipe:
        raise OpError(f"there is no trend {op.id[:30]!r} (trends: {', '.join(trends.TRENDS)})")
    _run_nested(p, trends.recipe_ops(recipe, ctx.index), ctx)
    ctx.notes.append(f"styled as {recipe.name}")


def _match_reference(p: EditPlan, op: MatchReference, ctx: Context) -> None:
    from . import trends

    if not ctx.reference:
        raise OpError("this project has no reference video yet: upload one with “Use as style reference”")
    _run_nested(p, trends.dna_ops(ctx.reference, ctx.index, op.strength), ctx)
    ctx.notes.append("matched the reference video's style")


def _run_nested(p: EditPlan, ops_data: list[dict], ctx: Context) -> None:
    for o in parse_ops(ops_data):
        if o.op in STRUCTURAL or o.op == "length":  # type: ignore[attr-defined]
            auto.base_plan(p, ctx.index)
        _APPLY[o.op](p, o, ctx)  # type: ignore[attr-defined]


_APPLY: dict[str, Callable] = {
    "assemble": _assemble, "set_segments": _set_segments, "select_best": _select_best, "trim": _trim,
    "cut_range": _cut_range, "keep_range": _keep_range, "cut_source": _cut_source, "cut_text": _cut_text,
    "remove_fillers": _remove_fillers, "remove_silences": _remove_silences, "reorder": _reorder, "move": _move,
    "swap": _swap, "replace": _replace, "insert": _insert, "duplicate": _duplicate, "delete": _delete,
    "reframe": _reframe, "captions": _captions, "add_text": _add_text, "update_text": _update_text,
    "text_style": _text_style, "remove_text": _remove_text, "transition": _transition, "music": _music, "speed": _speed, "audio": _audio,
    "color": _color, "stabilize": _stabilize, "length": _length, "hook": _hook, "split": _split,
    "fix_caption": _fix_caption, "watermark": _watermark, "punch_in": _punch_in, "freeze": _freeze,
    "spotlight": _spotlight, "add_element": _add_element, "update_element": _update_element,
    "remove_element": _remove_element, "clip_fx": _clip_fx, "auto_motion": _auto_motion, "add_overlay": _add_overlay,
    "remove_overlay": _remove_overlay, "sfx": _sfx, "remove_sfx": _remove_sfx, "voiceover": _voiceover, "remove_voiceover": _remove_voiceover, "auto_sfx": _auto_sfx,
    "add_scene": _add_scene, "finish_look": _finish_look, "speed_ramp": _speed_ramp, "apply_trend": _apply_trend,
    "match_reference": _match_reference,
}


# ---------------------------------------------------------------- post-processing

def said_at(p: EditPlan, index: FootageIndex, phrase: str, nth: int = 1) -> tuple[str, float, float]:
    """Where a phrase is spoken in the edit: (clip id, seconds into that clip, output time). Case and punctuation
    don't matter; caption corrections count as the words too."""
    from ..render.captions import output_word_refs

    want = [auto.norm_word(w) for w in phrase.split() if auto.norm_word(w)]
    if not want:
        raise OpError("said needs at least one word")
    refs = output_word_refs(p, index)
    hits: list[int] = []
    for key in ("original", "text"):
        words = [auto.norm_word(r[key]) for r in refs]
        hits = [i for i in range(len(words) - len(want) + 1) if words[i:i + len(want)] == want]
        if hits:
            break
    if not hits:
        raise OpError(f'"{phrase[:60]}" isn\'t spoken in the edit as it stands: check the exact words with find_moments or '
                      "read_transcript, or give a time instead")
    if nth > len(hits):
        raise OpError(f'"{phrase[:60]}" is said {len(hits)} time(s) in the edit, not {nth}')
    r = refs[hits[nth - 1]]
    t0 = next(t for s, t in p.timeline() if s.id == r["segment"])
    return r["segment"], max(0.0, r["start"] - t0), r["start"]


def _said(p: EditPlan, ctx: Context, target, phrase: str, nth: int, extra: float) -> None:
    """Tie a text, graphic, sound or b-roll to spoken words. It's placed after the cut has settled; when the edit
    already has clips, a phrase that isn't in it fails here, on its own op."""
    if p.segments:
        said_at(p, ctx.index, phrase, nth)
    ctx.said.append((target, phrase, nth, extra))


def _place_said(p: EditPlan, ctx: Context) -> None:
    for target, phrase, nth, extra in ctx.said:
        sid, into, _t = said_at(p, ctx.index, phrase, nth)
        offset = round(min(600.0, max(0.0, into + extra)), 3)
        if isinstance(target, (SfxCue, VoiceLine)):
            target.anchor, target.ref, target.offset = "segment", sid, offset
        else:  # it rides with that clip from here on, like anything tied to a clip
            target.anchor, target.segment, target.offset = "segment", sid, offset
    ctx.said = []

def _clamp_to_sources(p: EditPlan, index: FootageIndex) -> None:
    for s in p.segments:
        a = index.assets.get(s.asset_id)
        if a and a.kind == "video":
            s.end = round(min(s.end, a.duration), 3)
            s.start = round(min(s.start, max(0.0, s.end - 0.1)), 3)
    p.segments = [s for s in p.segments if s.end - s.start >= 0.1]


def _place_texts(p: EditPlan) -> None:
    total = p.total_duration()
    starts = {s.id: (t0, s.duration) for s, t0 in p.timeline()}
    for t in p.texts:
        if t.anchor == "segment":
            if t.segment in starts:  # follows its clip; a deleted clip leaves the text where it last was
                t0, seg_dur = starts[t.segment]
                t.start = round(t0 + min(t.offset, max(0.0, seg_dur - 0.5)), 3)
            else:
                t.anchor, t.segment = "time", None
        elif t.anchor == "start":
            t.start = 0.0
        elif t.anchor == "end":
            t.start = round(max(0.0, total - t.duration), 3)
        elif t.anchor == "whole":
            t.start, t.duration = 0.0, max(0.5, total)
        if total:
            t.duration = round(min(t.duration, max(0.5, total - t.start)), 3)


def _place_layers(p: EditPlan) -> None:
    """Graphics, b-roll and sounds follow what they're tied to, like texts do."""
    total = p.total_duration()
    starts = {s.id: t0 for s, t0 in p.timeline()}
    for e in p.elements:
        if e.anchor == "segment":
            if e.segment in starts:
                e.start = round(starts[e.segment] + e.offset, 3)
            else:
                e.anchor, e.segment = "time", None
        elif e.anchor == "start":
            e.start = 0.0
        elif e.anchor == "end":
            e.start = round(max(0.0, total - e.duration), 3)
        elif e.anchor == "whole":
            e.start, e.duration = 0.0, max(0.3, total)
        if total:
            e.duration = round(min(e.duration, max(0.3, total - e.start)), 3)
    for o in p.overlays:
        if o.anchor == "segment":
            if o.segment in starts:
                o.start = round(starts[o.segment] + o.offset, 3)
            else:
                o.anchor, o.segment = "time", None
    p.overlays = [o for o in p.overlays if o.start < total or not total]
    kept = []
    texts = {t.id: t.start for t in p.texts}
    graphics = {e.id: e.start for e in p.elements}
    for c in p.sfx:
        base = {"segment": starts, "element": graphics, "text": texts}.get(c.anchor)
        if base is None:
            kept.append(c)
        elif c.ref in base:
            c.start = round(max(0.0, base[c.ref] + c.offset), 3)
            kept.append(c)
    p.sfx = kept
    voice = []
    for v in p.voiceover:
        if v.anchor == "segment":
            if v.ref not in starts:  # its clip was cut: drop the line rather than speak over the wrong shot
                continue
            v.start = round(max(0.0, starts[v.ref] + v.offset), 3)
        if not total or v.start < total:
            voice.append(v)
    p.voiceover = voice


# ---------------------------------------------------------------- did an edit change anything you can see?

def visible(plan: EditPlan, index: FootageIndex) -> dict:
    """The parts of a plan that change the picture or the sound. Caption settings don't count when there is no
    speech in the edit (they draw nothing)."""
    d = plan.model_dump(exclude={"next_id", "schema_version", "target_duration"})
    used = {s.asset_id for s in plan.segments}
    if not any(index.assets[a].words for a in used if a in index.assets):
        d.pop("captions")
    return d


def no_visible_change(old: EditPlan, new: EditPlan, ops: list[Op], index: FootageIndex) -> str | None:
    """None if the edit changes what you see or hear; otherwise why not, written for the AI and the user alike."""
    if visible(old, index) != visible(new, index):
        return None
    why = "Those changes wouldn't change anything you can see or hear."
    if any(o.op == "captions" for o in ops) and "captions" not in visible(new, index):  # type: ignore[attr-defined]
        why += " The footage has no speech, so caption settings show nothing."
        if new.texts:
            listed = ", ".join(f'{t.id} "{t.text[:30]}"' for t in new.texts[:8])
            why += f" The words on screen are the on-screen texts ({listed}): change those with text_style or update_text."
    return why


CAPTION_TO_TEXT_STYLE = {"bold": "bold", "pop": "bold", "boxed": "box", "minimal": "minimal", "clean": "minimal",
                         "karaoke": "bold"}


def captions_as_text_ops(ops: list[Op]) -> list[Op]:
    """"Captions at the bottom" on footage without speech means the on-screen texts: the same request as text_style."""
    out: list[Op] = []
    for o in ops:
        if o.op != "captions":  # type: ignore[attr-defined]
            out.append(o)
            continue
        look = {"position": {"middle": "center"}.get(o.position, o.position) if o.position else None,  # type: ignore
                # "make them cyan" sets the caption highlight; on plain text the colour is the text colour
                "color": o.color or o.highlight, "accent": o.highlight if o.color else None,  # type: ignore
                "size": o.size, "uppercase": o.uppercase,  # type: ignore
                "style": CAPTION_TO_TEXT_STYLE.get(o.style) if o.style else None,  # type: ignore
                "animation": "pop" if o.style == "pop" else None}  # type: ignore
        look = {k: v for k, v in look.items() if v is not None}
        if look:
            out.append(TextStyleOp(op="text_style", **look))
    return out
