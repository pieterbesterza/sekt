from __future__ import annotations

from pathlib import Path

import pytest

from app.plan.ops import Context, apply_ops, parse_ops
from app.plan.schema import EditPlan, Segment
from app.render.builder import RenderSpec, Source, build, output_dims
from app.render.captions import ass_time, build_ass, output_words


def sources(index):
    return {aid: Source(path=Path(f"/data/{aid}.mp4"), kind="video", width=a.width, height=a.height,
                        has_audio=True) for aid, a in index.assets.items()}


def plan3():
    return EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=1, end=4),
                              Segment(id="s2", asset_id="clip2", start=0, end=2, speed=0.5),
                              Segment(id="s3", asset_id="talk", start=0.5, end=3)], next_id=4)


def test_args_are_a_list_and_seek_per_input(index):
    cmd = build(plan3(), index, sources(index), RenderSpec(), Path("/out/x.mp4"))
    assert isinstance(cmd.args, list) and all(isinstance(a, str) for a in cmd.args)
    assert cmd.args.count("-i") == 3
    i = cmd.args.index("-ss")
    assert cmd.args[i + 1] == "1.000" and cmd.args[i + 2] == "-t" and cmd.args[i + 3] == "3.000"
    assert cmd.args[-1] == "/out/x.mp4"
    graph = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "concat=n=3:v=1:a=1" in graph
    assert "atempo=0.5000" in graph and "setpts=PTS/0.5000" in graph
    assert cmd.duration == pytest.approx(3 + 4 + 2.5)


def test_dims(index):
    p = plan3()
    assert output_dims(p, index, 540) == (960, 540)
    p.reframe.aspect = "9:16"
    assert output_dims(p, index, 1080) == (1080, 1920)
    assert output_dims(p, index, 1080, "1:1") == (1080, 1080)
    p.reframe.aspect = "4:5"
    w, h = output_dims(p, index, 540)
    assert w == 540 and h % 2 == 0


def test_vertical_crop_follows_face(index):
    p = plan3()
    p.reframe.aspect = "9:16"
    cmd = build(p, index, sources(index), RenderSpec(short_side=540), Path("/o.mp4"))
    graph = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "crop=w='trunc(ih*0.562500/2)*2'" in graph
    assert "0.7000*iw-ow/2" in graph  # clip2 has its face at x=0.7
    assert "scale=540:960" in graph


def test_fit_mode_labels_unique(index):
    p = plan3()
    p.reframe.aspect = "9:16"
    p.reframe.mode = "fit"
    graph = build(p, index, sources(index), RenderSpec(), Path("/o.mp4")).args
    g = graph[graph.index("-filter_complex") + 1]
    assert "[bg0]" in g and "[bg1]" in g and "boxblur" in g


def test_crossfade_offsets(index):
    p = plan3()
    p.transition.type = "crossfade"
    p.transition.duration = 0.5
    cmd = build(p, index, sources(index), RenderSpec(), Path("/o.mp4"))
    g = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "xfade=transition=fade:duration=0.500:offset=2.500" in g
    assert "offset=6.000" in g  # 3 + 4 - 2*0.5
    assert "acrossfade=d=0.500" in g
    assert cmd.duration == pytest.approx(9.5 - 1.0)


def test_music_ducking_loudnorm_and_ass(index):
    p = plan3()
    p.music.track = "sunny_drive"
    p.captions.enabled = True
    spec = RenderSpec(music_path=Path("/m/song.wav"), ass_path=Path("/w/overlay.ass"), quality="export",
                      short_side=1080)
    cmd = build(p, index, sources(index), spec, Path("/o.mp4"))
    g = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "-stream_loop" in cmd.args
    assert "sidechaincompress" in g and "loudnorm=I=-14.0" in g
    assert "ass=filename='/w/overlay.ass'" in g
    assert cmd.args[cmd.args.index("-crf") + 1] == "19"
    assert cmd.args[cmd.args.index("-maxrate") + 1] == "12M"


def test_muted_segment_gets_silence(index):
    p = plan3()
    p.segments[0].muted = True
    g = build(p, index, sources(index), RenderSpec(), Path("/o.mp4")).args
    graph = g[g.index("-filter_complex") + 1]
    assert "anullsrc=r=48000:cl=stereo,atrim=duration=3.000" in graph


def test_color_presets_render(index):
    for preset in ("warm", "cool", "bw", "film", "punchy", "golden", "moody", "natural"):
        p = plan3()
        p.color.preset = preset
        g = build(p, index, sources(index), RenderSpec(), Path("/o.mp4")).args
        assert "[vj]" in g[g.index("-filter_complex") + 1]


def test_paths_with_spaces_stay_one_argument(index):
    src = sources(index)
    src["clip1"] = Source(path=Path("/data/my clip; rm -rf.mp4"), kind="video", width=1920, height=1080,
                          has_audio=True)
    cmd = build(plan3(), index, src, RenderSpec(), Path("/o.mp4"))
    assert "/data/my clip; rm -rf.mp4" in cmd.args


def test_captions_map_to_output_time(index):
    p = EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=0, end=2),
                           Segment(id="s2", asset_id="talk", start=6.0, end=8.0)])
    words = output_words(p, index)
    assert words[0][0] == "today"
    assert words[0][1] == pytest.approx(2.0, abs=0.01)  # starts right after the 2s first clip
    p.captions.enabled = True
    p.reframe.aspect = "9:16"
    ass = build_ass(p, index, 1080, 1920)
    assert "PlayResY: 1920" in ass and "TODAY" in ass and "Dialogue:" in ass
    assert ass_time(62.5) == "0:01:02.50"


def test_titles_in_ass(index):
    p = apply_ops(plan3(), parse_ops([{"op": "add_text", "text": "Cape {Town}", "subtitle": "2026"}]),
                  Context(index))
    ass = build_ass(p, index, 1920, 1080)
    assert "Cape (Town)" in ass  # override braces neutralised
    assert ",Title," in ass and ",Sub," in ass


def test_captions_dodge_title_card(index):
    """Regression: a title card and captions were both drawn mid-frame and overlapped."""
    p = EditPlan(segments=[Segment(id="s1", asset_id="talk", start=0.0, end=8.0)])
    p.captions.enabled = True
    p.captions.position = "middle"
    p = apply_ops(p, parse_ops([{"op": "add_text", "kind": "title", "text": "Why I Teach", "duration": 3}]),
                  Context(index))
    ass = build_ass(p, index, 1080, 1920)
    caps = [line for line in ass.splitlines() if line.startswith("Dialogue: 0,")]
    early = [c for c in caps if c.split(",")[1] < "0:00:03.00"]
    late = [c for c in caps if c.split(",")[1] >= "0:00:03.00"]
    assert early and all("\\pos(540,1574)" in c for c in early)  # moved below the title
    assert late and not any("\\pos(" in c for c in late)


def test_every_style_builds_a_valid_edit(index):
    """Each one-click style is a valid recipe on both speech and montage footage."""
    from app.plan.ops import Context, apply_ops, parse_ops
    from app.plan.schema import EditPlan
    from app.plan.styles import STYLES, has_speech, style_ops

    tracks = [{"id": "t1", "moods": ["upbeat"], "bpm": 120}]
    for sid, st in STYLES.items():
        ctx = Context(index, beats_for=lambda t: [0.5 * i for i in range(200)], pick_track=lambda m: "t1")
        plan = apply_ops(EditPlan(), parse_ops(style_ops(sid, "Summer launch", index)), ctx)
        assert plan.segments, sid
        assert plan.reframe.aspect == st.aspect, sid
    assert has_speech(index)
