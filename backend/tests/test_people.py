"""People: freeze-frames, spotlight (pause + name tag per person), name tags that follow a head."""
from __future__ import annotations

import numpy as np
import pytest

from app.plan.footage import AssetIndex, FaceTrack, FootageIndex, Person, Shot
from app.plan.ops import Context, OpError, apply_ops, parse_ops
from app.plan.schema import EditPlan, Segment
from app.render import builder
from app.render.captions import build_ass


def _emb(seed: int) -> list[float]:
    v = np.random.default_rng(seed).normal(size=128)
    return list(v / np.linalg.norm(v))


def _person(pid: str, start: float, end: float, seed: int, x: float = 0.5) -> Person:
    pts = [[round(t, 2), x + 0.01 * np.sin(t), 0.35, 0.12, 0.2] for t in np.arange(start + 0.125, end, 0.25)]
    return Person(id=pid, tracks=[FaceTrack(start=start, end=end, pts=pts)], emb=_emb(seed))


@pytest.fixture()
def two_people() -> FootageIndex:
    a = AssetIndex(asset_id="talk", name="talk.mp4", duration=30, width=1920, height=1080,
                   shots=[Shot(start=0, end=30)], people=[_person("p1", 0, 12, 1, 0.3), _person("p2", 14, 30, 2, 0.7)])
    # the same two people in a second clip, matched by face, not by clip-local id
    b = AssetIndex(asset_id="talk2", name="talk2.mp4", duration=10, width=1920, height=1080, position=1,
                   shots=[Shot(start=0, end=10)], people=[_person("p1", 0, 10, 2)])
    return FootageIndex(assets={"talk": a, "talk2": b})


def run(plan, index, ops):
    return apply_ops(plan, parse_ops(ops), Context(index))


def edit() -> EditPlan:
    return EditPlan(segments=[Segment(id="s1", asset_id="talk", start=0, end=10),
                              Segment(id="s2", asset_id="talk", start=15, end=25)], next_id=3)


def test_freeze_adds_a_hold_and_splitting_keeps_it_at_the_end(two_people):
    p = run(edit(), two_people, [{"op": "freeze", "at": 4.0, "seconds": 2}])
    assert p.total_duration() == pytest.approx(22.0)
    first = p.segments[0]
    assert first.end == pytest.approx(4.0) and first.hold == 2
    p2 = run(p, two_people, [{"op": "split", "at": 2.0}])  # a split before the freeze leaves it on the second half
    assert [s.hold for s in p2.segments[:2]] == [0, 2]


def test_spotlight_pauses_on_each_person_and_tags_them(two_people):
    p = run(edit(), two_people, [{"op": "spotlight", "pause": 1.5, "people": [
        {"person": "P1", "name": "Samir", "subtitle": "Owner"}, {"person": "P2", "name": "Neal"}]}])
    assert sum(1 for s in p.segments if s.hold == 1.5) == 2
    tags = {t.follow: t for t in p.texts}
    assert tags["P1"].text == "Samir" and tags["P2"].text == "Neal" and tags["P1"].subtitle == "Owner"
    for t in p.texts:  # each tag is on screen while its freeze is
        seg = p.seg(t.segment)
        t0 = next(t0 for s, t0 in p.timeline() if s.id == seg.id)
        assert t.start <= t0 + seg.play_duration and t.start + t.duration >= t0 + seg.duration


def test_spotlight_wont_guess_names(two_people):
    with pytest.raises(OpError, match="need a name"):
        run(edit(), two_people, [{"op": "spotlight"}])
    p = run(edit(), two_people, [{"op": "spotlight", "tag": False}])  # pausing needs no names
    assert not p.texts and sum(s.hold > 0 for s in p.segments) == 2


def test_people_match_across_clips(two_people):
    ctx = Context(two_people)
    m = ctx.people()
    assert m[("talk2", "p1")] == m[("talk", "p2")] != m[("talk", "p1")]


def test_frame_point_matches_the_crop():
    src = builder.Source(path=None, kind="video", width=1920, height=1080, has_audio=False)  # type: ignore[arg-type]
    # 16:9 -> 9:16 centred on x=0.5: the frame centre stays the centre
    x, y, k = builder.frame_point(src, 540, 960, "subject", 0.5, 0.5, 0.5, 0.5)
    assert (round(x), round(y)) == (270, 480) and k == pytest.approx(960 / 1080)
    # same size: identity
    x, y, _ = builder.frame_point(src, 960, 540, "subject", 0.5, 0.5, 0.25, 0.75)
    assert (round(x), round(y)) == (240, 405)
    # fit: letterboxed in the middle
    x, y, _ = builder.frame_point(src, 540, 960, "fit", 0.5, 0.5, 0.0, 0.0)
    assert round(x) == 0 and round(y) == round((960 - 540 * 1080 / 1920) / 2)


def test_name_tags_glide_along_the_path(two_people):
    p = run(edit(), two_people, [{"op": "spotlight", "people": [{"person": "P1", "name": "Samir"}], "pause": 0}])
    tid = p.texts[0].id
    path = [(1.0 + i * 0.125, 300.0 + i, 400.0, 120.0) for i in range(8)] + [None] + \
        [(2.25 + i * 0.125, 320.0, 400.0, 120.0) for i in range(3)]
    ass = build_ass(p, two_people, 960, 540, {tid: path})
    lines = [ln for ln in ass.splitlines() if f"T_{tid}" in ln and ln.startswith("Dialogue")]
    assert len(lines) == 7 + 2 and all(r"\move(" in ln for ln in lines)  # one per step, a gap while off screen
    assert "Samir" in lines[0] and r"\fad(180,0)" in lines[0]
    # a tag whose person can't be found isn't drawn at all (never in a wrong place)
    assert f"T_{tid}" not in build_ass(p, two_people, 960, 540, {})
