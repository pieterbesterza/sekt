"""Prompt 03: export options and plan gating (exports.py, api/editor.py), chunked exports (render/chunks.py,
services.export_chunked), the priority lane and requeue (jobs.py)."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import exports, jobs, services
from app.api.common import active_jobs
from app.config import settings
from app.main import create_app
from app.plan.footage import AssetIndex, Shot
from app.plan.schema import EditPlan
from app.plans import PLANS, public_plans
from app.render import chunks
from app.security import limiter
from app.store import ASSETS, EXPORTS, JOBS, PROJECTS, USERS, VERSIONS, SqliteStore, db, now_iso
from app.storage import storage

from tests.test_access import as_user

FREE, CREATOR, PRO = (PLANS[p].limits for p in ("free", "creator", "pro"))


# ------------------------------------------------------------------ the rules (pure)

def test_plan_limits_match_the_prompt():
    assert (FREE.max_export_seconds, CREATOR.max_export_seconds, PRO.max_export_seconds) == (900, 1800, 3600)
    assert (FREE.export_fps_max, CREATOR.export_fps_max, PRO.export_fps_max) == (30, 60, 60)
    assert not (FREE.export_hq or FREE.export_hevc or FREE.export_4k or FREE.speaker_framing or FREE.handoff
                or FREE.originals_4k or FREE.priority)
    assert CREATOR.export_hq and CREATOR.export_hevc and CREATOR.speaker_framing and CREATOR.priority
    assert not (CREATOR.export_4k or CREATOR.handoff or CREATOR.originals_4k)
    assert PRO.export_4k and PRO.handoff and PRO.originals_4k and PRO.export_hevc and PRO.priority
    lim = {p["id"]: p["limits"] for p in public_plans()}
    assert lim["free"]["max_export_minutes"] == 15 and lim["pro"]["export_4k"] and not lim["creator"]["handoff"]


@pytest.mark.parametrize("opts,free,creator,pro", [
    ({}, None, None, None),
    ({"fps": 60}, "60 fps", None, None),
    ({"fps": 30}, None, None, None),
    ({"hq": True}, "High quality", None, None),
    ({"codec": "hevc"}, "HEVC", None, None),
    ({"resolution": "4k"}, "4K", "4K", None),
])
def test_option_gating(opts, free, creator, pro):
    for lim, want in ((FREE, free), (CREATOR, creator), (PRO, pro)):
        got = exports.option_error(opts, lim, 60)
        assert (got is None) if want is None else (want in got), (opts, lim, got)


def test_length_caps_per_plan():
    assert exports.option_error({}, FREE, 15 * 60) is None
    assert "15 minutes" in exports.option_error({}, FREE, 16 * 60)
    assert exports.option_error({}, CREATOR, 29 * 60) is None
    assert "30 minutes" in exports.option_error({}, CREATOR, 31 * 60)
    assert exports.option_error({}, PRO, 59 * 60) is None
    assert "60 minutes" in exports.option_error({}, PRO, 61 * 60)


@pytest.mark.parametrize("src,cap,want", [(29.97, 30, 30), (59.94, 30, 30), (59.94, 60, 60), (50, 30, 25),
                                          (25, 30, 25), (24, 60, 24), (120, 60, 60), (100, 60, 50), (0, 30, 30),
                                          (None, 60, 30), (48, 30, 24), (90, 30, 30)])
def test_snap_fps(src, cap, want):
    assert exports.snap_fps(src, cap) == want


def test_resolve_keeps_source_rate_and_never_upscales_4k():
    preset = services.EXPORT_PRESETS["youtube"]
    st = exports.resolve(preset, {}, CREATOR, 59.94, 1080)
    assert st["fps"] == 60 and st["short"] == 1080 and st["codec"] == "h264" and not st["hq"]
    assert exports.resolve(preset, {}, FREE, 59.94, 1080)["fps"] == 30
    assert exports.resolve(preset, {"fps": 30}, PRO, 60, 1080)["fps"] == 30
    assert exports.resolve(preset, {"resolution": "4k"}, PRO, 30, 2160)["short"] == 2160
    assert exports.resolve(preset, {"resolution": "4k"}, PRO, 30, 1440)["short"] == 1440  # never above the footage
    assert exports.resolve(preset, {"resolution": "4k"}, PRO, 30, 720)["short"] == 1080
    # a plan that lapsed between queueing and rendering: the free plan's settings, not a failure
    lapsed = exports.resolve(preset, {"resolution": "4k", "hq": True, "codec": "hevc", "fps": 60}, FREE, 60, 2160)
    assert (lapsed["short"], lapsed["fps"], lapsed["hq"], lapsed["codec"]) == (1080, 30, False, "h264")


# ------------------------------------------------------------------ chunk planning (pure)

def _plan(n: int, dur: float = 2.0, **kw) -> EditPlan:
    segs = [{"id": f"s{i}", "asset_id": "a" if i % 2 == 0 else "b", "start": 0.0, "end": dur} for i in range(n)]
    return EditPlan.model_validate({"segments": segs, **kw})


def test_chunks_split_only_at_hard_cuts_and_cover_every_frame():
    plan = _plan(20)  # 40 s of hard cuts
    parts = chunks.plan_chunks(plan, 30, 8.0)
    assert len(parts) >= 4
    assert parts[0].lo == 0 and parts[-1].hi == 20 and parts[0].frame0 == 0
    for a, b in zip(parts, parts[1:]):
        assert a.hi == b.lo and a.frame0 + a.frames == b.frame0
    assert sum(p.frames for p in parts) == round(plan.total_duration() * 30)
    # crossfades everywhere: nowhere to split without changing the picture
    faded = _plan(20, transition={"type": "crossfade", "duration": 0.5})
    assert len(chunks.plan_chunks(faded, 30, 8.0)) == 1
    # no tiny tail chunk
    assert all(p.end - p.start >= 8.0 * 0.3 for p in parts)


def test_chunk_hash_changes_only_where_the_edit_changed():
    plan = _plan(20)
    parts = chunks.plan_chunks(plan, 30, 8.0)
    kw = {"settings": {"W": 1920}, "ass_text": "", "asset_marks": {"a": "x", "b": "y"}, "tracks": {}, "punch": {}}
    before = [chunks.chunk_hash(plan, c, **kw) for c in parts]
    assert before == [chunks.chunk_hash(plan, c, **kw) for c in parts]  # stable
    changed = plan.model_copy(deep=True)
    changed.segments[-1].volume = 0.5  # the last chunk's sound/picture input
    after = [chunks.chunk_hash(changed, c, **kw) for c in parts]
    assert after[:-1] == before[:-1] and after[-1] != before[-1]
    other = [chunks.chunk_hash(plan, c, **{**kw, "settings": {"W": 3840}}) for c in parts]
    assert not set(other) & set(before)  # new output settings: nothing reused


def test_slow_settings_are_refused_up_front():
    assert chunks.cost_factor(3840, 2160, 60, "hevc", True) > 10 * chunks.cost_factor(1920, 1080, 30, "h264", False)
    one_clip = _plan(1, dur=20 * 60)  # a 20-minute single clip can't be split
    st = {"fps": 60, "codec": "hevc", "hq": True}
    parts, factor = services._export_chunks(one_clip, 3840, 2160, st)
    assert chunks.worst_chunk_seconds(parts, factor) > chunks.TASK_BUDGET
    plain = {"fps": 30, "codec": "h264", "hq": False}
    parts, factor = services._export_chunks(_plan(1, dur=15 * 60), 1920, 1080, plain)
    assert chunks.worst_chunk_seconds(parts, factor) <= chunks.TASK_BUDGET  # an unbroken 15 min clip still fits
    parts, factor = services._export_chunks(one_clip, 1920, 1080, plain)
    assert chunks.worst_chunk_seconds(parts, factor) > chunks.TASK_BUDGET  # ~24 min of work: refused, cut it


def test_hevc_uses_a_preset_that_fits_the_budget():
    from app.render.builder import RenderSpec, video_encoder
    args = video_encoder(RenderSpec(quality="export", fps=60, codec="hevc", hq=True), 1080, 1920)
    assert args[args.index("-preset") + 1] == "medium"  # x265 "slow" doubled staging's render time
    args = video_encoder(RenderSpec(quality="export", fps=30, codec="hevc"), 1080, 1920)
    assert args[args.index("-preset") + 1] == "fast"


# ------------------------------------------------------------------ API gating (server side)

@pytest.fixture
def client(tmp_path):
    app = create_app(workers=False, store=SqliteStore(tmp_path / "t.db"))
    with TestClient(app) as c:
        yield c
    limiter.reset()


def _paid(uid: str, plan: str) -> None:
    until = (datetime.now(timezone.utc) + timedelta(days=20)).isoformat()
    db().update(USERS, uid, {"plan": plan, "plan_until": until})


def _project_with_plan(c, h, uid: str, seconds: float) -> str:
    pid = c.post("/api/projects", headers=h, json={"name": "p"}).json()["id"]
    n = max(1, int(seconds // 60))
    segs = [{"id": f"s{i}", "asset_id": "a1", "start": 0.0, "end": seconds / n} for i in range(n)]
    db().put(VERSIONS, services.version_id(pid, 1), {"uid": uid, "project_id": pid, "number": 1,
                                                    "plan": {"segments": segs}, "prompt": "", "created_at": now_iso()})
    db().update(PROJECTS, pid, {"current_version": 1})
    return pid


def test_export_options_are_enforced_by_the_server(client):
    h = as_user(client, "fran")
    pid = _project_with_plan(client, h, "fran", 60)
    url = f"/api/projects/{pid}/export"
    for body in ({"fps": 60}, {"hq": True}, {"codec": "hevc"}, {"resolution": "4k"}):
        r = client.post(url, headers=h, json={"preset": "youtube", **body})
        assert r.status_code == 403, (body, r.text)
    r = client.post(url, headers=h, json={"preset": "youtube"})
    assert r.status_code == 200, r.text
    job = db().get(JOBS, r.json()["job_id"])
    assert job["priority"] is False  # free exports: the free lane
    assert db().get(EXPORTS, r.json()["id"])["options"] == exports.DEFAULT_OPTIONS

    h2 = as_user(client, "cleo")
    _paid("cleo", "creator")
    pid2 = _project_with_plan(client, h2, "cleo", 60)
    r = client.post(f"/api/projects/{pid2}/export", headers=h2,
                    json={"preset": "youtube", "fps": 60, "hq": True, "codec": "hevc"})
    assert r.status_code == 200, r.text
    assert db().get(JOBS, r.json()["job_id"])["priority"] is True
    assert r.json()["options"] == {"fps": 60, "hq": True, "codec": "hevc", "resolution": "hd"}
    r = client.post(f"/api/projects/{pid2}/export", headers=h2, json={"preset": "youtube", "resolution": "4k"})
    assert r.status_code == 403 and "Pro" in r.json()["detail"]

    h3 = as_user(client, "pia")
    _paid("pia", "pro")
    pid3 = _project_with_plan(client, h3, "pia", 60)
    r = client.post(f"/api/projects/{pid3}/export", headers=h3, json={"preset": "youtube", "resolution": "4k"})
    assert r.status_code == 200, r.text


def test_export_length_cap_follows_the_plan(client):
    h = as_user(client, "len1")
    pid = _project_with_plan(client, h, "len1", 20 * 60)
    r = client.post(f"/api/projects/{pid}/export", headers=h, json={"preset": "youtube"})
    assert r.status_code == 403 and "15 minutes" in r.json()["detail"]
    _paid("len1", "creator")
    assert client.post(f"/api/projects/{pid}/export", headers=h, json={"preset": "youtube"}).status_code == 200
    pid = _project_with_plan(client, h, "len1", 45 * 60)
    r = client.post(f"/api/projects/{pid}/export", headers=h, json={"preset": "youtube"})
    assert r.status_code == 403 and "30 minutes" in r.json()["detail"]
    _paid("len1", "pro")
    assert client.post(f"/api/projects/{pid}/export", headers=h, json={"preset": "youtube"}).status_code == 200


def test_a_lapsed_plan_loses_the_paid_options(client):
    h = as_user(client, "lapse")
    db().update(USERS, "lapse", {"plan": "pro", "plan_until": "2020-01-01T00:00:00+00:00"})
    pid = _project_with_plan(client, h, "lapse", 60)
    r = client.post(f"/api/projects/{pid}/export", headers=h, json={"preset": "youtube", "codec": "hevc"})
    assert r.status_code == 403


# ------------------------------------------------------------------ job lanes, helpers and requeue

def test_requeue_and_helpers(client, monkeypatch):
    monkeypatch.setattr(settings, "backend", "local")
    job = jobs.enqueue(uid="u", project_id="p", kind="export", payload={}, priority=False)
    helper = jobs.enqueue(uid="u", project_id="p", kind="export_part", payload={})
    ids = {j["id"] for j in active_jobs(project_id="p")}
    assert job["id"] in ids and helper["id"] not in ids  # helpers never show in the app
    assert not jobs.priority_waiting()  # only a free export is waiting
    paid = jobs.enqueue(uid="v", project_id="q", kind="export", payload={})
    assert jobs.priority_waiting()

    @jobs.handler("export_part")
    def _again(ctx):
        raise jobs.JobRequeued("Still going")

    try:
        running = jobs.claim(helper["id"])
        jobs.run_one(running)
        after = db().get(JOBS, helper["id"])
        assert after["status"] == "queued" and after["requeues"] == 1 and after["message"] == "Still going"
        assert jobs.claim(helper["id"])["status"] == "running"  # a fresh task picks it up again
    finally:
        jobs.HANDLERS["export_part"] = services.handle_export_part
    assert paid["priority"] is True


def test_queue_for_lanes(monkeypatch):
    monkeypatch.setattr(settings, "tasks_queue_free", "sekt-jobs-free")
    assert jobs.queue_for(True) == settings.tasks_queue
    assert jobs.queue_for(False) == "sekt-jobs-free"
    monkeypatch.setattr(settings, "tasks_queue_free", "")
    assert jobs.queue_for(False) == settings.tasks_queue


def test_chunk_claims_are_exclusive_and_abandoned_ones_return(client):
    items = [{"h": f"h{i}", "lo": i, "hi": i + 1, "start": i * 10.0, "end": i * 10.0 + 10, "frame0": i * 300,
              "frames": 300} for i in range(3)]
    db().put(EXPORTS, "ex", {"status": "rendering", "chunks": items, "chunk_factor": 1.0,
                             "chunk_state": {it["h"]: "todo" for it in items}})
    got = [services.claim_chunk("ex", 1000)["h"] for _ in range(3)]
    assert sorted(got) == ["h0", "h1", "h2"]
    assert services.claim_chunk("ex", 1000) is None  # all taken
    # a worker died 10 minutes into a 10-second chunk: it's handed out again
    st = db().get(EXPORTS, "ex")["chunk_state"]
    import time as _t
    st["h1"] = f"run:{_t.time() - 600:.0f}:10"
    db().update(EXPORTS, "ex", {"chunk_state": st})
    assert services.claim_chunk("ex", 1000)["h"] == "h1"
    # work that doesn't fit in what's left of this task isn't taken
    db().update(EXPORTS, "ex", {"chunk_state": {"h0": "todo", "h1": "done", "h2": "done"}})
    assert services.claim_chunk("ex", 5) is None
    db().update(EXPORTS, "ex", {"status": "canceled"})
    db().update(EXPORTS, "ex", {"chunk_state": {"h0": "todo"}})
    assert services.claim_chunk("ex", 1000) is None  # canceled exports hand out nothing


# ------------------------------------------------------------------ a real chunked export, end to end

def _clip(path, freq: int, color: str) -> None:
    subprocess.run([settings.ffmpeg, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:size=320x180:rate=30",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000", "-t", "6", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)], check=True)


def _probe(path) -> dict:
    r = subprocess.run([settings.ffprobe, "-v", "error", "-count_frames", "-show_entries",
                        "stream=codec_type,nb_read_frames,duration", "-of", "json", str(path)],
                       capture_output=True, check=True)
    return {s["codec_type"]: s for s in json.loads(r.stdout)["streams"]}


def test_chunked_export_renders_joins_and_reuses_chunks(client, monkeypatch):
    uid = "chunky"
    as_user(client, uid)
    pid = client.post("/api/projects", headers={"Authorization": f"Bearer test:{uid}:{uid}@example.com"},
                      json={"name": "long"}).json()["id"]
    for aid, freq, color in (("ca", 440, "red"), ("cb", 660, "blue")):
        key = f"originals/{uid}/{aid}.mp4"
        _clip(storage.local_path(key), freq, color)
        a = db().put(ASSETS, aid, {"uid": uid, "project_id": pid, "filename": f"{aid}.mp4", "status": "ready",
                                   "kind": "video", "width": 320, "height": 180, "fps": 30, "has_audio": True,
                                   "original_key": key, "created_at": now_iso(), "position": 0})
        idx = AssetIndex(asset_id=aid, name=f"{aid}.mp4", duration=6.0, width=320, height=180, fps=30,
                         has_audio=True, shots=[Shot(start=0, end=6.0, score=0.6)])
        storage.local_path(services.index_key(a)).write_text(idx.model_dump_json())
    segs = [{"id": f"s{i}", "asset_id": "ca" if i % 2 == 0 else "cb", "start": 0.5, "end": 2.5} for i in range(6)]
    db().put(VERSIONS, services.version_id(pid, 1), {"uid": uid, "project_id": pid, "number": 1,
                                                    "plan": {"segments": segs}, "prompt": "", "created_at": now_iso()})
    monkeypatch.setitem(services.EXPORT_PRESETS, "tiny", {"label": "Tiny", "aspect": "16:9", "short": 180,
                                                          "fps": 30, "lufs": -14})
    monkeypatch.setattr(chunks, "MIN_CHUNKED_SECONDS", 5.0)
    monkeypatch.setattr(chunks, "target_seconds", lambda *a, **k: 4.0)

    def run_export() -> dict:
        e = db().put(EXPORTS, f"x{now_iso()}", {"uid": uid, "project_id": pid, "version": 1, "preset": "tiny",
                                                "options": {}, "status": "queued", "created_at": now_iso()})
        job = jobs.enqueue(uid=uid, project_id=pid, kind="export", payload={"export_id": e["id"]},
                             priority=False)
        jobs.run_one(jobs.claim(job["id"]))
        return db().get(EXPORTS, e["id"]) | {"_job": db().get(JOBS, job["id"])}

    # a task that runs out of time hands over to a fresh one and carries on
    monkeypatch.setattr(services, "TASK_LIMIT", -1)
    first = run_export()
    assert first["_job"]["status"] == "queued" and first["_job"]["requeues"] == 1, first["_job"]
    assert len(first["chunks"]) == 3 and set(first["chunk_state"].values()) == {"todo"}
    helpers = [j for j in db().query(JOBS, project_id=pid) if j["kind"] == "export_part"]
    assert len(helpers) == 1 and helpers[0]["payload"]["free"] is True
    monkeypatch.setattr(services, "TASK_LIMIT", 27 * 60)
    jobs.run_one(jobs.claim(first["_job"]["id"]))
    done = db().get(EXPORTS, first["id"])
    assert done["status"] == "done", db().get(JOBS, first["_job"]["id"])
    assert set(done["chunk_state"].values()) == {"done"} and done["chunks_cached"] == 0
    info = _probe(storage.local_path(done["key"]))
    assert int(info["video"]["nb_read_frames"]) == 360  # 12 s at 30 fps, no frame lost or doubled at the joins
    assert abs(float(info["audio"]["duration"]) - 12.0) < 0.1
    # the helper finds nothing left to do
    jobs.run_one(jobs.claim(helpers[0]["id"]))
    assert db().get(JOBS, helpers[0]["id"])["status"] == "done"

    # exporting again after changing the last clip only renders that chunk
    segs[-1]["volume"] = 0.5
    db().update(VERSIONS, services.version_id(pid, 1), {"plan": {"segments": segs}})
    again = run_export()
    assert again["status"] == "done", again["_job"]
    assert again["chunks_cached"] == 2
    assert int(_probe(storage.local_path(again["key"]))["video"]["nb_read_frames"]) == 360
    # only this export's chunks stay cached
    left = {k.rsplit("/", 1)[1].split(".")[0] for k, _ in storage.list_sizes(f"render-cache/{uid}/{pid}/chunks")}
    assert {it["h"] for it in again["chunks"]} <= left
    assert not ({it["h"] for it in done["chunks"]} - {it["h"] for it in again["chunks"]}) & left


def test_evict_skips_folder_placeholder(monkeypatch, client):
    """gcsfuse leaves a `chunks/` placeholder object; treating it as a prefix used to delete every chunk (staging bug)."""
    from app import services as svc

    base = "render-cache/u1/p1/chunks"
    keys = [f"{base}/", f"{base}/keep1.mp4", f"{base}/keep1-tracks.json", f"{base}/old9.mp4"]
    deleted: list[str] = []
    monkeypatch.setattr(svc.storage, "list_sizes", lambda prefix: [(k, 1) for k in keys])
    monkeypatch.setattr(svc.storage, "delete_prefix", lambda k: deleted.append(k))
    svc._evict_chunks("u1", "p1", {"keep1"})
    assert deleted == [f"{base}/old9.mp4"]

    def boom(k):
        raise RuntimeError("404")
    monkeypatch.setattr(svc.storage, "delete_prefix", boom)
    svc._evict_chunks("u1", "p1", {"keep1"})  # cleanup errors never fail the export
