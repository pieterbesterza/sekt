"""Graphics: every kind draws, stays where it was put, and bad data is refused."""
import math
import subprocess

import numpy as np
import pytest
import skia

from app.config import settings
from app.plan.elements import KINDS, validate_props
from app.plan.schema import Element
from app.render import motion

MINIMAL = {"line_chart": {"points": [1, 2]}, "bar_chart": {"bars": [{"value": 1}]}, "donut": {"value": 1},
           "counter": {"value": 1}, "progress_bar": {"value": 1}, "gauge": {"value": 1}, "stat_card": {"value": "1"},
           "comparison": {"left": "a", "right": "b", "left_value": 1, "right_value": 2},
           "tier_list": {"rows": [{"tier": "S", "items": ["x"]}]}, "ranked": {"items": ["a"]}, "checklist": {"items": ["a"]},
           "steps": {"items": ["a"]}, "timeline": {"items": [{"value": 0}, {"value": 0}]}, "profile_card": {"name": "a"},
           "subscribe": {}, "notification": {"title": "a"}, "chat_bubble": {"messages": ["a"]},
           "comment": {"user": "a", "text": "b"}, "poll": {"question": "a", "options": [{"value": 1}, {"value": 2}]},
           "rating": {"stars": 3}, "price_tag": {"price": "$1"}, "arrow": {}, "circle": {}, "callout": {"label": "a"},
           "countdown": {}, "confetti": {}, "burst": {}, "hud_stat": {"values": [1]}, "map_pin": {"label": "a"},
           "quote": {"text": "a"}, "title_reveal": {"text": "a"}, "lower_third": {"name": "a"}, "ticker": {"text": "a"},
           "scoreboard": {"left": "a", "right": "b"}, "censor": {}, "story_bar": {},
           "custom": {"layers": [{"shape": "rect", "fill": "#FF0000"}]}}


def element(kind: str, **kw) -> Element:
    return Element(id="e1", kind=kind, props=validate_props(kind, MINIMAL[kind]), duration=2.0, **kw)


def test_every_kind_has_a_test_shape_and_a_drawing():
    assert set(MINIMAL) == set(KINDS) == set(motion.DRAW)


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_every_kind_draws_something(kind):
    for w, h in ((540, 960), (960, 540)):
        arr, _box = motion.frame_rgba(element(kind), 1.2, w, h)
        assert arr[..., 3].max() > 0


def test_a_graphic_stays_where_it_was_put(tmp_path):
    """The canvas keeps its transform between frames: without a reset, graphics slid away during playback."""
    out = tmp_path / "e.mov"
    box = motion.render_element(element("stat_card"), 540, 960, 30, out)
    raw = subprocess.run([settings.ffmpeg, "-loglevel", "error", "-i", str(out), "-f", "rawvideo", "-pix_fmt", "rgba", "-"],
                         capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8).reshape(-1, int(box.h), int(box.w), 4)
    centres = []
    for f in frames[15:45:10]:  # after it has landed, before it leaves
        ys, xs = np.nonzero(f[..., 3] > 200)
        centres.append((xs.mean(), ys.mean()))
    assert max(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in zip(centres, centres[1:])) < 2


def test_custom_layers_are_data_and_are_capped():
    with pytest.raises(ValueError):
        validate_props("custom", {"layers": [{"shape": "rect"}] * 41})
    with pytest.raises(ValueError):
        validate_props("custom", {"layers": [{"shape": "script", "text": "x"}]})
    with pytest.raises(ValueError):
        validate_props("custom", {"layers": [{"shape": "rect", "fill": "red; drop"}]})
    with pytest.raises(ValueError):
        validate_props("line_chart", {"points": [1, 2], "file": "/etc/passwd"})
    with pytest.raises(ValueError):
        validate_props("stat_card", {"value": "1", "icon": "not_an_icon_name"})


def test_keyframes_interpolate():
    layer = validate_props("custom", {"layers": [{"shape": "rect", "ease": "linear", "keys": [{"t": 0, "x": 0}, {"t": 2, "x": 100}]}]})["layers"][0]
    assert motion._track(layer, 1)["x"] == pytest.approx(50)
    assert motion._track(layer, 9)["x"] == 100


def test_faint_glow_stays_faint():
    """Regression: straight-alpha pixels went to a premultiplied overlay, so a soft glow rendered as a solid band."""
    props = validate_props("custom", {"layers": [{"shape": "circle", "w": 40, "h": 40, "fill": "#22C55E", "glow": 20}]})
    px, _ = motion.frame_rgba(Element(id="e1", kind="custom", start=0, duration=1, props=props), .5, 1080, 1920)
    assert (px[..., :3].max(axis=2) <= px[..., 3]).all()  # premultiplied: no colour brighter than its alpha


def test_smooth_closed_path_is_a_round_loop():
    pts = [(50 + 40 * math.cos(i * math.pi / 8), 50 + 40 * math.sin(i * math.pi / 8)) for i in range(17)]
    path = motion._smooth_path(pts)
    m = skia.PathMeasure(path, False)
    radii = [math.hypot(p.x() - 50, p.y() - 50) for p in (m.getPosTan(m.getLength() * k / 97)[0] for k in range(97))]
    assert max(radii) - min(radii) < .5
