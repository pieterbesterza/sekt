"""The fixed set of edit operations. The planner (rules or LLM) may only return these; each is validated
by pydantic and applied to a copy of the plan. Nothing here touches files or runs commands."""
from __future__ import annotations

from typing import Annotated, Callable, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from . import auto
from .footage import FootageIndex
from ..render import icons
from .schema import CaptionFix, EditPlan, Segment, TextItem, hex_color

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
    mode: Literal["subject", "center", "fit"] = "subject"


class CaptionsOp(Op):
    op: Literal["captions"]
    enabled: bool | None = None
    style: Literal["bold", "clean", "boxed", "karaoke", "minimal", "pop"] | None = None
    color: str | None = None
    highlight: str | None = None
    size: Literal["s", "m", "l", "xl"] | None = None
    position: Literal["bottom", "middle", "top"] | None = None
    uppercase: bool | None = None


Position = Literal["top", "upper", "center", "lower", "bottom"]
TextStyle = Literal["bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker", "list"]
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
             "card": {"style": "bold", "animation": "pop"},
             "lower_third": {"style": "box", "animation": "slide_up", "size": "s"},
             "end_card": {"style": "statement", "animation": "pop", "size": "l"}}


class AddText(TextLook):
    op: Literal["add_text"]
    kind: TextKind = "title"
    text: str = Field(min_length=1, max_length=160)
    subtitle: str = Field("", max_length=160)
    at: Literal["start", "end"] | float = "start"
    segment: str | int | None = None  # show it while this clip plays (id like "s7" or 1-based position)
    offset: float = Field(0.0, ge=0, le=30)  # seconds into that clip
    duration: float = Field(3.0, ge=0.5, le=30)


class UpdateText(TextLook):
    op: Literal["update_text"]
    id: str
    text: str | None = Field(None, min_length=1, max_length=160)
    subtitle: str | None = Field(None, max_length=160)
    duration: float | None = Field(None, ge=0.5, le=30)
    at: Literal["start", "end"] | float | None = None
    segment: str | int | None = None
    offset: float | None = Field(None, ge=0, le=30)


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
    op: Literal["transition"]
    type: Literal["cut", "crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom"]
    duration: float | None = Field(None, ge=0.1, le=2.0)


class MusicOp(Op):
    op: Literal["music"]
    track: str | None = None  # library id or "asset:<id>"; "none" removes music
    mood: str | None = None
    volume: float | None = Field(None, ge=0, le=1.5)
    duck: bool | None = None
    beat_sync: bool | None = None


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
    FixCaption, WatermarkOp, PunchIn,
], Field(discriminator="op")]

OpsAdapter = TypeAdapter(list[AnyOp])

STRUCTURAL = {"assemble", "set_segments", "select_best", "trim", "cut_range", "keep_range", "cut_source",
              "cut_text", "reorder", "move", "swap", "replace", "insert", "duplicate", "delete", "speed", "hook",
              "split"}


class OpError(ValueError):
    pass


class NoVisibleChange(OpError):
    """The AI's ops were valid but changed nothing on screen (shown to the user as-is if the retry fails too)."""


class Context:
    """What ops need besides the plan: the footage index and a beat lookup for music tracks."""

    def __init__(self, index: FootageIndex, beats_for: Callable[[str], list[float]] | None = None,
                 pick_track: Callable[[str | None], str | None] | None = None,
                 scope_asset: str | None = None) -> None:
        self.index = index
        self.beats_for = beats_for or (lambda _t: [])
        self.pick_track = pick_track or (lambda _m: None)
        self.scope_asset = scope_asset
        self.notes: list[str] = []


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
        structural = structural or kind in STRUCTURAL or kind in ("remove_fillers", "remove_silences")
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
    _place_texts(p)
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
    s.start = round(max(0.0, s.start + op.start_delta * s.speed), 3)
    s.end = round(s.end + op.end_delta * s.speed, 3)
    if s.end - s.start < 0.2:
        raise OpError(f"that would remove all of clip {op.segment}")


def _output_to_source(p: EditPlan, t: float) -> tuple[int, float]:
    for i, (s, t0) in enumerate(p.timeline()):
        if t0 <= t < t0 + s.duration or i == len(p.segments) - 1:
            return i, s.start + (t - t0) * s.speed
    return len(p.segments) - 1, p.segments[-1].end


def _split_at_output(p: EditPlan, t: float) -> None:
    if t <= 0 or t >= p.total_duration():
        return
    i, src = _output_to_source(p, t)
    s = p.segments[i]
    if src - s.start < 0.05 or s.end - src < 0.05:
        return
    data = s.model_dump()
    data.update(id=p.new_id(), start=round(src, 3))
    s.end = round(src, 3)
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


def _captions(p: EditPlan, op: CaptionsOp, ctx: Context) -> None:
    data = op.model_dump(exclude_none=True, exclude={"op"})
    if "enabled" not in data and data:
        data["enabled"] = True  # styling captions implies you want them
    merged = p.captions.model_dump() | data
    p.captions = type(p.captions).model_validate(merged)
    if p.captions.enabled and not any(a.words for a in ctx.index.assets.values()):
        ctx.notes.append("captions are on, but I found no speech to caption")


LOOK_FIELDS = ("position", "style", "color", "accent", "background", "size", "animation", "uppercase", "icon")


def _set_look(t: TextItem, op: TextLook) -> None:
    for k in LOOK_FIELDS:
        v = getattr(op, k)
        if v is not None:
            setattr(t, k, None if (k == "icon" and v == "none") else v)
    for words in (t.text, t.subtitle):
        try:
            icons.check(words)
        except ValueError as e:
            raise OpError(str(e)) from e


def _seg_id(p: EditPlan, ref: str | int) -> str:
    return p.seg(ref).id  # raises KeyError with a clear message for unknown clips


def _add_text(p: EditPlan, op: AddText, ctx: Context) -> None:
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
    p.transition.type = op.type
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
        p.music.track = op.track
    elif op.mood or not p.music.track:
        picked = ctx.pick_track(op.mood)
        if not picked:
            raise OpError("there are no music tracks in the library yet")
        p.music.track = picked
    for k in ("volume", "duck", "beat_sync"):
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
            second = s.model_copy(update={"id": p.new_id(), "start": cut})
            s.end = cut
            p.segments.insert(i + 1, second)
            return
    raise OpError(f"there's no clip at {op.at:.1f}s to split")


def _fix_caption(p: EditPlan, op: FixCaption, ctx: Context) -> None:
    ctx.index.get(op.asset_id)  # must be a clip of this project
    fixes = [f for f in p.captions.corrections if not (f.asset_id == op.asset_id and abs(f.t - op.t) < 0.01)]
    fixes.append(CaptionFix(asset_id=op.asset_id, t=round(op.t, 3), text=op.text.strip()))
    p.captions.corrections = fixes[-500:]


def _watermark(p: EditPlan, op: WatermarkOp, ctx: Context) -> None:
    p.watermark.enabled = op.enabled
    if op.position:
        p.watermark.position = op.position
    if op.size:
        p.watermark.size = op.size


_APPLY: dict[str, Callable] = {
    "assemble": _assemble, "set_segments": _set_segments, "select_best": _select_best, "trim": _trim,
    "cut_range": _cut_range, "keep_range": _keep_range, "cut_source": _cut_source, "cut_text": _cut_text,
    "remove_fillers": _remove_fillers, "remove_silences": _remove_silences, "reorder": _reorder, "move": _move,
    "swap": _swap, "replace": _replace, "insert": _insert, "duplicate": _duplicate, "delete": _delete,
    "reframe": _reframe, "captions": _captions, "add_text": _add_text, "update_text": _update_text,
    "text_style": _text_style, "remove_text": _remove_text, "transition": _transition, "music": _music, "speed": _speed, "audio": _audio,
    "color": _color, "stabilize": _stabilize, "length": _length, "hook": _hook, "split": _split,
    "fix_caption": _fix_caption, "watermark": _watermark, "punch_in": _punch_in,
}


# ---------------------------------------------------------------- post-processing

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
        if total:
            t.duration = round(min(t.duration, max(0.5, total - t.start)), 3)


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
