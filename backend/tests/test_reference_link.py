"""Copying a style from a link: what gets through the fence, the limits, and what people hear when it fails."""
from __future__ import annotations

import json
import shutil
import sys

import pytest

from app import jobs, services
from app.ai import vision
from app.media import fetch
from app.plan.footage import AssetIndex, FootageIndex, Word
from app.plan.trends import dna_ops, picked_reference, style_view
from app.store import ASSETS, MESSAGES, PROJECTS, db
from test_access import as_user, client, tiny_video  # noqa: F401


@pytest.mark.parametrize("raw,url,site", [
    ("https://www.instagram.com/reel/abc/?igsh=1", "https://www.instagram.com/reel/abc/?igsh=1", "Instagram"),
    ("  https://youtu.be/abc  ", "https://youtu.be/abc", "YouTube"),
    ("http://m.youtube.com/watch?v=abc#t=4", "https://m.youtube.com/watch?v=abc", "YouTube"),
    ("www.tiktok.com/@a/video/1", "https://www.tiktok.com/@a/video/1", "TikTok"),
    ("Look at this! https://vm.tiktok.com/ZT1/ so good", "https://vm.tiktok.com/ZT1/", "TikTok"),
    ("https://x.com/a/status/1", "https://x.com/a/status/1", "X"),
    ("https://fb.watch/abc/", "https://fb.watch/abc/", "Facebook"),
])
def test_links_we_accept(raw, url, site):
    assert fetch.clean_link(raw) == (url, site)


@pytest.mark.parametrize("raw", [
    "https://example.com/video.mp4", "https://youtube.com.evil.example/watch?v=a", "https://evilyoutube.com/watch?v=a",
    "https://www.youtube.com@evil.example/a", "https://user:pw@youtube.com/watch?v=a", "https://evil.example\\@youtube.com/a",
    "http://169.254.169.254/computeMetadata/v1/", "http://localhost:8080/x", "file:///etc/passwd", "ftp://youtube.com/a",
    "https://youtube.com:8443/watch?v=a", "https://www.instagram.com/", "--exec=whoami", "not a link", "https://[bad/",
])
def test_links_we_refuse(raw):
    with pytest.raises(fetch.LinkError):
        fetch.clean_link(raw)


def test_the_command_is_fenced():
    cmd = fetch._command("https://youtu.be/a", fetch.Path("/tmp/x"), 600)
    assert cmd[-2:] == ["--", "https://youtu.be/a"]  # the link can never be read as an option
    assert "--ignore-config" in cmd and "--no-playlist" in cmd
    allowed = cmd[cmd.index("--use-extractors") + 1]
    assert "generic" not in allowed and "default" not in allowed and "all" not in allowed.split(",")
    assert "!is_live & duration<=?600" in cmd
    assert not any(a.startswith("--cookies") for a in cmd)


def fake_tool(monkeypatch, tmp_path, body: str) -> None:
    script = tmp_path / "fake.py"
    script.write_text(body)
    monkeypatch.setattr(fetch, "_command", lambda url, folder, secs: [sys.executable, str(script), str(folder)])


def test_download_returns_the_finished_file(monkeypatch, tmp_path):
    fake_tool(monkeypatch, tmp_path, "import sys,pathlib;d=pathlib.Path(sys.argv[1]);(d/'video.mp4').write_bytes(b'x')")
    work = tmp_path / "w"
    work.mkdir()
    assert fetch.download("u", "X", work, max_seconds=60).name == "video.mp4"


def test_our_secrets_stay_out_of_the_tool(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-do-not-leak")
    fake_tool(monkeypatch, tmp_path, "import os,sys,pathlib;d=pathlib.Path(sys.argv[1]);"
                                     "(d/'video.mp4').write_text(repr(dict(os.environ)))")
    work = tmp_path / "w"
    work.mkdir()
    assert "sk-do-not-leak" not in fetch.download("u", "X", work, max_seconds=60).read_text()


@pytest.mark.parametrize("body,kw,said", [
    ("import sys,pathlib,time\nf=pathlib.Path(sys.argv[1])/'video.mp4.part'\nf.write_bytes(b'x'*5000)\ntime.sleep(30)",
     {"max_bytes": 1000}, "too big"),
    ("import time\ntime.sleep(30)", {"time_limit": 0.2}, "too long"),
])
def test_runaway_downloads_are_stopped(monkeypatch, tmp_path, body, kw, said):
    fake_tool(monkeypatch, tmp_path, body)
    work = tmp_path / "w"
    work.mkdir()
    with pytest.raises(fetch.LinkError, match=said):
        fetch.download("u", "X", work, max_seconds=60, **kw)


def test_cancel_stops_the_download(monkeypatch, tmp_path):
    fake_tool(monkeypatch, tmp_path, "import time\ntime.sleep(30)")
    work = tmp_path / "w"
    work.mkdir()
    with pytest.raises(InterruptedError):
        fetch.download("u", "X", work, max_seconds=60, canceled=lambda: True)


@pytest.mark.parametrize("log,said", [
    ("[download] Foo does not pass filter (duration<=?600), skipping", "longer than 10 minutes"),
    ("ERROR: Sign in to confirm you're not a bot", "blocking downloads"),
    ("WARNING: [TikTok] The extractor is attempting impersonation\nERROR: Unexpected response", "blocking downloads"),
    ("ERROR: This video is private", "wouldn't let me"),
    ("ERROR: This video is unavailable", "couldn't find a video"),
    ("ERROR: something new and strange on this page", "couldn't get that video"),
])
def test_failures_are_explained_without_tool_output(log, said):
    msg = fetch._explain(log, "YouTube", 600)
    assert said in msg and "ERROR" not in msg


def new_project(c, h) -> str:
    return c.post("/api/projects", headers=h, json={"name": "P"}).json()["id"]


def run_queued(job: dict) -> None:
    jobs.run_one(jobs.claim(job["id"]))


def post_link(c, h, pid, url="https://www.instagram.com/reel/abc/", rights=True):
    return c.post(f"/api/projects/{pid}/reference-link", headers=h, json={"url": url, "rights_confirmed": rights})


def test_link_needs_rights_an_allowed_site_and_the_owner(client):  # noqa: F811
    alice, bob = as_user(client, "alice"), as_user(client, "bob")
    pid = new_project(client, alice)
    assert post_link(client, alice, pid, rights=False).status_code == 400
    bad = post_link(client, alice, pid, url="https://example.com/a")
    assert bad.status_code == 400 and "Instagram" in bad.json()["detail"]
    assert post_link(client, bob, pid).status_code == 404


def test_one_study_at_a_time_per_project(client):  # noqa: F811
    h = as_user(client, "alice")
    pid = new_project(client, h)
    assert post_link(client, h, pid).status_code == 200
    assert post_link(client, h, pid).status_code == 409


def test_a_link_is_studied_and_nothing_is_kept(client, monkeypatch, tmp_path):  # noqa: F811
    h = as_user(client, "alice")
    pid = new_project(client, h)
    clip, seen = tiny_video(tmp_path / "c.mp4"), {}

    def download(url, site, folder, **kw):
        seen.update(url=url, folder=folder)
        return shutil.copy(clip, folder / "video.mp4") and folder / "video.mp4"

    monkeypatch.setattr(fetch, "download", download)
    monkeypatch.setattr(services.vision, "style_notes", lambda *a: ({"notes": "Fast and pink.", "elements": [{"label": "Pink badges", "detail": "Pop up on key words"}]}, None))
    job = post_link(client, h, pid).json()["job"]
    assert job["kind"] == "reference" and job["message"] == "Getting the video from Instagram"
    run_queued(job)
    assert seen["url"] == "https://www.instagram.com/reel/abc/" and not seen["folder"].exists()
    assert db().get(PROJECTS, pid)["reference"]["notes"] == "Fast and pink."
    assert db().query(ASSETS, project_id=pid) == []
    said = db().query(MESSAGES, project_id=pid)
    assert len(said) == 1 and said[0]["data"]["kind"] == "reference" and "Fast and pink." in said[0]["text"]


@pytest.mark.parametrize("problem,said", [
    (fetch.LinkError("Instagram wouldn't let me open that video."), "wouldn't let me"),
    (OSError("/tmp/sekt-link-x/secret/path"), "Something went wrong"),
])
def test_a_failed_link_says_so_in_the_chat(client, monkeypatch, problem, said):  # noqa: F811
    h = as_user(client, "alice")
    pid = new_project(client, h)

    def download(*a, **kw):
        raise problem

    monkeypatch.setattr(fetch, "download", download)
    run_queued(post_link(client, h, pid).json()["job"])
    msgs = db().query(MESSAGES, project_id=pid)
    assert len(msgs) == 1 and said in msgs[0]["text"]
    assert "/tmp" not in msgs[0]["text"] and not db().get(PROJECTS, pid).get("reference")


def test_a_photo_post_or_an_overlong_video_is_refused(client, monkeypatch, tmp_path):  # noqa: F811
    h = as_user(client, "alice")
    pid = new_project(client, h)
    clip = tiny_video(tmp_path / "c.mp4")
    monkeypatch.setattr(fetch, "download", lambda u, s, folder, **kw: shutil.copy(clip, folder / "video.mp4") and folder / "video.mp4")
    job = post_link(client, h, pid).json()["job"]
    db().update(jobs.JOBS, job["id"], {"payload": {**job["payload"], "max_seconds": 1}})
    run_queued(job)
    assert "longer than" in db().query(MESSAGES, project_id=pid)[0]["text"]


# ---- choosing what to copy

STYLE = {"cuts_per_min": 38, "cuts": 30, "zoom_moves": 12, "caption_y": .5, "text_cover": .5, "caption_changes_per_s": 1.5,
         "caption_accent": "#D8197E", "saturation": .5, "flashes": 2, "notes": "Fast and pink.",
         "elements": [{"label": "Pink badges", "detail": "Pop up on key words"}, {"label": "Title bars", "detail": "Dark pills"}]}


def talking():
    words = [Word(w="w", s=i, e=i + .5) for i in range(20)]
    return FootageIndex(assets={"t": AssetIndex(asset_id="t", name="t.mp4", duration=30, speech_ratio=.8, words=words)})


def test_the_popup_offers_what_the_edit_can_do():
    view = style_view(STYLE)
    ids = [f["id"] for f in view["features"]]
    assert ids == ["captions", "caption_color", "pace", "motion", "color", "flash", "g0", "g1"]
    assert view["summary"] == "Fast and pink." and view["picked"] is None
    assert all("ops" not in f for f in view["features"])
    assert next(f for f in view["features"] if f["id"] == "caption_color")["swatch"] == "#D8197E"


def test_the_look_overrules_a_false_caption_reading():
    assert "captions" not in [f["id"] for f in style_view({**STYLE, "seen_captions": False})["features"]]


def test_an_old_study_still_opens():
    assert [f["id"] for f in style_view({"notes": [], "saturation": .3})["features"]] == ["color"]


def test_nothing_picked_yet_means_everything():
    kinds = {o["op"] for o in dna_ops(STYLE, talking())}
    assert {"captions", "punch_in", "auto_motion", "color", "transition"} <= kinds


def test_only_the_picked_parts_reach_the_edit():
    kinds = [o["op"] for o in dna_ops({**STYLE, "picked": ["color", "g0"]}, talking())]
    assert kinds == ["color"]


def test_the_highlight_colour_alone_does_not_switch_captions_on():
    ops = dna_ops({**STYLE, "picked": ["caption_color"]}, talking())
    assert ops == [{"op": "captions", "highlight": "#D8197E"}]


def test_silent_footage_skips_the_parts_that_need_speech():
    silent = FootageIndex(assets={"t": AssetIndex(asset_id="t", name="t.mp4", duration=30)})
    assert {o["op"] for o in dna_ops(STYLE, silent)} == {"auto_motion", "color", "transition"}


def test_the_ai_only_sees_the_graphics_that_were_picked():
    seen = picked_reference({**STYLE, "picked": ["g1", "color"]})
    assert seen["elements"] == [{"label": "Title bars", "detail": "Dark pills"}] and seen["notes"] == ""
    assert picked_reference(STYLE) is STYLE and picked_reference(None) is None


def test_saving_picks(client):  # noqa: F811
    alice, bob = as_user(client, "alice"), as_user(client, "bob")
    pid = new_project(client, alice)
    url = f"/api/projects/{pid}/reference/picks"
    assert client.post(url, json={"picked": ["color"]}, headers=alice).status_code == 409
    db().update(PROJECTS, pid, {"reference": STYLE})
    assert client.get(f"/api/projects/{pid}", headers=alice).json()["reference_style"]["picked"] is None
    assert client.post(url, json={"picked": []}, headers=alice).status_code == 422
    assert client.post(url, json={"picked": ["color", "nonsense"]}, headers=alice).status_code == 400
    assert client.post(url, json={"picked": ["g1", "color"]}, headers=alice).status_code == 200
    assert client.get(f"/api/projects/{pid}", headers=alice).json()["reference_style"]["picked"] == ["color", "g1"]
    assert client.post(url, json={"picked": ["color"]}, headers=bob).status_code == 404


class FakeReply:
    def __init__(self, text):
        self.content = [type("B", (), {"type": "text", "text": text})()]
        self.stop_reason = "end_turn"
        self.usage = type("U", (), {"input_tokens": 10, "output_tokens": 5})()


def fake_look(monkeypatch, text):
    client = type("C", (), {"messages": type("M", (), {"create": staticmethod(lambda **k: FakeReply(text))})()})()
    monkeypatch.setattr(vision.anthropic, "Anthropic", lambda **k: client)
    monkeypatch.setattr(vision, "_frame", lambda src, t, f: f.write_bytes(b"jpg") or True)


def test_the_look_returns_a_summary_and_at_most_five_graphics(monkeypatch, tmp_path):
    many = [{"label": f"Thing {i}", "detail": "Pops up"} for i in range(8)] + [{"label": "", "detail": "x"}]
    fake_look(monkeypatch, json.dumps({"summary": "Fast and pink.", "elements": many}))
    seen, usage = vision.style_notes(tmp_path / "v.mp4", 10, tmp_path, api_key="k")
    assert seen["notes"] == "Fast and pink." and len(seen["elements"]) == 5 and usage["input_tokens"] == 10


def test_an_unreadable_look_leaves_the_measurements_standing(monkeypatch, tmp_path):
    fake_look(monkeypatch, "not json")
    seen, _ = vision.style_notes(tmp_path / "v.mp4", 10, tmp_path, api_key="k")
    assert seen == {"notes": "", "elements": []}  # no opinion on captions, so the measurement stands
