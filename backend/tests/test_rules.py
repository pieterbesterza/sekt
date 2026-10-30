from __future__ import annotations

import pytest

from app.ai.rules import parse_time, try_rules


@pytest.mark.parametrize("msg,ops,action", [
    ("undo", [], {"type": "undo"}),
    ("Undo that", [], {"type": "undo"}),
    ("redo", [], {"type": "redo"}),
    ("go back to version 2", [], {"type": "revert", "version": 2}),
    ("export for TikTok", [], {"type": "export", "preset": "tiktok"}),
    ("export for YouTube Shorts", [], {"type": "export", "preset": "shorts"}),
    ("export 1080p", [], {"type": "export", "preset": "youtube"}),
    ("make it vertical", [{"op": "reframe", "aspect": "9:16", "mode": "subject"}], None),
    ("make it square", [{"op": "reframe", "aspect": "1:1", "mode": "subject"}], None),
    ("add captions", [{"op": "captions", "enabled": True}], None),
    ("add captions, big and yellow", None, None),
    ("big yellow captions", [{"op": "captions", "enabled": True, "size": "l", "highlight": "#FFE14D"}], None),
    ("remove captions", [{"op": "captions", "enabled": False}], None),
    ("warmer colours", [{"op": "color", "preset": "warm"}], None),
    ("make it warmer", [{"op": "color", "preset": "warm"}], None),
    ("black and white", [{"op": "color", "preset": "bw"}], None),
    ("remove the ums and long pauses", [{"op": "remove_fillers"}, {"op": "remove_silences"}], None),
    ("remove the ums", [{"op": "remove_fillers"}], None),
    ("less shaky", [{"op": "stabilize", "enabled": True}], None),
    ("smooth crossfades between clips", [{"op": "transition", "type": "crossfade", "duration": 0.5}], None),
    ("cut 0:10 to 0:25", [{"op": "cut_range", "start": 10.0, "end": 25.0}], None),
    ("make it exactly 30 seconds", [{"op": "length", "seconds": 30.0}], None),
    ("shorter, 30 seconds", [{"op": "length", "seconds": 30.0}], None),
    ("swap clip 2 and 3", [{"op": "swap", "a": 2, "b": 3}], None),
    ("make it vertical, add captions and export for tiktok", [
        {"op": "reframe", "aspect": "9:16", "mode": "subject"}, {"op": "captions", "enabled": True}],
     {"type": "export", "preset": "tiktok", "after_ops": True}),
])
def test_rules(msg, ops, action):
    res = try_rules(msg, 5)
    if ops is None:  # handled, but we only check it parsed
        assert res is not None
        assert any(o["op"] == "captions" for o in res.ops)
        return
    assert res is not None, msg
    assert res.ops == ops
    assert res.action == action


@pytest.mark.parametrize("msg", [
    "Make a 45-second vertical video from these clips, best shots only, upbeat music cut to the beat",
    "keep only the part about gardening",
    "start with the shot of the sunset",
    "shorter",
    "add the title 'Cape Town 2026' at the start",
])
def test_rules_defer_to_llm(msg):
    assert try_rules(msg, 5) is None


def test_parse_time():
    assert parse_time("0:10") == 10
    assert parse_time("1:02.5") == 62.5
    assert parse_time("12s") == 12
    assert parse_time("abc") is None


@pytest.mark.parametrize("msg,expected", [
    ("captions at the top", [{"op": "captions", "enabled": True, "position": "top"}]),
    ("move the subtitles to the middle", [{"op": "captions", "enabled": True, "position": "middle"}]),
    ("pop captions", [{"op": "captions", "enabled": True, "style": "pop"}]),
    ("tiktok captions", [{"op": "captions", "enabled": True, "style": "pop"}]),
    ("louder music", [{"op": "music", "volume": 0.65}]),
    ("make the music quieter", [{"op": "music", "volume": 0.15}]),
    ("add some chill music", [{"op": "music", "mood": "chill"}]),
    ("speed it up", [{"op": "speed", "factor": 1.25}]),
    ("slow motion", [{"op": "speed", "factor": 0.5}]),
    ("remove the title", [{"op": "remove_text", "kind": "title"}]),
    ("zoom transitions", [{"op": "transition", "type": "zoom"}]),
    ("dip to black", [{"op": "transition", "type": "dip_black"}]),
    ("start with the best moment", [{"op": "hook"}]),
    ("add my logo", [{"op": "watermark", "enabled": True}]),
    ("remove the watermark", [{"op": "watermark", "enabled": False}]),
    ("vintage look", [{"op": "color", "preset": "vintage"}]),
    ("teal and orange", [{"op": "color", "preset": "teal_orange"}]),
    ("make it vibrant", [{"op": "color", "preset": "vibrant"}]),
])
def test_editing_upgrade_rules(msg, expected):
    res = try_rules(msg, 3)
    assert res is not None and res.ops == expected, (msg, res and res.ops)


def test_quoted_titles_keep_their_capitals():
    res = try_rules('add a title "Summer Sale 2026"', 3)
    assert res.ops == [{"op": "remove_text", "kind": "title"}, {"op": "add_text", "kind": "title", "text": "Summer Sale 2026"}]
    res = try_rules("end card 'Follow for more'", 3)
    assert res.ops == [{"op": "add_text", "kind": "end_card", "text": "Follow for more", "at": "end"}]


def test_punch_in_rules():
    from app.ai.rules import try_rules
    for m in ("add punch-ins", "zoom in on the cuts", "punch in on every jump cut"):
        assert try_rules(m, 5).ops == [{"op": "punch_in", "enabled": True}]
    assert try_rules("remove the punch-ins", 5).ops == [{"op": "punch_in", "enabled": False}]
