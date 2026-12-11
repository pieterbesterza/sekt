"""The faster edit loop: viewer handles (manual ops), version names/stars and Free's history limit, suggestion chips
and the in-browser preview recipe."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import services
from app.main import create_app
from app.plan.ops import Context, OpError, apply_ops, parse_ops
from app.plan.schema import EditPlan, Segment
from app.plan.suggest import suggestions
from app.plans import PLANS, public_plans
from app.render import builder
from app.render.live import live_layout
from app.security import limiter
from app.store import ASSETS, USERS, SqliteStore, db, now_iso

from test_studio import edited_project, user


@pytest.fixture
def client(tmp_path, monkeypatch, index):
    monkeypatch.setattr(services, "project_index", lambda assets: index)
    monkeypatch.setattr(services, "beats_for", lambda pid, t: [])
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def paid(uid: str, plan: str = "creator") -> None:
    db().update(USERS, uid, {"plan": plan, "plan_until": "2999-01-01T00:00:00+00:00"})


def montage():
    return EditPlan(segments=[Segment(id="s1", asset_id="clip1", start=0, end=6),
                              Segment(id="s2", asset_id="clip2", start=0, end=6)], next_id=3)


# --- 2.2 direct manipulation -------------------------------------------------------------------------------------

def test_reframe_box_drag_is_a_manual_crop(index):
    p = apply_ops(montage(), parse_ops([{"op": "reframe", "aspect": "9:16", "mode": "manual", "x": 0.3}]), Context(index))
    assert p.reframe.mode == "manual" and p.reframe.x == 0.3 and p.reframe.y == 0.5
    assert builder.crop_center(p, index, p.segments[0]) == (0.3, 0.5)
    back = apply_ops(p, parse_ops([{"op": "reframe", "aspect": "9:16"}]), Context(index))
    assert back.reframe.x is None and builder.crop_center(back, index, back.segments[0]) == builder.subject_center(index, back.segments[0])
    with pytest.raises(OpError):
        apply_ops(montage(), parse_ops([{"op": "reframe", "aspect": "9:16", "mode": "manual"}]), Context(index))
    with pytest.raises(Exception):
        parse_ops([{"op": "reframe", "aspect": "9:16", "mode": "manual", "x": 1.5}])


def test_viewer_gestures_are_free_undoable_versions(client, index):
    h = user(client, "drag")
    pid = edited_project(client, h, "drag", index)
    bal = db().get(USERS, h["Authorization"].split(":")[1]).get("credits")
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={
        "ops": [{"op": "reframe", "aspect": "9:16", "mode": "manual", "x": 0.4, "y": 0.5}], "label": "Moved the frame"})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["reframe"]["x"] == 0.4
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "add_text", "text": "Hi"}], "label": "t"})
    tid = client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["texts"][0]["id"]
    r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "update_text", "id": tid, "y": 0.3, "size": "l"}],
                                                                  "label": "Moved the title"})
    assert r.status_code == 200, r.text
    t = client.get(f"/api/projects/{pid}", headers=h).json()["plan"]["texts"][0]
    assert t["y"] == 0.3 and t["size"] == "l"
    assert db().get(USERS, h["Authorization"].split(":")[1]).get("credits") == bal  # no AI, no credits


# --- 2.3 version tree ---------------------------------------------------------------------------------------------

def test_name_and_star_versions(client, index):
    h = user(client, "nm")
    pid = edited_project(client, h, "nm", index)
    r = client.patch(f"/api/projects/{pid}/versions/1", headers=h, json={"name": "  Clean   cut ", "starred": True})
    assert r.status_code == 200 and r.json()["name"] == "Clean cut" and r.json()["starred"] is True
    v = client.get(f"/api/projects/{pid}", headers=h).json()["versions"][0]
    assert v["name"] == "Clean cut" and v["starred"] and v["parent"] == 0
    assert client.patch(f"/api/projects/{pid}/versions/99", headers=h, json={"name": "x"}).status_code == 404
    other = user(client, "nosy")
    assert client.patch(f"/api/projects/{pid}/versions/1", headers=other, json={"name": "x"}).status_code in (403, 404)


def _edits(client, h, pid, k):
    for i in range(k):
        r = client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": [{"op": "color", "brightness": round(0.01 * ((i % 40) + 1), 2) * (1 if i % 2 else -1)}],
                                                                      "label": f"e{i}"})
        assert r.status_code == 200, r.text


def test_free_keeps_the_last_20_versions_starred_last(client, index):
    assert PLANS["free"].limits.versions_kept == 20
    h = user(client, "fr")
    pid = edited_project(client, h, "fr", index)  # v1
    client.patch(f"/api/projects/{pid}/versions/1", headers=h, json={"starred": True})
    _edits(client, h, pid, 24)  # v2..v25
    st = client.get(f"/api/projects/{pid}", headers=h).json()
    nums = [v["number"] for v in st["versions"]]
    assert len(nums) == 20 and 1 in nums and st["current_version"] == 25  # the starred one survives
    assert nums[1:] == list(range(7, 26))
    parents = {v["number"]: v["parent"] for v in st["versions"]}
    assert parents[7] in nums or parents[7] == 0  # pruned parents are skipped, so undo still works
    assert client.post(f"/api/projects/{pid}/versions/{parents[25]}/activate", headers=h).status_code == 200


def test_paid_plans_keep_every_version(client, index):
    assert PLANS["creator"].limits.versions_kept is None and PLANS["pro"].limits.versions_kept is None
    h = user(client, "cr")
    paid("cr")
    pid = edited_project(client, h, "cr", index)
    _edits(client, h, pid, 22)
    assert len(client.get(f"/api/projects/{pid}", headers=h).json()["versions"]) == 23
    assert {p["id"]: p["limits"]["versions_kept"] for p in public_plans()} == {"free": 20, "creator": None, "pro": None}


def test_a_lapsed_plan_trims_like_free(client, index):
    h = user(client, "lapse")
    db().update(USERS, "lapse", {"plan": "pro", "plan_until": "2000-01-01T00:00:00+00:00"})
    pid = edited_project(client, h, "lapse", index)
    _edits(client, h, pid, 21)
    assert len(client.get(f"/api/projects/{pid}", headers=h).json()["versions"]) == 20


# --- 2.4 suggestion chips -----------------------------------------------------------------------------------------

def test_chips_follow_the_state_and_say_what_costs(index):
    p = montage()
    chips = suggestions(p, index, "s2")
    ids = [c["id"] for c in chips]
    assert ids[:3] == ["speed", "freeze", "replace"] and len(chips) <= 4
    by = {c["id"]: c for c in chips}
    assert by["speed"]["kind"] == "edit" and not by["speed"]["ai"] and by["speed"]["ops"][0]["segment"] == "s2"
    assert by["replace"]["ai"] is True  # needs the AI: the chip shows a credit hint
    free = [c for c in suggestions(p, index) if c["kind"] == "chat" and not c["ai"]]
    assert {c["id"] for c in free} >= {"captions", "music"}
    p.captions.enabled = True
    assert "captions" not in [c["id"] for c in suggestions(p, index)]
    assert suggestions(EditPlan(), index) == []


def test_chip_edits_are_manual_ops_and_apply(index):
    p = montage()
    for c in suggestions(p, index, "s1"):
        if c["kind"] == "edit":
            from app.api.studio import MANUAL_OPS
            assert all(o["op"] in MANUAL_OPS for o in c["ops"])
            apply_ops(p, parse_ops(c["ops"]), Context(index))


def test_free_chips_cost_nothing(client, index):
    h = user(client, "chip")
    pid = edited_project(client, h, "chip", index)
    chips = client.get(f"/api/projects/{pid}/suggestions", headers=h).json()["chips"]
    free = next(c for c in chips if c["kind"] == "chat" and not c["ai"])
    bal = db().get(USERS, h["Authorization"].split(":")[1]).get("credits")
    r = client.post(f"/api/projects/{pid}/chat", headers=h, json={"message": free["prompt"]})
    assert r.status_code == 200, r.text
    assert db().get(USERS, h["Authorization"].split(":")[1]).get("credits") == bal
    seg = client.get(f"/api/projects/{pid}", headers=h).json()["timeline"][0]["id"]
    chips = client.get(f"/api/projects/{pid}/suggestions", headers=h, params={"selected": seg}).json()["chips"]
    edit = next(c for c in chips if c["kind"] == "edit")
    assert client.post(f"/api/projects/{pid}/edit", headers=h, json={"ops": edit["ops"], "label": edit["edit_label"]}).status_code == 200
    assert db().get(USERS, h["Authorization"].split(":")[1]).get("credits") == bal


# --- 2.1 in-browser preview ---------------------------------------------------------------------------------------

def test_live_recipe_matches_the_render_layout(index):
    talk = EditPlan(segments=[Segment(id="s1", asset_id="talk", start=0, end=6), Segment(id="s2", asset_id="talk", start=6, end=12)], next_id=3)
    p = apply_ops(talk, parse_ops([{"op": "reframe", "aspect": "9:16"}, {"op": "captions", "enabled": True},
                                        {"op": "add_text", "text": "Big news", "y": 0.3},
                                        {"op": "transition", "type": "crossfade", "duration": 0.5}]), Context(index))
    L = live_layout(p, index)
    assert (L["width"], L["height"]) == (1080, 1920)
    assert [s["id"] for s in L["segments"]] == ["s1", "s2"] and L["segments"][1]["in"]["overlap"] > 0
    assert L["texts"][0]["lines"] == ["Big news"] and abs((L["texts"][0]["top"] + L["texts"][0]["bottom"]) / 2 - 0.3 * 1920) < 2
    assert L["captions"] and all(c["text"] for c in L["captions"])
    assert L["total"] == pytest.approx(p.total_duration())


def test_live_recipe_lists_what_it_cannot_draw(index):
    p = apply_ops(montage(), parse_ops([{"op": "add_element", "kind": "line_chart", "props": {"points": [1, 5]}}]), Context(index))
    L = live_layout(p, index)
    assert "motion graphics" in L["skipped"] and L["elements"][0]["movable"]


def test_live_endpoint_is_owner_only_and_free(client, index):
    h = user(client, "lv")
    pid = edited_project(client, h, "lv", index)
    r = client.get(f"/api/projects/{pid}/versions/1/live", headers=h)
    assert r.status_code == 200 and "segments" in r.json() and "proxies" in r.json()
    assert client.get(f"/api/projects/{pid}/versions/1/live", headers=user(client, "x2")).status_code in (403, 404)
    assert client.get(f"/api/projects/{pid}/versions/9/live", headers=h).status_code == 404
