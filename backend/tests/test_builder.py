from __future__ import annotations

from pathlib import Path

import numpy as np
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
    assert "(0.7000)*iw-ow/2" in graph  # clip2 has its face at x=0.7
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
    tid = p.texts[0].id
    assert f",T_{tid}," in ass and f",S_{tid}," in ass  # the text and its subtitle each get their own style


def test_captions_dodge_title_card(index):
    """Regression: a title card and captions were both drawn mid-frame and overlapped."""
    p = EditPlan(segments=[Segment(id="s1", asset_id="talk", start=0.0, end=8.0)])
    p.captions.enabled = True
    p.captions.position = "middle"
    p = apply_ops(p, parse_ops([{"op": "add_text", "kind": "title", "text": "Why I Teach", "duration": 3,
                                 "position": "lower"}]), Context(index))
    ass = build_ass(p, index, 1080, 1920)
    caps = [line for line in ass.splitlines() if line.startswith("Dialogue: 0,")]
    early = [c for c in caps if c.split(",")[1] < "0:00:03.00"]
    late = [c for c in caps if c.split(",")[1] >= "0:00:03.00"]
    assert early and all("\\pos(540,1365)" in c for c in early)  # the nearest free spot below the title
    assert late and not any("\\pos(" in c for c in late)  # back home once the title is gone


def test_text_layout_never_overlaps(index):
    """Texts on screen together are stacked, a long title wraps and shrinks, and its subtitle sits under it."""
    from app.render.captions import layout_texts
    p = EditPlan(segments=[Segment(id="s1", asset_id="talk", start=0.0, end=8.0)])
    p = apply_ops(p, parse_ops([
        {"op": "add_text", "kind": "end_card", "text": "Get your *free quote* today with our team of experts",
         "subtitle": "Tap the link in bio", "at": 1.0, "duration": 4},
        {"op": "add_text", "kind": "card", "text": "Precision cuts", "at": 2.0, "duration": 3, "position": "center"},
        {"op": "add_text", "kind": "lower_third", "text": "Ana Silva", "subtitle": "Tiler", "at": 2.0},
    ]), Context(index))
    placed = layout_texts(p, 1080, 1920)
    assert len(placed) == 3
    for i, a in enumerate(placed):
        assert 0.07 * 1920 <= a.band[0] and a.band[1] <= 0.80 * 1920  # inside the safe area
        for b in placed[i + 1:]:
            assert not (a.start < b.end and b.start < a.end and a.band[0] < b.band[1] and b.band[0] < a.band[1])
    end_card = next(x for x in placed if any("free" in e for e in x.events))
    assert len(end_card.events) == 2 and "\\c&H" in end_card.events[0]  # subtitle + accent colour on *free quote*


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


def test_new_colour_looks_render(index):
    for look, needle in (("teal_orange", "colorbalance=rs=-0.09"), ("vintage", "curves=r="),
                         ("vibrant", "vibrance=intensity")):
        p = plan3()
        p.color.preset = look
        graph = build(p, index, sources(index), RenderSpec(), Path("/o.mp4")).args
        assert needle in graph[graph.index("-filter_complex") + 1], look


def test_crop_pans_with_a_tracked_subject(index):
    from app.render.builder import track_expr
    expr = track_expr([(0.0, 0.3), (1.0, 0.5), (2.0, 0.7)])
    assert expr.startswith("if(lt(t,0.000),0.3000,") and "0.5000" in expr and expr.count("if(") == 3
    p = plan3()
    p.reframe.aspect = "9:16"
    spec = RenderSpec(tracks={p.segments[0].id: [(0.0, 0.3), (2.0, 0.7)]})
    graph = build(p, index, sources(index), spec, Path("/o.mp4")).args
    assert "if(lt(t,2.000),0.3000+(0.4000)*(t-0.000)/2.000" in graph[graph.index("-filter_complex") + 1]


def test_watermark_overlays_the_brand_logo(index):
    p = plan3()
    p.watermark.enabled, p.watermark.position = True, "bl"
    cmd = build(p, index, sources(index), RenderSpec(logo_path=Path("/brand/logo.png")), Path("/o.mp4"))
    graph = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "colorchannelmixer=aa=0.85[logo]" in graph and "[vj][logo]overlay=" in graph
    assert cmd.args[cmd.args.index("/brand/logo.png") - 2:cmd.args.index("/brand/logo.png")] == ["1", "-i"]
    # no logo in the brand kit: the plan's watermark is ignored rather than failing
    graph = build(p, index, sources(index), RenderSpec(), Path("/o.mp4")).args
    assert "[logo]" not in graph[graph.index("-filter_complex") + 1]


def test_pop_captions_and_corrections(index):
    p = plan3()
    p.captions.enabled, p.captions.style = True, "pop"
    ass = build_ass(p, index, 1080, 1920)
    assert r"\fscx70\fscy70\t(0,90,\fscx112\fscy112)" in ass
    from app.render.captions import output_word_refs
    w = output_word_refs(p, index)[0]
    p2 = apply_ops(p, parse_ops([{"op": "fix_caption", "asset_id": w["asset_id"], "t": w["t"], "text": "SEKT"}]),
                   Context(index))
    refs = output_word_refs(p2, index)
    assert refs[0]["text"] == "SEKT" and refs[0]["fixed"] and refs[0]["original"] == w["original"]
    assert output_words(p2, index)[0][0] == "SEKT"
    p3 = apply_ops(p2, parse_ops([{"op": "fix_caption", "asset_id": w["asset_id"], "t": w["t"], "text": ""}]),
                   Context(index))
    assert len(p3.captions.corrections) == 1 and output_words(p3, index)[0][0] != "SEKT"  # hidden, not duplicated


def test_hook_split_and_watermark_ops(index):
    p = plan3()
    total = p.total_duration()
    p2 = apply_ops(p, parse_ops([{"op": "split", "at": 1.0}]), Context(index))
    assert len(p2.segments) == len(p.segments) + 1 and abs(p2.total_duration() - total) < 0.05
    with pytest.raises(Exception):
        apply_ops(p, parse_ops([{"op": "split", "at": 999}]), Context(index))
    ctx = Context(index)
    p3 = apply_ops(p, parse_ops([{"op": "hook"}]), ctx)
    assert sorted(s.id for s in p3.segments) == sorted(s.id for s in p.segments) and ctx.notes
    p4 = apply_ops(p, parse_ops([{"op": "watermark", "position": "tl", "size": "l"}]), Context(index))
    assert p4.watermark.enabled and p4.watermark.position == "tl" and p4.watermark.size == "l"


def test_export_prerenders_segments_then_assembles_small_inputs(index, tmp_path):
    from app.render.builder import prerender_args
    p = plan3()
    p.reframe.aspect = "9:16"
    spec = RenderSpec(short_side=1080, quality="export")
    srcs = sources(index)
    args, has_audio = prerender_args(p, index, p.segments[1], srcs["clip2"], spec, tmp_path / "s.mkv")
    assert args.count("-i") == 1 and has_audio
    g = args[args.index("-filter_complex") + 1]
    assert "scale=1080:1920" in g and "setpts=PTS/0.5000" in g and "atempo=0.5000" in g
    assert args[args.index("-t", args.index("-i")) + 1] == "4.000"  # output length = 2s at half speed
    spec.prerendered = {s.id: Source(path=tmp_path / f"{s.id}.mkv", kind="video", width=1080, height=1920,
                                     has_audio=s.id != "s3") for s in p.segments}
    cmd = build(p, index, srcs, spec, Path("/o.mp4"))
    assert "-ss" not in cmd.args  # intermediates start at 0 and are already trimmed
    g = cmd.args[cmd.args.index("-filter_complex") + 1]
    assert "setpts=PTS/" not in g and "atempo" not in g and "crop=" not in g  # not applied twice
    assert "anullsrc" in g  # s3 rendered without sound
    assert cmd.duration == pytest.approx(3 + 4 + 2.5)


def test_free_renders_carry_the_badge_after_the_users_logo(index):
    p = plan3()
    p.watermark.enabled = True
    p.watermark.position = "tl"
    p.music.track = "x"
    cmd = build(p, index, sources(index), RenderSpec(music_path=Path("/m.wav"), logo_path=Path("/logo.png"),
                                                     badge_path=Path("/badge.png")), Path("/o.mp4"))
    args = cmd.args
    assert args.index("/logo.png") < args.index("/badge.png")  # inputs: segments, music, logo, badge
    g = args[args.index("-filter_complex") + 1]
    assert "[4:v]scale=" in g and "[5:v]scale=" in g  # logo is input 4, badge input 5 (3 segments + music)
    assert "[vlogo][badge]overlay=W-w-" in g  # the user's logo is top-left, so the badge moves top-right
    assert g.count("[vout]") == 1


def test_paid_renders_have_no_badge(index):
    g = build(plan3(), index, sources(index), RenderSpec(), Path("/o.mp4")).args
    assert "badge" not in " ".join(g)


def test_silent_edit_skips_loudness_normalisation(index):
    """loudnorm on pure silence hands the AAC encoder NaNs and the render fails."""
    srcs = {k: Source(path=v.path, kind="video", width=v.width, height=v.height, has_audio=False)
            for k, v in sources(index).items()}
    g = build(plan3(), index, srcs, RenderSpec(), Path("/o.mp4")).args
    assert "loudnorm" not in g[g.index("-filter_complex") + 1]
    g = build(plan3(), index, sources(index), RenderSpec(), Path("/o.mp4")).args
    assert "loudnorm" in g[g.index("-filter_complex") + 1]


def test_caption_lines_never_end_on_a_weak_word():
    from app.render.captions import chunk_words
    words = [(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate("we walk into the kitchen of my dreams".split())]
    lines = [" ".join(w[0] for w in ch) for ch in chunk_words(words, 3, 40)]
    assert lines == ["we walk", "into the kitchen", "of my dreams"]
    assert not any(ln.split()[-1] in ("into", "the", "of", "my") for ln in lines)
    # a pause or full stop still ends the line where the speaker did
    words = [("go", 0, 0.3), ("to", 0.35, 0.6), ("the", 1.5, 1.8), ("shop.", 1.85, 2.2)]
    assert [len(ch) for ch in chunk_words(words, 3, 40)] == [2, 2]
    # a comma ends a line once it has more than one word
    words = [(w, i * 0.4, i * 0.4 + 0.3) for i, w in enumerate("into trades, and then, finally done".split())]
    assert [" ".join(w[0] for w in ch) for ch in chunk_words(words, 3, 40)] == ["into trades,", "and then,", "finally done"]


def test_bold_caption_lines_pop_in(index):
    p = plan3()
    p.captions.enabled, p.captions.style = True, "bold"
    ass = build_ass(p, index, 1080, 1920)
    assert r"{\fad(40,0)\fscx88\fscy88\t(0,90,\fscx100\fscy100)}" in ass
    # later words only move the highlight: no pop, and no size change that would shove the centred line sideways
    assert r"{\c&H004DE1FF&}" in ass
    assert "fscx108" not in ass


def _caption_plan(index, text: str, **caps) -> EditPlan:
    from app.plan.footage import Word
    a = index.assets["talk"].model_copy(deep=True)
    a.words = [Word(w=w, s=i * .4, e=i * .4 + .35) for i, w in enumerate(text.split())]
    index.assets["talk"] = a
    p = EditPlan(segments=[Segment(id="s1", asset_id="talk", start=0.0, end=len(text.split()) * .4)])
    p.captions.enabled = True
    for k, v in caps.items():
        setattr(p.captions, k, v)
    return p


def _lines(ass: str) -> list[str]:
    """The words of each caption event with its tags removed, leaving out invisible ones."""
    import re
    out = []
    for ln in ass.splitlines():
        if ln.startswith("Dialogue:"):
            text = ln.split(",,", 2)[-1].split(",,")[-1]
            out.append(re.sub(r"{[^}]*}", "", text.split(r"{\alpha&HFF&}")[0]).strip())
    return out


@pytest.mark.parametrize("style", ["bold", "clean", "boxed", "karaoke", "subtle", "spotlight", "serif", "pop", "minimal"])
@pytest.mark.parametrize("size", ["m", "xl"])
@pytest.mark.parametrize("frame", [(1080, 1920), (1080, 1080), (1920, 1080)])
def test_caption_lines_stay_inside_the_frame(index, style, size, frame):
    """Captions are one line and libass never re-wraps them, so width has to be right before they're drawn."""
    import re
    from app.render.captions import ASS_EM, text_width
    w, h = frame
    p = _caption_plan(index, "the international certification requirements completely transformed organisational "
                             "responsibilities when everybody started talking about what happened yesterday", style=style, size=size)
    ass = build_ass(p, index, w, h)
    fs = int(re.search(r"Style: Cap,[^,]+,(\d+),", ass).group(1)) / ASS_EM
    for line in _lines(ass):
        assert text_width(line, "Bold", fs) <= w * .9, line


@pytest.mark.parametrize("style", ["subtle", "pop"])
def test_words_arriving_one_by_one_keep_their_place(index, style):
    """The whole line is in every event, the unsaid part invisible: a growing centred line slides sideways."""
    p = _caption_plan(index, "one two", style=style, uppercase=False)
    ass = build_ass(p, index, 1080, 1920)
    events = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    assert "two" in events[0] and r"{\alpha&HFF&}" in events[0]
    assert r"\alpha" not in events[-1]


def test_a_caption_line_stays_at_one_height(index):
    """Regression: words are separate events, and a title ending mid-line made the line jump between two words."""
    import re
    p = _caption_plan(index, "one two three four five six", style="subtle", position="middle")
    p = apply_ops(p, parse_ops([{"op": "add_text", "kind": "title", "text": "Why I Teach", "duration": .6, "position": "lower"}]),
                  Context(index))
    caps = [ln for ln in build_ass(p, index, 1080, 1920).splitlines() if ln.startswith("Dialogue: 0,") and ",Cap," in ln]
    first_line = [re.search(r"\\pos\((\d+),(\d+)\)", c) for c in caps[:3]]
    assert len({m.group(2) if m else None for m in first_line}) == 1


def test_captions_placed_high_keep_off_the_face(index, monkeypatch):
    from app.plan import lint
    monkeypatch.setattr(lint, "face_at", lambda *a: (540, 600, 250))
    p = _caption_plan(index, "one two three", y=.31)
    ass = build_ass(p, index, 1080, 1920)
    assert r"\pos(540,595)" not in ass
    ys = {int(y) for y in __import__("re").findall(r"\\pos\(540,(\d+)\)", ass)}
    assert ys and all(y < 325 or y > 875 for y in ys)


def test_punch_in_alternates_on_jump_cuts(index):
    from app.render.builder import punch_zooms
    p = EditPlan(segments=[Segment(id="a", asset_id="talk", start=0.5, end=3), Segment(id="b", asset_id="talk", start=6, end=8),
                           Segment(id="c", asset_id="talk", start=9, end=10.4), Segment(id="d", asset_id="clip1", start=0, end=2),
                           Segment(id="e", asset_id="talk", start=11, end=12.8)], next_id=6)
    assert punch_zooms(p, index) == {}
    p = apply_ops(p, parse_ops([{"op": "punch_in", "amount": 1.2}]), Context(index))
    assert punch_zooms(p, index) == {"b": 1.2}  # a b c: normal tight normal; a new take resets
    p.segments[2].start = 9.2
    g = build(p, index, sources(index), RenderSpec(short_side=1080), Path("/o.mp4")).args
    graph = g[g.index("-filter_complex") + 1]
    # same-aspect source, tighter window centred on the face (x .45, y .35), scaled back to the frame
    assert "crop=w='trunc(iw/1.2000/2)*2':h='trunc(iw/1.777778/1.2000/2)*2':x='max(0,min(iw-ow,(0.4500)*iw-ow/2))'" in graph
    assert graph.count("/1.2000/2") == 2  # only clip b
    p.reframe.aspect = "9:16"
    graph = build(p, index, sources(index), RenderSpec(short_side=540), Path("/o.mp4")).args
    assert "crop=w='trunc(ih*0.562500/1.2000/2)*2':h='trunc(ih/1.2000/2)*2'" in " ".join(graph)


def test_talking_clips_are_levelled_before_the_duck(index):
    from app.render.builder import speech_gain_db
    index.assets["talk"].loudness = -31.0
    index.assets["clip1"].loudness = -40.0  # no speech: left alone
    p = EditPlan(segments=[Segment(id="a", asset_id="talk", start=0.5, end=3), Segment(id="b", asset_id="clip1", start=0, end=2)])
    assert speech_gain_db(index, p.segments[0]) == 11.0 and speech_gain_db(index, p.segments[1]) == 0.0
    p.music.track = "sunny_drive"
    g = build(p, index, sources(index), RenderSpec(music_path=Path("/m/s.wav")), Path("/o.mp4")).args
    graph = g[g.index("-filter_complex") + 1]
    assert graph.count("volume=11.0dB") == 1
    assert "release=1000" in graph


def test_camera_keeps_up_with_a_fast_lean_and_covers_the_whole_clip():
    from app.media.analyze import TRACK_POINTS, camera_path

    # a head sweeping across the frame and back, like a speaker leaning: a 9:16 crop of 16:9 is only .32 wide
    hits = [(t / 4, .45 + .3 * max(0, 1 - abs(t / 4 - 1.5))) for t in range(120)]
    path = camera_path(hits, 30)
    assert len(path) <= TRACK_POINTS and path[-1][0] >= 30
    ts, xs = zip(*path)
    assert all(abs(float(np.interp(t, ts, xs)) - x) < .1 for t, x in hits)


def test_captions_step_below_a_graphic_not_onto_the_face():
    from app.render.captions import _free_y

    H = 1920
    header, graph, face = (200, 360), (860, 1520), (340, 860)
    cap_h = 190
    y = _free_y(1420, [header, graph, face], cap_h, H, True)
    assert graph[1] <= y - cap_h / 4 and y + cap_h / 4 <= H * .86  # one line under the graph
    y = _free_y(1420, [header, (860, 1680), face], cap_h, H, True)  # no room anywhere: low, never on the face
    assert y > face[1]
    assert _free_y(1420, [(1300, 1500)], cap_h, H, True) == 1205  # nearest free spot when there's plenty of room
