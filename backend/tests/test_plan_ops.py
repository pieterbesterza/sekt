from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.plan import auto
from app.plan.diff import summarize
from app.plan.ops import Context, OpError, apply_ops, parse_ops
from app.plan.schema import EditPlan, Segment


def run(plan, index, ops, **kw):
    return apply_ops(plan, parse_ops(ops), Context(index, **kw))


def montage(index):
    return EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=0, end=12),
                              Segment(id="s2", asset_id="clip2", start=0, end=8),
                              Segment(id="s3", asset_id="clip3", start=0, end=15)], next_id=4)


def test_apply_does_not_mutate_input(index):
    p = montage(index)
    before = p.model_dump()
    run(p, index, [{"op": "reframe", "aspect": "9:16"}, {"op": "delete", "segments": [2]}])
    assert p.model_dump() == before


def test_assemble_hits_target_and_uses_good_shots(index):
    p = run(EditPlan(), index, [{"op": "assemble", "target_seconds": 20, "asset_ids": ["clip1", "clip2", "clip3"]}])
    assert abs(p.total_duration() - 20) <= 0.35
    assert len(p.segments) >= 3
    assert {s.asset_id for s in p.segments} <= {"clip1", "clip2", "clip3"}
    # chronological by clip order then source time
    order = [(int(s.asset_id[-1]), s.start) for s in p.segments]
    assert order == sorted(order)


def test_assemble_opens_on_the_strongest_hook(index):
    # once the vision pass has rated the shots, the most striking one opens the video; the rest stay in order
    late = index.get("clip3").shots[-1]
    for a in index.assets.values():
        for sh in a.shots:
            sh.hook = 0.2
    late.hook, late.desc = 0.95, "a surfer drops into a huge wave"
    p = run(EditPlan(), index, [{"op": "assemble", "target_seconds": 20, "asset_ids": ["clip1", "clip2", "clip3"]}])
    first = p.segments[0]
    assert first.asset_id == "clip3" and late.start <= first.start < late.end
    assert first.note == "a surfer drops into a huge wave"
    rest = [(int(s.asset_id[-1]), s.start) for s in p.segments[1:]]
    assert rest == sorted(rest)


def test_assemble_never_repeats_short_footage(index):
    # asking for more than a clip holds used to stretch pieces into each other, showing the same shot twice
    a = index.get("clip1")
    p = run(EditPlan(), index, [{"op": "assemble", "target_seconds": a.duration * 4, "strategy": "chronological",
                                 "pace": "fast", "asset_ids": ["clip1"]}])
    segs = sorted(p.segments, key=lambda s: s.start)
    assert all(x.end <= y.start + 1e-6 for x, y in zip(segs, segs[1:]))
    assert p.total_duration() <= a.duration


def test_length_fit_shorter_and_longer(index):
    p = run(montage(index), index, [{"op": "length", "seconds": 18}])
    assert abs(p.total_duration() - 18) <= 0.35
    p2 = run(p, index, [{"op": "length", "seconds": 30}])
    assert abs(p2.total_duration() - 30) <= 0.35


def test_trim_and_cut_range(index):
    p = run(montage(index), index, [{"op": "trim", "segment": 2, "start_delta": 5}])
    assert p.segments[1].start == 5
    p = run(montage(index), index, [{"op": "cut_range", "start": 10, "end": 14}])
    assert abs(p.total_duration() - (35 - 4)) < 0.01


def test_reorder_swap_duplicate_delete(index):
    p = run(montage(index), index, [{"op": "swap", "a": 1, "b": 3}])
    assert [s.id for s in p.segments] == ["s3", "s2", "s1"]
    p = run(p, index, [{"op": "duplicate", "segment": "s2"}])
    assert len(p.segments) == 4 and p.segments[2].asset_id == "clip2"
    p = run(p, index, [{"op": "delete", "segments": ["s2"]}])
    assert "s2" not in [s.id for s in p.segments]
    with pytest.raises(OpError):
        run(montage(index), index, [{"op": "delete", "segments": [1, 2, 3]}])


def test_unknown_segment_is_an_op_error(index):
    with pytest.raises(OpError):
        run(montage(index), index, [{"op": "trim", "segment": "s99", "start_delta": 1}])
    with pytest.raises(OpError):
        run(montage(index), index, [{"op": "swap", "a": 1, "b": 9}])


def test_remove_fillers_and_pauses(index):
    p = run(EditPlan(), index, [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": 0, "end": 14}]}])
    full = p.total_duration()
    p2 = run(p, index, [{"op": "remove_fillers"}])
    assert p2.cleanup.fillers and p2.total_duration() < full
    um = next(w for w in index.assets["talk"].words if w.w == "um")
    for s in p2.segments:  # the 'um' is no longer inside any kept piece
        assert not (s.start < (um.s + um.e) / 2 < s.end)
    p3 = run(p2, index, [{"op": "remove_silences", "min_pause": 0.6}])
    assert p3.total_duration() < p2.total_duration() - 2.0  # the ~3s pause is gone


def test_cleanup_persists_after_new_segments(index):
    p = run(EditPlan(), index, [{"op": "remove_fillers"}, {"op": "remove_silences"}])
    p2 = run(p, index, [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": 0, "end": 8.5}]}])
    um = next(w for w in index.assets["talk"].words if w.w == "um")
    assert all(not (s.start < (um.s + um.e) / 2 < s.end) for s in p2.segments)


def test_cut_text(index):
    p = run(EditPlan(), index, [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": 0, "end": 14}]},
                                {"op": "cut_text", "text": "let me start again"}])
    hits = auto.find_text(index, "let me start again")
    _, s, e = hits[0]
    assert all(seg.end <= s + 0.01 or seg.start >= e - 0.01 for seg in p.segments)
    with pytest.raises(OpError):
        run(p, index, [{"op": "cut_text", "text": "words nobody said"}])


def test_captions_text_color_transition(index):
    p = run(montage(index), index, [
        {"op": "captions", "size": "l", "highlight": "#ffe14d"},
        {"op": "add_text", "kind": "title", "text": "Cape Town 2026"},
        {"op": "add_text", "kind": "end_card", "text": "Thanks for watching"},
        {"op": "transition", "type": "crossfade", "duration": 0.5},
        {"op": "color", "preset": "warm"},
    ])
    assert p.captions.enabled and p.captions.size == "l" and p.captions.highlight == "#FFE14D"
    title = next(t for t in p.texts if t.kind == "title")
    end = next(t for t in p.texts if t.kind == "end_card")
    assert title.start == 0
    assert abs(end.start + end.duration - p.total_duration()) < 0.01
    assert p.color.preset == "warm"
    assert p.total_duration() == pytest.approx(35 - 2 * 0.5, abs=0.01)
    p2 = run(p, index, [{"op": "color", "warmth": 0.2, "relative": True},
                        {"op": "color", "warmth": 0.2, "relative": True}])
    assert p2.color.warmth == pytest.approx(0.4)


def test_validation_rejects_bad_ops(index):
    with pytest.raises(ValidationError):
        parse_ops([{"op": "explode"}])
    with pytest.raises(ValidationError):
        parse_ops([{"op": "reframe", "aspect": "21:9"}])
    with pytest.raises(ValidationError):
        run(montage(index), index, [{"op": "captions", "color": "yellow; rm -rf /"}])
    with pytest.raises(ValidationError):
        parse_ops([{"op": "speed", "factor": 50}])
    with pytest.raises(ValidationError):
        parse_ops([{"op": "trim", "segment": "s1", "start_delta": 1, "shell": "ls"}])  # extra fields forbidden


def test_plan_validation():
    with pytest.raises(ValidationError):
        Segment(id="s1", asset_id="a", start=5, end=5.05)
    with pytest.raises(ValidationError):
        EditPlan(segments=[Segment(id="s1", asset_id="a", start=0, end=2), Segment(id="s1", asset_id="a", start=2,
                                                                                    end=4)])


def test_speed_range_splits(index):
    p = run(montage(index), index, [{"op": "speed", "factor": 0.5, "start": 2, "end": 4}])
    slow = [s for s in p.segments if s.speed == 0.5]
    assert slow and abs(sum(s.src_duration for s in slow) - 2) < 0.06
    assert p.total_duration() == pytest.approx(37, abs=0.1)


def test_music_and_beat_sync(index):
    beats = [round(i * 0.5, 3) for i in range(200)]
    p = run(montage(index), index, [{"op": "music", "mood": "upbeat", "beat_sync": True}],
            beats_for=lambda t: beats, pick_track=lambda m: "sunny_drive")
    assert p.music.track == "sunny_drive"
    for seg, t0 in p.timeline()[1:]:
        assert min(abs(t0 - b) for b in beats) < 0.02  # every cut lands on a beat


def test_select_best_drops_weak(index):
    p = montage(index)
    p.segments.append(Segment(id="s4", asset_id="clip3", start=0, end=4))
    index.assets["clip3"].shots[0].score = 0.05
    out = run(p, index, [{"op": "select_best", "min_score": 0.3}])
    assert "s4" not in [s.id for s in out.segments]


def test_diff_summary(index):
    old = montage(index)
    new = run(old, index, [{"op": "reframe", "aspect": "9:16"}, {"op": "captions", "enabled": True},
                           {"op": "length", "seconds": 20}])
    text = " | ".join(summarize(old, new))
    assert "vertical" in text and "Captions on" in text and "Length" in text


def test_length_on_empty_plan_builds_a_montage(index):
    """Regression: 'shorter, 30 seconds' on an empty edit trimmed whole clips into a 2-clip video."""
    talkless = index.model_copy(deep=True)
    del talkless.assets["talk"]
    p = run(EditPlan(), talkless, [{"op": "length", "seconds": 20}])
    assert abs(p.total_duration() - 20) <= 0.35
    assert len(p.segments) >= 4 and len({s.asset_id for s in p.segments}) == 3
