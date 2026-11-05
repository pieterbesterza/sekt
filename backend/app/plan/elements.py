"""Graphic elements: animated pieces drawn on top of the video (a growth graph that climbs, a counter that ticks up, a
tier board that fills in, a subscribe card, arrows, confetti...). Each kind has a small validated set of fields; the
drawing is in render/motion.py. `custom` is a tiny scene language (shapes, text, icons, keyframes) so the AI can build
graphics no template covers. It's data, never code: everything here is checked and capped.
"""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator

from ..render import icons
from .schema_base import hex_color

MAX_ELEMENTS = 60
MAX_LAYERS = 40


class P(BaseModel):
    model_config = ConfigDict(extra="forbid")


Label = Field("", max_length=60)
Short = Field("", max_length=24)


def _icon(v: str | None) -> str | None:
    if v in (None, ""):
        return None
    v = v.strip(":")
    icons.check(f":{v}:")
    return v


class Point(P):
    label: str = Field("", max_length=24)
    value: float


class LineChart(P):
    """A line that draws itself upwards; the end value counts up beside the tip."""
    title: str = Label
    points: list[float] = Field(min_length=2, max_length=40)
    labels: list[str] = Field(default_factory=list, max_length=40)
    prefix: str = Field("", max_length=4)
    suffix: str = Field("", max_length=8)
    area: bool = True


class BarChart(P):
    title: str = Label
    bars: list[Point] = Field(min_length=1, max_length=10)
    prefix: str = Field("", max_length=4)
    suffix: str = Field("", max_length=8)
    horizontal: bool = False
    highlight: int | None = Field(None, ge=0, le=9)  # which bar wears the accent colour (default: the last)


class Donut(P):
    value: float = Field(ge=0, le=100)  # percent
    label: str = Label
    suffix: str = Field("%", max_length=4)


class Counter(P):
    """A big number ticking up to its value."""
    value: float
    start: float = 0
    prefix: str = Field("", max_length=4)
    suffix: str = Field("", max_length=8)
    label: str = Label
    decimals: int = Field(0, ge=0, le=2)
    panel: bool = True  # on a digital-display panel; False: bare number


class ProgressBar(P):
    value: float = Field(ge=0, le=100)
    label: str = Label
    suffix: str = Field("%", max_length=4)


class Gauge(P):
    """A half-circle dial with a needle swinging to the value."""
    value: float
    min: float = 0
    max: float = 100
    label: str = Label
    suffix: str = Field("", max_length=8)


class StatCard(P):
    value: str = Field(min_length=1, max_length=16)
    label: str = Label
    delta: str = Field("", max_length=12)  # "+24%"
    icon: str | None = None
    _i = field_validator("icon")(classmethod(lambda cls, v: _icon(v)))


class Comparison(P):
    """Two sides, A vs B, with the bars growing to their values."""
    left: str = Field(min_length=1, max_length=20)
    right: str = Field(min_length=1, max_length=20)
    left_value: float = Field(ge=0)
    right_value: float = Field(ge=0)
    prefix: str = Field("", max_length=4)
    suffix: str = Field("", max_length=8)
    title: str = Label


class TierRow(P):
    tier: str = Field(min_length=1, max_length=3)
    items: list[str] = Field(default_factory=list, max_length=6)


class TierList(P):
    """A ranking board that fills in as the video goes: each item lands in its row at `reveal` seconds from the start
    of the board (spread evenly when empty)."""
    title: str = Label
    rows: list[TierRow] = Field(min_length=1, max_length=6)
    reveal: list[float] = Field(default_factory=list, max_length=36)


class Ranked(P):
    """A numbered leaderboard, revealed from the last place up."""
    title: str = Label
    items: list[str] = Field(min_length=1, max_length=8)
    values: list[str] = Field(default_factory=list, max_length=8)


class Checklist(P):
    title: str = Label
    items: list[str] = Field(min_length=1, max_length=7)
    cross: bool = False  # crosses instead of ticks


class Steps(P):
    """Numbered steps appearing one by one."""
    title: str = Label
    items: list[str] = Field(min_length=1, max_length=6)


class Timeline(P):
    items: list[Point] = Field(min_length=2, max_length=6)  # label = when, value unused
    captions: list[str] = Field(default_factory=list, max_length=6)


class ProfileCard(P):
    """A channel or account card sliding in, with the count and a follow button."""
    name: str = Field(min_length=1, max_length=28)
    handle: str = Field("", max_length=28)
    count: str = Field("", max_length=16)  # "62M subscribers"
    button: str = Field("Follow", max_length=12)
    verified: bool = False


class Subscribe(P):
    """A subscribe/follow button that gets clicked, with like and bell."""
    label: str = Field("Subscribe", max_length=14)
    done: str = Field("Subscribed", max_length=14)


class Notification(P):
    app: str = Field("", max_length=20)
    title: str = Field(min_length=1, max_length=40)
    body: str = Field("", max_length=80)
    icon: str | None = "notifications"
    _i = field_validator("icon")(classmethod(lambda cls, v: _icon(v)))


class ChatBubble(P):
    messages: list[str] = Field(min_length=1, max_length=5)  # alternate sides
    sender: str = Field("", max_length=20)


class Comment(P):
    """A viewer comment popping up, as when a video replies to one."""
    user: str = Field(min_length=1, max_length=24)
    text: str = Field(min_length=1, max_length=100)
    likes: str = Field("", max_length=8)


class Poll(P):
    question: str = Field(min_length=1, max_length=60)
    options: list[Point] = Field(min_length=2, max_length=4)  # label + percent


class Rating(P):
    stars: float = Field(ge=0, le=5)
    label: str = Label


class PriceTag(P):
    price: str = Field(min_length=1, max_length=12)
    was: str = Field("", max_length=12)
    label: str = Field("", max_length=24)


class Arrow(P):
    """A hand-placed arrow pointing at something: it pops in and nudges. Point it at (x, y) of the element."""
    direction: Literal["up", "down", "left", "right", "up_left", "up_right", "down_left", "down_right"] = "down"
    label: str = Field("", max_length=30)


class Circle(P):
    """A hand-drawn circle around something."""
    ratio: float = Field(1.0, ge=.4, le=2.5)


class Callout(P):
    """A line from a dot to a label."""
    label: str = Field(min_length=1, max_length=40)
    side: Literal["left", "right"] = "right"


class Countdown(P):
    seconds: int = Field(3, ge=1, le=60)
    label: str = Label


class Confetti(P):
    amount: Literal["s", "m", "l"] = "m"


class Burst(P):
    """Icons bursting outwards (hearts, money, likes)."""
    icon: str = "favorite"
    count: int = Field(14, ge=3, le=40)
    _i = field_validator("icon")(classmethod(lambda cls, v: _icon(v) or "favorite"))


class HudStat(P):
    """A small live readout (heart rate, speed, score) that can ride on a person: value moves through `values`."""
    values: list[float] = Field(min_length=1, max_length=30)
    suffix: str = Field("", max_length=8)
    icon: str | None = "favorite"
    label: str = Field("", max_length=16)
    _i = field_validator("icon")(classmethod(lambda cls, v: _icon(v)))


class MapPin(P):
    label: str = Field(min_length=1, max_length=30)
    sublabel: str = Field("", max_length=30)


class Quote(P):
    text: str = Field(min_length=1, max_length=140)
    author: str = Field("", max_length=40)


class TitleReveal(P):
    """Big words landing one at a time; *words* wear the accent colour."""
    text: str = Field(min_length=1, max_length=70)
    kicker: str = Field("", max_length=30)
    font: Literal["montserrat", "anton", "bebas", "serif", "marker"] = "anton"


class LowerThird(P):
    name: str = Field(min_length=1, max_length=30)
    role: str = Field("", max_length=40)


class Ticker(P):
    text: str = Field(min_length=1, max_length=120)
    label: str = Field("", max_length=12)


class Scoreboard(P):
    left: str = Field(min_length=1, max_length=14)
    right: str = Field(min_length=1, max_length=14)
    left_score: int = Field(0, ge=0, le=9999)
    right_score: int = Field(0, ge=0, le=9999)


class Censor(P):
    """A black bar or mosaic block over something. Size it with width and height."""
    label: str = Field("", max_length=14)
    width: float = Field(40, ge=2, le=100)  # percent of the frame
    height: float = Field(8, ge=2, le=100)


class StoryBar(P):
    """A thin progress bar running along the edge for the whole video."""
    edge: Literal["top", "bottom"] = "top"


class Key(P):
    t: float = Field(ge=0, le=60)  # seconds from the element's start
    x: float | None = Field(None, ge=-100, le=200)
    y: float | None = Field(None, ge=-100, le=200)
    scale: float | None = Field(None, ge=0, le=10)
    rotate: float | None = Field(None, ge=-1440, le=1440)
    opacity: float | None = Field(None, ge=0, le=1)
    trim: float | None = Field(None, ge=0, le=1)  # how much of a line is drawn


class Layer(P):
    """One thing in a custom element. Coordinates are 0-100 of the element's box."""
    shape: Literal["rect", "circle", "line", "path", "text", "icon"]
    x: float = Field(50, ge=-100, le=200)
    y: float = Field(50, ge=-100, le=200)
    w: float = Field(20, ge=0, le=300)
    h: float = Field(20, ge=0, le=300)
    radius: float = Field(0, ge=0, le=100)
    points: list[tuple[float, float]] = Field(default_factory=list, max_length=60)  # path / line, 0-100
    smooth: bool = False
    fill: str | None = None
    fill2: str | None = None  # gradient to this colour
    stroke: str | None = None
    stroke_width: float = Field(0, ge=0, le=30)
    text: str = Field("", max_length=80)
    size: float = Field(8, ge=1, le=60)  # text and icon size
    font: Literal["montserrat", "anton", "bebas", "serif", "marker"] = "montserrat"
    icon: str | None = None
    opacity: float = Field(1, ge=0, le=1)
    glow: float = Field(0, ge=0, le=30)
    ease: Literal["linear", "out", "in_out", "back", "bounce"] = "out"
    keys: list[Key] = Field(default_factory=list, max_length=12)
    _c = field_validator("fill", "fill2", "stroke")(classmethod(lambda cls, v: hex_color(v)))
    _i = field_validator("icon")(classmethod(lambda cls, v: _icon(v)))


class Custom(P):
    """A graphic built from layers, for anything the templates don't cover."""
    aspect: float = Field(1.0, ge=.2, le=5)  # width / height of the box
    layers: list[Layer] = Field(min_length=1, max_length=MAX_LAYERS)


KINDS: dict[str, type[P]] = {
    "line_chart": LineChart, "bar_chart": BarChart, "donut": Donut, "counter": Counter, "progress_bar": ProgressBar,
    "gauge": Gauge, "stat_card": StatCard, "comparison": Comparison, "tier_list": TierList, "ranked": Ranked,
    "checklist": Checklist, "steps": Steps, "timeline": Timeline, "profile_card": ProfileCard, "subscribe": Subscribe,
    "notification": Notification, "chat_bubble": ChatBubble, "comment": Comment, "poll": Poll, "rating": Rating,
    "price_tag": PriceTag, "arrow": Arrow, "circle": Circle, "callout": Callout, "countdown": Countdown,
    "confetti": Confetti, "burst": Burst, "hud_stat": HudStat, "map_pin": MapPin, "quote": Quote,
    "title_reveal": TitleReveal, "lower_third": LowerThird, "ticker": Ticker, "scoreboard": Scoreboard,
    "censor": Censor, "story_bar": StoryBar, "custom": Custom,
}


def validate_props(kind: str, props: dict) -> dict:
    """The element's fields, checked. Raises ValueError with what's wrong."""
    if kind not in KINDS:
        raise ValueError(f"unknown element {kind!r}")
    return TypeAdapter(KINDS[kind]).validate_python(props).model_dump(exclude_unset=False)


def fields_of(kind: str) -> dict:
    """The JSON schema of one kind, for the AI's capability lookup."""
    return KINDS[kind].model_json_schema()
