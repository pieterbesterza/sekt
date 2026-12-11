"""Editor handoff (prompt 03.5): FCPXML 1.10, Premiere XML, CMX3600 EDL and SRT; Pro only except the SRT."""
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import handoff, services
from app.main import create_app
from app.plan.schema import EditPlan
from app.security import limiter
from app.store import ASSETS, PROJECTS, USERS, VERSIONS, SqliteStore, db, now_iso
from tests.test_access import as_user

MEDIA = {"a": handoff.Media("Interview A.mp4", 120.0), "b": handoff.Media("broll.mov", 30.0, has_audio=False)}


def _plan(**kw) -> EditPlan:
    return EditPlan.model_validate({
        "segments": [{"id": "s1", "asset_id": "a", "start": 10.0, "end": 14.0},
                     {"id": "s2", "asset_id": "a", "start": 30.0, "end": 34.0, "speed": 2.0},
                     {"id": "s3", "asset_id": "b", "start": 0.0, "end": 3.0, "muted": True}],
        "texts": [{"id": "t1", "text": "Meet *Sam*", "subtitle": "Founder", "start": 1.0, "duration": 2.0,
                   "kind": "lower_third"}],
        "overlays": [{"id": "o1", "asset_id": "b", "src_start": 5.0, "src_end": 7.0, "start": 1.0}], **kw})


def _secs(v: str) -> float:
    v = v.rstrip("s")
    if "/" in v:
        a, b = v.split("/")
        return int(a) / int(b)
    return float(v)


def test_fcpxml_keeps_source_ranges_speed_texts_and_length():
    plan = _plan()
    doc = handoff.fcpxml(plan, MEDIA, 30, 1920, 1080, "My edit")
    root = ET.fromstring(doc.split("\n", 2)[2])  # past the XML declaration and doctype
    assert root.tag == "fcpxml" and root.get("version") == "1.10"
    seq = root.find(".//sequence")
    assert abs(_secs(seq.get("duration")) - plan.total_duration()) < 1 / 30
    spine = [c for c in seq.find("spine") if c.tag == "asset-clip"]
    assert [round(_secs(c.get("offset")), 3) for c in spine] == [0.0, 4.0, 6.0]
    assert _secs(spine[0].get("start")) == 10.0 and _secs(spine[0].get("duration")) == 4.0
    tm = spine[1].find("timeMap")  # 2x speed: 2 s of timeline play 30-34 s of source
    pts = [(_secs(p.get("time")), _secs(p.get("value"))) for p in tm]
    assert pts == [(0.0, 30.0), (2.0, 34.0)]
    assert spine[2].find("adjust-volume") is not None  # muted clip
    title = spine[0].find("title")
    assert title is not None and "Meet Sam" in "".join(title.itertext()) and "Founder" in "".join(title.itertext())
    broll = spine[0].find("asset-clip")
    assert broll.get("lane") == "1" and _secs(broll.get("start")) == 5.0 and _secs(broll.get("duration")) == 2.0
    names = {a.get("name") for a in root.iter("asset")}
    assert names == {"Interview A.mp4", "broll.mov"}


def test_dissolves_split_the_overlap_and_keep_the_length():
    plan = _plan(transition={"type": "crossfade", "duration": 0.5})
    total = plan.total_duration()
    root = ET.fromstring(handoff.fcpxml(plan, MEDIA, 30, 1920, 1080, "x").split("\n", 2)[2])
    spine = list(root.find(".//spine"))
    assert [c.tag for c in spine].count("transition") == 2
    clips = [c for c in spine if c.tag == "asset-clip"]
    end = _secs(clips[-1].get("offset")) + _secs(clips[-1].get("duration"))
    assert abs(end - total) < 1.5 / 30
    for a, b in zip(clips, clips[1:]):  # end to end, no gaps or overlaps on the main track
        assert abs(_secs(a.get("offset")) + _secs(a.get("duration")) - _secs(b.get("offset"))) < 1e-6
    edl = handoff.edl(plan, MEDIA, 30, "x")
    assert "D    015" in edl and "* TO CLIP NAME: Interview A.mp4" in edl


def test_premiere_xml():
    plan = _plan()
    root = ET.fromstring(handoff.xmeml(plan, MEDIA, 25, 1920, 1080, "x").split("\n", 2)[2])
    assert root.tag == "xmeml"
    vtracks = root.findall("./sequence/media/video/track")
    assert len(vtracks) == 3  # edit, b-roll, titles
    items = vtracks[0].findall("clipitem")
    assert [(int(i.find("start").text), int(i.find("end").text)) for i in items] == [(0, 100), (100, 150), (150, 225)]
    assert (int(items[1].find("in").text), int(items[1].find("out").text)) == (750, 850)
    assert items[1].find(".//effectid").text == "timeremap"
    assert any(p.findtext("value") == "200" for p in items[1].iter("parameter"))
    assert "Meet Sam" in vtracks[2].find(".//parameter/value").text
    audio = root.findall("./sequence/media/audio/track/clipitem")
    assert len(audio) == 2  # the b-roll file has no sound; the speaking clips do
    assert len({f.get("id") for f in root.iter("file")}) == 2


def test_edl():
    edl = handoff.edl(_plan(), MEDIA, 30, "My edit!")
    lines = [ln for ln in edl.splitlines() if ln[:3].isdigit()]
    assert edl.startswith("TITLE: My edit_") and "FCM: NON-DROP FRAME" in edl
    assert lines[0].split()[-4:] == ["00:00:10:00", "00:00:14:00", "01:00:00:00", "01:00:04:00"]
    assert lines[1].split()[-4:] == ["00:00:30:00", "00:00:34:00", "01:00:04:00", "01:00:06:00"]
    assert "M2   AX002    060.0" in edl
    assert lines[2].split()[2] == "V"  # muted / silent clip: picture only


def test_srt():
    words = [("Hello", 0.5, 0.8), ("there.", 0.85, 1.2), ("Second", 2.5, 2.9), ("line", 3.0, 3.3)]
    s = handoff.srt(words)
    assert s.startswith("1\n00:00:00,500 --> 00:00:01,200\nHello there.\n")
    assert "2\n00:00:02,500 --> 00:00:03,300\nSecond line" in s


# ------------------------------------------------------------------ API: SRT free, timelines Pro

@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))) as c:
        yield c
    limiter.reset()


def test_handoff_gating(client):
    h = as_user(client, "hand")
    pid = client.post("/api/projects", headers=h, json={"name": "Big show"}).json()["id"]
    db().put(ASSETS, "a", {"uid": "hand", "project_id": pid, "filename": "Interview A.mp4", "status": "ready",
                           "kind": "video", "width": 1920, "height": 1080, "fps": 29.97, "duration": 120.0,
                           "has_audio": True, "created_at": now_iso()})
    db().put(VERSIONS, services.version_id(pid, 1), {"uid": "hand", "project_id": pid, "number": 1,
                                                    "plan": {"segments": [{"id": "s1", "asset_id": "a", "start": 0,
                                                                           "end": 5}]},
                                                    "prompt": "", "created_at": now_iso()})
    base = f"/api/projects/{pid}/versions/1/handoff"
    r = client.get(f"{base}/srt", headers=h)
    assert r.status_code == 200 and 'filename="Big-show-v1.srt"' in r.headers["content-disposition"]
    for fmt in ("fcpxml", "xml", "edl"):
        r = client.get(f"{base}/{fmt}", headers=h)
        assert r.status_code == 403 and "Pro" in r.json()["detail"], fmt
    db().update(USERS, "hand", {"plan": "creator",
                                "plan_until": (datetime.now(timezone.utc) + timedelta(days=9)).isoformat()})
    assert client.get(f"{base}/fcpxml", headers=h).status_code == 403  # Creator doesn't have it either
    db().update(USERS, "hand", {"plan": "pro"})
    r = client.get(f"{base}/fcpxml", headers=h)
    assert r.status_code == 200 and 'frameDuration="1/30s"' in r.text and "Interview A.mp4" in r.text
    assert client.get(f"{base}/edl", headers=h).text.startswith("TITLE: Big show")
    assert client.get(f"{base}/xml", headers=h).status_code == 200
    assert client.get(f"/api/projects/{pid}/versions/9/handoff/xml", headers=h).status_code == 404
    assert client.get(f"{base}/mov", headers=h).status_code == 422
    other = as_user(client, "nosy")
    assert client.get(f"{base}/srt", headers=other).status_code in (403, 404)
