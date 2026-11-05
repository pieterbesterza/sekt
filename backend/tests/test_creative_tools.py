"""The new creative tools at plan level: they apply, follow their anchors and survive later edits."""
import pytest

from app.plan.footage import AssetIndex, FootageIndex, Shot, Word
from app.plan.lint import lint
from app.plan.ops import Context, OpError, apply_ops, parse_ops
from app.plan.schema import CARD, EditPlan, Segment
from app.plan.trends import TRENDS, dna_ops
from app.render import builder
from pathlib import Path


def run(plan, index, ops, **kw):
    return apply_ops(plan, parse_ops(ops), Context(index, **kw))


def montage():
    return EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=0, end=6), Segment(id="s2", asset_id="clip2", start=0, end=6),
                              Segment(id="s3", asset_id="clip3", start=0, end=6)], next_id=4)


CHART = {"op": "add_element", "kind": "line_chart", "props": {"points": [1, 5]}}


def sources(index):
    return {a: builder.Source(path=Path(f"/{a}.mp4"), kind="video", width=1920, height=1080, has_audio=True) for a in index.assets}


def graph(p, index, **kw):
    cmd = builder.build(p, index, sources(index), builder.RenderSpec(**kw), Path("/o.mp4"))
    return cmd.args[cmd.args.index("-filter_complex") + 1], cmd


def test_an_element_follows_its_clip(index):
    p = run(montage(), index, [{**CHART, "segment": "s3", "offset": 1}])
    assert p.elements[0].start == 13
    q = run(p, index, [{"op": "delete", "segments": ["s1"]}])
    assert q.elements[0].start == 7


def test_whole_means_the_whole_video_even_after_cuts(index):
    p = run(montage(), index, [{"op": "add_text", "text": "Header", "style": "tag", "at": "whole"},
                               {"op": "add_element", "kind": "story_bar"}])
    assert p.texts[0].duration == p.total_duration() == p.elements[0].duration
    q = run(p, index, [{"op": "delete", "segments": ["s1"]}])
    assert q.texts[0].duration == q.total_duration() == q.elements[0].duration


def test_bad_graphics_are_refused_with_a_useful_reason(index):
    with pytest.raises(OpError, match="kinds:"):
        run(montage(), index, [{"op": "add_element", "kind": "hologram"}])
    with pytest.raises(OpError, match="line_chart"):
        run(montage(), index, [{"op": "add_element", "kind": "line_chart", "props": {"points": [1]}}])
    with pytest.raises(OpError, match="sounds:"):
        run(montage(), index, [{**CHART, "sound": "nope"}])


def test_update_merges_props(index):
    p = run(montage(), index, [{**CHART, "props": {"points": [1, 5], "title": "Sales"}}])
    q = run(p, index, [{"op": "update_element", "id": p.elements[0].id, "props": {"prefix": "$"}, "y": .3}])
    assert q.elements[0].props["title"] == "Sales" and q.elements[0].props["prefix"] == "$" and q.elements[0].y == .3


def test_broll_keeps_the_timeline_and_follows_its_clip(index):
    base = montage()
    p = run(base, index, [{"op": "add_overlay", "asset_id": "clip1", "start": 1, "end": 4, "segment": "s2", "offset": 1}])
    assert p.total_duration() == base.total_duration() and p.overlays[0].start == 7
    assert run(p, index, [{"op": "delete", "segments": ["s1"]}]).overlays[0].start == 1


def test_audio_files_cant_be_broll(index):
    index.assets["song"] = AssetIndex(asset_id="song", name="song.mp3", kind="audio", duration=60)
    with pytest.raises(OpError, match="only video"):
        run(montage(), index, [{"op": "add_overlay", "asset_id": "song", "start": 0, "end": 3}])


def test_one_cut_transition_shortens_only_that_cut(index):
    p = run(montage(), index, [{"op": "transition", "type": "whip", "segment": "s2", "duration": .5}])
    assert p.total_duration() == pytest.approx(17.5)
    g, _ = graph(p, index)
    assert "smoothleft" in g and "concat=n=2" in g and "fps=30" in g


def test_setting_the_video_transition_clears_one_offs(index):
    p = run(montage(), index, [{"op": "transition", "type": "whip", "segment": "s2"}, {"op": "transition", "type": "cut"}])
    assert p.total_duration() == 18


def test_the_first_clip_has_no_transition(index):
    with pytest.raises(OpError):
        run(montage(), index, [{"op": "transition", "type": "whip", "segment": "s1"}])


def test_sounds_move_with_what_they_belong_to_and_go_when_it_goes(index):
    p = run(montage(), index, [{**CHART, "segment": "s3"}])
    eid = p.elements[0].id
    p = run(p, index, [{"op": "sfx", "sound": "pop", "element": eid}, {"op": "sfx", "sound": "boom", "segment": "s2", "offset": .5}])
    assert sorted(c.start for c in p.sfx) == [6.5, 12]
    q = run(p, index, [{"op": "delete", "segments": ["s1"]}])
    assert sorted(c.start for c in q.sfx) == [.5, 6]
    assert [c.sound for c in run(q, index, [{"op": "remove_element", "id": eid}]).sfx] == ["boom"]


def test_auto_sfx_spares_jump_cuts_and_is_idempotent(index):
    p = EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=0, end=3), Segment(id="s2", asset_id="clip1", start=4, end=7),
                           Segment(id="s3", asset_id="clip2", start=0, end=3)], next_id=4)
    q = run(p, index, [{"op": "auto_sfx", "on": "cuts"}])
    assert [c.ref for c in q.sfx] == ["s3"]
    assert len(run(q, index, [{"op": "auto_sfx", "on": "cuts"}]).sfx) == 1


def test_scene_cards_need_no_footage_and_survive_every_pass(index):
    p = run(montage(), index, [{"op": "add_scene", "seconds": 3, "bg": "#101010,#223344", "position": 1}])
    assert p.segments[0].asset_id == CARD
    q = run(p, index, [{"op": "remove_silences"}, {"op": "remove_fillers"}, {"op": "length", "seconds": 12}, {"op": "hook"},
                       {"op": "select_best", "min_score": .1}])
    g, _ = graph(p, index)
    assert q.segments and "gradients=" in " ".join(builder.card_input(p.segments[0], 540, 960, 30))


def test_a_whole_video_can_be_made_of_scenes(index):
    from app.plan.footage import FootageIndex
    empty = FootageIndex()
    p = run(EditPlan(), empty, [{"op": "add_scene", "seconds": 3}, {"op": "add_scene", "seconds": 2, "bg": "#FF0000"},
                                {"op": "reframe", "aspect": "9:16"}])
    assert p.total_duration() == 5
    cmd = builder.build(p, empty, {}, builder.RenderSpec(), Path("/o.mp4"))
    assert cmd.height > cmd.width


def test_speed_ramp_eases_and_keeps_the_footage(index):
    p = run(montage(), index, [{"op": "speed_ramp", "segment": "s1", "start_speed": 2, "end_speed": .5, "steps": 4}])
    ramp = p.segments[:4]
    assert [s.speed for s in ramp] == [2, 1.5, 1, .5] and ramp[0].start == 0 and ramp[-1].end == 6


def test_clip_fx_on_a_time_range_touches_only_that_range(index):
    p = run(montage(), index, [{"op": "clip_fx", "start": 7, "end": 9, "add_fx": ["bw"], "motion": "push_in"}])
    hit = [s for s in p.segments if s.fx]
    assert hit and all(t0 >= 6.9 for s, t0 in p.timeline() if s.fx)


def test_motion_is_a_subpixel_warp_with_no_commas_to_break_the_graph(index):
    p = run(montage(), index, [{"op": "clip_fx", "motion": "shake"}])
    g, _ = graph(p, index)
    assert "perspective=x0='" in g and "eval=frame" in g


@pytest.mark.parametrize("trend", list(TRENDS))
def test_every_trend_applies_to_speech_and_to_silent_footage(index, trend):
    assert run(montage(), index, [{"op": "apply_trend", "id": trend}]).segments


def test_unknown_trend_is_refused(index):
    with pytest.raises(OpError, match="trends:"):
        run(montage(), index, [{"op": "apply_trend", "id": "nope"}])


DNA = {"cuts_per_min": 36, "cuts": 30, "median_shot": 1.4, "first_cut": .8, "caption_y": .78, "caption_h": .03,
       "caption_changes_per_s": 4, "text_cover": .9, "zoom_moves": 12, "saturation": .5, "warmth": 0, "contrast": .4, "flashes": 3}


def test_a_reference_turns_into_ops(index):
    p = run(montage(), index, [{"op": "match_reference"}], reference=DNA)
    assert p.color.preset == "vibrant" and p.transition.type == "flash" and any(s.motion != "none" for s in p.segments)
    with pytest.raises(OpError, match="no reference"):
        run(montage(), index, [{"op": "match_reference"}])


def test_dna_captions_match_the_measured_style():
    talk = AssetIndex(asset_id="t", name="t.mp4", duration=30, speech_ratio=.8, words=[Word(w="w", s=i, e=i + .5) for i in range(20)])
    ops = dna_ops(DNA, FootageIndex(assets={"t": talk}))
    cap = next(o for o in ops if o["op"] == "captions")
    assert cap["style"] == "subtle" and cap["y"] == .78 and cap["uppercase"] is False


def test_limits_hold(index):
    p = montage()
    p = run(p, index, [{**CHART, "at": float(i % 15)} for i in range(60)])
    with pytest.raises(OpError, match="60 graphics"):
        run(p, index, [CHART])


def talking_head() -> tuple[EditPlan, FootageIndex]:
    a = AssetIndex(asset_id="t", name="t.mp4", duration=20, width=1280, height=720,
                   shots=[Shot(start=0, end=20, faces=.9, face_x=.5, face_y=.35)])
    idx = FootageIndex(assets={"t": a, "b": AssetIndex(asset_id="b", name="b.mp4", duration=20, width=1280, height=720)})
    p = EditPlan(segments=[Segment(id="s1", asset_id="t", start=0, end=15)], next_id=2)
    p.reframe.aspect = "9:16"
    return p, idx


def test_the_checklist_refuses_to_cover_a_face():
    p, idx = talking_head()
    over = run(p, idx, [{**CHART, "at": 2.0, "y": .35}])
    assert "covers the speaker's face" in lint(over, idx)[0]
    below = run(p, idx, [{**CHART, "at": 2.0, "y": .68}])
    assert not any("face" in w for w in lint(below, idx))


def test_the_checklist_watches_broll_on_faces_too():
    p, idx = talking_head()
    over = run(p, idx, [{"op": "add_overlay", "asset_id": "b", "start": 0, "end": 4, "at": 2, "layout": "top"}])
    assert any("b-roll" in w and "face" in w for w in lint(over, idx))
    below = run(p, idx, [{"op": "add_overlay", "asset_id": "b", "start": 0, "end": 4, "at": 2, "layout": "bottom"}])
    assert not any("face" in w for w in lint(below, idx))


def test_no_face_no_warning(index):
    p = run(montage(), index, [{**CHART, "at": 2.0, "y": .35}])
    assert not any("face" in w for w in lint(p, index))


def test_the_checklist_catches_what_an_editor_would(index):
    p = run(montage(), index, [{**CHART, "at": 1.0}, {**CHART, "at": 1.5}, {"op": "add_text", "text": "Words words words words words words words", "at": 2.0, "duration": .6}])
    found = " ".join(lint(p, index))
    assert "overlap" in found and "too short to read" in found
