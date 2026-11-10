"""The editing skills added to the agent: it sees the timeline it built, can take a bad draft back, gets errors it can
act on, finds and times things by the words spoken, and is told the truth about its budget."""
import json
from types import SimpleNamespace as NS

import pytest

from app.ai import agent as ag
from app.ai.agent import AgentEnv, AgentPlanner
from app.ai.planner import compact_context
from app.ai.types import PlannerRequest
from app.plan.footage import AssetIndex, FootageIndex, Sentence, Shot, Word
from app.plan.lint import lint
from app.plan.ops import Context, OpError, apply_ops, parse_ops
from app.plan.schema import EditPlan, Segment

SAY = "welcome back today we test the new camera and then we go to the beach it was a great day"


def index(shots: int = 2) -> FootageIndex:
    words = [Word(w=w, s=i * .5, e=i * .5 + .4) for i, w in enumerate(SAY.split())]
    a = AssetIndex(asset_id="a1", name="talk.mp4", duration=30, width=1080, height=1920, has_audio=True, words=words,
                   sentences=[Sentence(s=0, e=4.4, text="Welcome back, today we test the new camera."),
                              Sentence(s=4.5, e=9.4, text="And then we go to the beach, it was a great day.")],
                   shots=[Shot(start=i * 30 / shots, end=(i + 1) * 30 / shots, desc=f"shot {i} of a beach") for i in range(shots)])
    return FootageIndex(assets={"a1": a})


def call(name, **kw):
    return NS(type="tool_use", id=f"t{name}", name=name, input=kw)


def turn(*blocks, stop="tool_use"):
    return NS(content=list(blocks), stop_reason=stop, model="m",
              usage=NS(input_tokens=100, output_tokens=50, cache_read_input_tokens=0, cache_creation_input_tokens=0))


class Script:
    def __init__(self, *turns):
        self.turns = list(turns)
        self.requests = []

    def create(self, **kw):
        self.requests.append(json.loads(json.dumps(kw, default=lambda o: o.__dict__)))
        return self.turns.pop(0) if self.turns else turn(call("finish", reply="ok"))


def run(script, idx=None, plan=None, **kw):
    idx = idx or index()
    base = plan or EditPlan()

    def apply(ops):
        ctx = Context(idx)
        return apply_ops(base, parse_ops(ops), ctx), ctx.notes
    env = AgentEnv(apply=apply, summarize=lambda p: [f"{len(p.segments)} clips"], lint=lambda p: [],
                   stills=lambda p, ts: [(t, b"jpg") for t in ts], frames=lambda a, ts: [(t, b"jpg") for t in ts])
    req = PlannerRequest(message="edit it", plan=base, index=idx, version=0, versions=[], tracks=[], env=env, fence="tag", **kw)
    p = AgentPlanner("k", "claude-sonnet-5-5", client=script)
    return p, p.plan(req)


def result(script, n=1):
    """What the model was told after its n-th turn."""
    block = script.requests[n]["messages"][-1]["content"][0]
    return block, block["content"]


CUT = {"op": "set_segments", "segments": [{"asset_id": "a1", "start": 0, "end": 4.4}, {"asset_id": "a1", "start": 4.5, "end": 9.4}]}


# ---- 1. the edit comes back with its timeline

def test_an_edit_returns_the_ids_and_times_it_made():
    s = Script(turn(call("edit", ops=[CUT, {"op": "add_text", "kind": "card", "text": "Day one", "at": 1.0}])))
    run(s)
    out = json.loads(result(s)[1])
    clips = out["timeline"]["clips"]
    assert [c[1] for c in clips] == [1, 2] and all(c[0].startswith("s") and c[2] == "a1" for c in clips)
    assert clips[1][5] == pytest.approx(4.4)  # output start of the second clip
    tid, kind, at, _secs = out["timeline"]["texts"][0]
    assert tid.startswith("t") and kind == "card" and at == 1.0


# ---- 2. a bad draft can be taken back

def test_undo_last_drops_the_previous_edit_call():
    s = Script(turn(call("edit", ops=[CUT])), turn(call("edit", ops=[{"op": "color", "preset": "bw"}])),
               turn(call("edit", ops=[{"op": "color", "preset": "warm"}], undo_last=1)), turn(call("finish", reply="ok")))
    _p, res = run(s)
    assert res.ops == [CUT, {"op": "color", "preset": "warm"}]
    assert "1 earlier edit call" in json.loads(result(s, 3)[1])["undone"]


# ---- 3. errors say which op and what it takes

def test_a_wrong_field_names_the_op_and_its_fields():
    s = Script(turn(call("edit", ops=[CUT, {"op": "trim", "segment": 1, "seconds": 2}])))
    run(s)
    block, text = result(s)
    assert block["is_error"] and "op 2 (trim)" in text and "not a field" in text and "start_delta" in text


def test_an_unknown_op_gets_a_suggestion():
    s = Script(turn(call("edit", ops=[{"op": "add_texts", "text": "x"}])))
    run(s)
    assert "did you mean add_text" in result(s)[1]


def test_an_op_that_fails_while_applying_is_pointed_at():
    s = Script(turn(call("edit", ops=[CUT, {"op": "color", "preset": "warm"}, {"op": "update_text", "id": "t99", "text": "x"}])))
    _p, res = run(s)
    block, text = result(s)
    assert block["is_error"] and "op 3 of 3 (update_text)" in text and res.ops == []


# ---- 4. search: exact phrases, ranked, with where they sit in the edit

def test_find_moments_gives_word_times_and_the_output_time():
    plan = EditPlan(segments=[Segment(id="s1", asset_id="a1", start=4.5, end=9.4)], next_id=2)
    s = Script(turn(call("find_moments", query="go to the beach")))
    run(s, plan=plan)
    text = result(s)[1]
    data = json.loads(text[text.index("{"):text.rindex("}") + 1])
    first = data["said"][0]
    assert first["exact"] and first["start"] == 5.5 and first["in_edit_at"] == 1.0
    assert data["shown"] and "tag" in text  # footage text comes back fenced


# ---- 5. nothing is silently cut off

def test_a_long_transcript_pages_instead_of_stopping(monkeypatch):
    monkeypatch.setattr(ag, "PAGE_WORDS", 5)
    s = Script(turn(call("read_transcript", asset_id="a1")), turn(call("read_transcript", in_edit=True)))
    run(s, plan=EditPlan(segments=[Segment(id="s1", asset_id="a1", start=4.5, end=9.4)], next_id=2))
    src, cut = result(s)[1], result(s, 2)[1]
    assert '"more_from":2.5' in src
    assert '[0.0,0.4,"then","s1"]' in cut  # the draft's own clock, with the clip each word is in


def test_every_shot_of_a_long_clip_can_be_listed():
    s = Script(turn(call("list_shots", asset_id="a1", start=0, end=30)))
    run(s, idx=index(shots=45))
    assert result(s)[1].count("of a beach") == 45


# ---- 6. placing things on spoken words

def test_said_puts_a_text_on_the_word_and_it_stays_there():
    idx = index()
    ops = [CUT, {"op": "add_text", "kind": "card", "text": "Beach!", "said": "the beach"},
           {"op": "sfx", "sound": "pop", "said": "the beach"}]
    p = apply_ops(EditPlan(), parse_ops(ops), Context(idx))
    assert p.texts[0].start == pytest.approx(6.4, abs=.05) and p.texts[0].anchor == "segment"
    assert p.sfx[0].start == pytest.approx(6.4, abs=.05)
    moved = apply_ops(p, parse_ops([{"op": "delete", "segments": [1]}]), Context(idx))
    assert moved.texts[0].start == pytest.approx(2.0, abs=.05)  # the first clip went; the text is still on the word


def test_said_words_that_are_not_in_the_edit_are_refused():
    with pytest.raises(OpError, match="isn't spoken"):
        apply_ops(EditPlan(), parse_ops([CUT, {"op": "add_text", "text": "x", "said": "to the moon"}]), Context(index()))


# ---- 7. the checklist catches more

def test_the_checklist_flags_a_cut_off_thought_a_repeat_and_missing_captions():
    idx = index()
    p = EditPlan(segments=[Segment(id="s1", asset_id="a1", start=0, end=3.0), Segment(id="s2", asset_id="a1", start=12, end=20),
                           Segment(id="s3", asset_id="a1", start=12, end=20)], next_id=4)
    notes = " | ".join(lint(p, idx))
    assert "stops mid-sentence" in notes and "same footage back to back" in notes
    whole = EditPlan(segments=[Segment(id="s1", asset_id="a1", start=0, end=4.4), Segment(id="s2", asset_id="a1", start=4.5, end=9.4)],
                     next_id=3)
    notes = " | ".join(lint(whole, idx))
    assert "captions are off" in notes and "mid-sentence" not in notes
    whole.captions.enabled = True
    assert "captions are off" not in " | ".join(lint(whole, idx))


def test_the_checklist_flags_a_missed_length():
    p = EditPlan(segments=[Segment(id="s1", asset_id="a1", start=0, end=9.4)], next_id=2, target_duration=30)
    assert any("30s was asked for" in w for w in lint(p, index()))


# ---- 8. ops people ask for

def test_trim_to_exact_source_times_and_music_fade():
    idx = index()
    p = apply_ops(EditPlan(), parse_ops([CUT, {"op": "trim", "segment": 1, "start": 1.0, "end": 99}]), Context(idx))
    assert p.segments[0].start == pytest.approx(1.0, abs=.3) and p.segments[0].end <= 30
    q = apply_ops(p, parse_ops([{"op": "music", "track": "x", "fade_out": 0}]), Context(idx))
    assert q.music.fade_out == 0


def test_a_text_can_sit_late_in_a_long_clip():
    idx = index()
    ops = [{"op": "set_segments", "segments": [{"asset_id": "a1", "start": 0, "end": 30}]},
           {"op": "add_text", "kind": "card", "text": "Late", "segment": 1, "offset": 25}]
    assert apply_ops(EditPlan(), parse_ops(ops), Context(idx)).texts[0].start == pytest.approx(25)


# ---- 9 + 10. the model knows where the user is looking and what earlier turns did

def test_the_context_carries_the_viewer_and_what_each_turn_changed():
    idx = index()
    req = PlannerRequest(message="cut here", plan=EditPlan(), index=idx, version=0, versions=[], tracks=[],
                         history=[{"role": "assistant", "text": "Done.", "did": ["Added captions"]}] * 20,
                         focus={"playhead": 3.2, "clip_at_playhead": "s1", "selected_clip": "s2"})
    ctx = compact_context(req)
    assert ctx["viewer"]["selected_clip"] == "s2" and len(ctx["recent_chat"]) == 12
    assert ctx["recent_chat"][0]["did"] == ["Added captions"]


# ---- 11. the budget is honest

def test_a_run_that_hits_its_limit_says_so_and_keeps_the_work():
    s = Script(*[turn(call("edit", ops=[CUT] if i == 0 else [{"op": "color", "preset": "warm"}])) for i in range(40)])
    _p, res = run(s)
    assert "ran out of time" in res.reply and "2 clips" in res.reply and res.ops[0] == CUT
    last = json.loads(s.requests[-1]["messages"][-1]["content"][0]["content"])
    assert last["turns_left"] == 1 and last["last_step"] == "call finish now"


def test_a_run_that_did_nothing_does_not_claim_an_edit():
    s = Script(*[turn(call("find_moments", query="beach")) for _ in range(40)])
    _p, res = run(s)
    assert res.ops == [] and "before I changed anything" in res.reply
