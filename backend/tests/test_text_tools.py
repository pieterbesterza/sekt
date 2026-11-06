"""On-screen text tools: look, position and clip anchoring; captions vs texts on silent footage; and the AI can't
claim a change that isn't on screen."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.plan.ops import Context, apply_ops, no_visible_change, parse_ops
from app.plan.schema import EditPlan, Segment, TextItem
from app.store import VERSIONS, db
from tests.test_credits import FakeAI, client, fake_ai, me, project, user  # noqa: F401 - shared fixtures

SILENT = [{"asset_id": "clip1", "start": 0, "end": 4}, {"asset_id": "clip2", "start": 0, "end": 4},
          {"asset_id": "clip3", "start": 0, "end": 4}]


def silent_plan(index) -> EditPlan:
    p = apply_ops(EditPlan(), parse_ops([{"op": "set_segments", "segments": SILENT}]), Context(index))
    return apply_ops(p, parse_ops([
        {"op": "add_text", "kind": "card", "text": "Precision *cuts*", "segment": 2, "offset": 0.5},
        {"op": "add_text", "kind": "end_card", "text": "Get your free quote", "subtitle": "Link in bio"},
    ]), Context(index))


def test_new_texts_get_the_short_form_look_and_follow_their_clip(index):
    p = silent_plan(index)
    card, end = p.texts
    assert (card.style, card.animation, card.anchor) == ("box", "pop", "segment")
    assert card.start == pytest.approx(4.5)  # clip 2 starts at 4 s, + 0.5
    p2 = apply_ops(p, parse_ops([{"op": "move", "segment": 2, "to_position": 1}]), Context(index))
    assert p2.texts[0].start == pytest.approx(0.5)  # the popup moved with its clip
    assert end.style == "statement" and end.anchor == "end"


def test_text_style_moves_and_recolours_every_text(index):
    p = apply_ops(silent_plan(index), parse_ops([{"op": "text_style", "position": "bottom", "color": "#ffe500",
                                                  "accent": "#22C55E"}]), Context(index))
    assert {(t.position, t.color, t.accent) for t in p.texts} == {("bottom", "#FFE500", "#22C55E")}
    p = apply_ops(p, parse_ops([{"op": "update_text", "id": p.texts[0].id, "style": "highlight", "at": 1.0}]),
                  Context(index))
    assert p.texts[0].style == "highlight" and p.texts[0].anchor == "time" and p.texts[0].start == 1.0
    with pytest.raises(ValidationError):
        parse_ops([{"op": "text_style", "color": "yellow"}])


def test_caption_settings_on_silent_footage_are_not_a_visible_change(index):
    p = silent_plan(index)
    ops = parse_ops([{"op": "captions", "position": "bottom", "color": "#22D3EE"}])
    why = no_visible_change(p, apply_ops(p, ops, Context(index)), ops, index)
    assert why and "no speech" in why and p.texts[0].id in why  # tells the AI which texts to change instead
    ops = parse_ops([{"op": "text_style", "position": "bottom"}])
    assert no_visible_change(p, apply_ops(p, ops, Context(index)), ops, index) is None


def _silent_project(client, index):
    h = user(client, "ana")
    pid = project(client, h, "ana", index)
    FakeAI.result = {"ops": [{"op": "set_segments", "segments": SILENT},
                             {"op": "add_text", "kind": "card", "text": "Precision cuts", "segment": 1}],
                     "reply": "Cut it."}
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "make an ad"})
    return h, pid


def _texts(pid, n):
    return db().get(VERSIONS, f"{pid}_{n}")["plan"]["texts"]


def test_the_captions_on_a_silent_video_means_the_words_on_screen(client, index):
    """The real report: "captions at the bottom, more colourful" changed caption settings nobody could see."""
    h, pid = _silent_project(client, index)
    before = me(client, h)["credits"]["total"]
    FakeAI.result = {"ops": [{"op": "captions", "position": "bottom", "color": "#22D3EE", "highlight": "#FF4FA3"}],
                     "reply": "Moved the captions to the bottom and made them colourful."}
    r = client.post(f"/api/projects/{pid}/chat", headers=h,
                    json={"message": "Have the captions at the bottom of the screen, and make the captions more colorful"})
    msg = r.json()["messages"][-1]
    assert msg["data"]["kind"] == "edit" and msg["data"]["version"] == 2
    assert [(t["position"], t["color"], t["accent"]) for t in _texts(pid, 2)] == [("bottom", "#22D3EE", "#FF4FA3")]
    assert me(client, h)["credits"]["total"] == before - 1  # a real, visible edit


def test_an_edit_that_changes_nothing_is_refused_and_free(client, index):
    h, pid = _silent_project(client, index)
    before, calls = me(client, h)["credits"]["total"], FakeAI.calls
    FakeAI.result = {"ops": [{"op": "captions", "uppercase": False}], "reply": "Done, captions are lower case."}
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "lower case captions"})
    msg = r.json()["messages"][-1]
    assert msg["data"]["kind"] == "error" and "no credits were used" in msg["text"]
    assert FakeAI.calls == calls + 2  # it was told why and got one more try
    assert me(client, h)["credits"]["total"] == before and db().get(VERSIONS, f"{pid}_2") is None


def test_instant_caption_request_on_silent_video_moves_the_texts(client, index):
    h, pid = _silent_project(client, index)
    calls = FakeAI.calls
    client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": "captions at the bottom please, cyan"})
    assert FakeAI.calls == calls  # the free instant path handled it, colour included
    assert (_texts(pid, 2)[0]["position"], _texts(pid, 2)[0]["color"]) == ("bottom", "#3DF5FF")


def test_plan_without_new_fields_still_loads(index):
    """Plans saved before text looks existed render as before (box, fade)."""
    old = {"segments": [Segment(id="s1", asset_id="clip1", start=0, end=3).model_dump()],
           "texts": [{"id": "t1", "kind": "card", "text": "Old", "start": 1, "duration": 2, "anchor": "time"}]}
    t = EditPlan.model_validate(old).texts[0]
    assert (t.style, t.animation, t.position) == ("box", "fade", None)


def test_icons_in_text_and_as_a_leading_icon(index):
    from app.render import icons
    from app.render.captions import build_ass
    p = apply_ops(silent_plan(index), parse_ops([
        {"op": "add_text", "kind": "card", "text": ":phone: Call *012 345 6789*", "style": "panel", "at": 1.0},
        {"op": "add_text", "kind": "card", "text": "Get a quote", "style": "button", "icon": "arrow_forward",
         "animation": "pulse", "at": 6.0},
    ]), Context(index))
    ass = build_ass(p, index, 1080, 1920)
    assert ass.count(r"\fn" + icons.ICON_FONT) == 2 and icons.glyph("phone") in ass and icons.glyph("arrow_forward") in ass
    assert r"\p1" in ass  # the panel and the button are drawn shapes
    with pytest.raises(Exception, match="did you mean"):
        apply_ops(p, parse_ops([{"op": "add_text", "text": "Call :phonee: now"}]), Context(index))
    with pytest.raises(ValidationError):
        parse_ops([{"op": "update_text", "id": "t1", "icon": "not_an_icon_at_all"}])


def test_emoji_become_icons(index):
    from app.render import icons
    from app.render.captions import words_with_accent
    words = [w for w, _ in words_with_accent("🔥 Hot deal ⭐️ 🦄")]
    assert words == [":local_fire_department:", "Hot", "deal", ":star:"]  # no icon for the unicorn: dropped
    assert icons.glyph("local_fire_department")


def test_cta_styles_lay_out_inside_the_frame_without_overlap(index):
    from app.render.captions import layout_texts
    p = apply_ops(EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=0, end=10)]), parse_ops([
        {"op": "add_text", "kind": "end_card", "text": "Get your *free quote* today",
         "subtitle": "Tap the link in bio", "style": "button", "at": 1.0, "duration": 5},
        {"op": "add_text", "kind": "card", "text": "Free quote | Same-day install | 10-year warranty | Insured",
         "style": "list", "at": 1.0, "duration": 5, "position": "center"},
        {"op": "add_text", "kind": "card", "text": "50% OFF", "style": "sticker", "at": 1.0, "position": "center"},
    ]), Context(index))
    placed = layout_texts(p, 1080, 1920)
    assert len(placed) == 3
    for i, a in enumerate(placed):
        assert 0.07 * 1920 <= a.band[0] and a.band[1] <= 0.80 * 1920
        for b in placed[i + 1:]:
            assert not (a.band[0] < b.band[1] and b.band[0] < a.band[1])
    button = next(x for x in placed if any("T_" in e and "free" in e for e in x.events))
    text_event = next(e for e in button.events if ",T_" in e)
    assert r"\N" not in text_event.split("}", 1)[1]  # a button stays on one line


def test_popups_are_small_rounded_boxes():
    from app.render.captions import layout_texts
    p = EditPlan(texts=[TextItem(id="t1", kind="card", text="12 years teaching", style="box", duration=3)])
    placed = layout_texts(p, 1080, 1920)[0]
    assert any(r"\p1" in e for e in placed.events), "the box is drawn as a shape, so its corners can be round"
    assert placed.band[1] - placed.band[0] < 1920 * .1, "short popups stay on one line"
    assert placed.band[0] >= 1920 * .08, "popups stay below the badge"
