"""Exercise the production pipeline behind sign-in: Firestore -> Cloud Storage -> Cloud Tasks -> worker
(analysis, preview, export). Uses a synthetic test project (no sign-in account is created) and cleans up after itself.

Usage: .venv/bin/python scripts/cloud_selftest.py [path/to/clip]   (needs gcloud application-default credentials)
"""
from __future__ import annotations

import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from google.cloud import firestore, storage, tasks_v2  # noqa: E402

from app.plan.footage import AssetIndex, FootageIndex  # noqa: E402
from app.plan.ops import Context, apply_ops, parse_ops  # noqa: E402

PROJECT, REGION, BUCKET = "sekt-ai", "us-central1", "sekt-ai.firebasestorage.app"
SA = f"sekt-run@{PROJECT}.iam.gserviceaccount.com"
WORKER = "https://sekt-worker-210932987987.us-central1.run.app"


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def main() -> None:
    clip = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / "samples/raw/Sunset_on_Eiffel_Tower_in_Paris_Vimeo.webm")
    fs, gcs, tasks = firestore.Client(project=PROJECT), storage.Client(project=PROJECT), tasks_v2.CloudTasksClient()
    bucket = gcs.bucket(BUCKET)
    uid, pid, aid = f"selftest-{uuid.uuid4().hex[:8]}", uuid.uuid4().hex, uuid.uuid4().hex
    created: list[tuple[str, str]] = []
    blobs_prefixes = [f"users/{uid}/", f"originals/{uid}/"]

    def put(coll: str, doc_id: str, data: dict) -> None:
        fs.collection(coll).document(doc_id).set(data)
        created.append((coll, doc_id))

    def run_job(kind: str, payload: dict) -> dict:
        jid = uuid.uuid4().hex
        put("jobs", jid, {"uid": uid, "project_id": pid, "kind": kind, "lane": "x", "status": "queued", "active": True,
                          "progress": 0.0, "message": "Queued", "payload": payload, "result": {}, "error": "",
                          "cancel_requested": False, "created_at": now(), "started_at": None, "finished_at": None})
        t0 = time.time()
        tasks.create_task(parent=tasks.queue_path(PROJECT, REGION, "sekt-jobs"), task=tasks_v2.Task(
            http_request=tasks_v2.HttpRequest(http_method=tasks_v2.HttpMethod.POST, url=f"{WORKER}/internal/run/{jid}",
                                              headers={"Content-Type": "application/json"}, body=b"{}",
                                              oidc_token=tasks_v2.OidcToken(service_account_email=SA,
                                                                            audience=WORKER))))
        last = ""
        while True:
            j = fs.collection("jobs").document(jid).get().to_dict()
            msg = f"{j['status']} {j['progress']:.0%} {j['message']}"
            if msg != last:
                print(f"  [{time.time() - t0:5.1f}s] {kind}: {msg}")
                last = msg
            if j["status"] in ("done", "failed", "canceled"):
                j["wall_seconds"] = round(time.time() - t0, 1)
                return j
            time.sleep(2)

    try:
        put("users", uid, {"email": f"{uid}@selftest.invalid", "created_at": now(), "consent": None, "selftest": True})
        put("projects", pid, {"uid": uid, "name": "cloud self-test", "created_at": now(), "updated_at": now(),
                              "current_version": 0})
        key = f"originals/{uid}/{aid}{clip.suffix}"
        t0 = time.time()
        bucket.blob(key, chunk_size=16 * 1024 * 1024).upload_from_filename(str(clip), timeout=1800)
        print(f"uploaded {clip.name} ({clip.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.1f}s")
        put("assets", aid, {"uid": uid, "project_id": pid, "position": 0, "filename": clip.name, "kind": "video",
                            "status": "uploaded", "original_key": key, "created_at": now(), "width": 0, "height": 0,
                            "has_audio": True, "duration": 0})

        j = run_job("analyze", {"asset_id": aid})
        assert j["status"] == "done", j.get("error")
        print("  analysis result:", json.dumps(j["result"]))
        a = fs.collection("assets").document(aid).get().to_dict()
        idx = AssetIndex.model_validate_json(bucket.blob(f"users/{uid}/assets/{aid}/index.json").download_as_text())
        fi = FootageIndex(assets={aid: idx})
        plan = apply_ops(__import__("app.plan.schema", fromlist=["EditPlan"]).EditPlan(), parse_ops([
            {"op": "assemble", "target_seconds": 8}, {"op": "reframe", "aspect": "9:16"},
            {"op": "add_text", "text": "SEKT cloud test"}, {"op": "color", "preset": "golden"}]),
            Context(fi, beats_for=lambda t: [], pick_track=lambda m: None))
        put("versions", f"{pid}_1", {"uid": uid, "project_id": pid, "number": 1, "parent": 0, "plan": plan.model_dump(),
                                     "prompt": "self-test", "summary": [], "preview_key": "", "preview_hash": "",
                                     "created_at": now()})
        print(f"  asset: {a['width']}x{a['height']} {a['duration']:.1f}s flags={a.get('flags')}; plan "
              f"{plan.total_duration():.1f}s, {len(plan.segments)} segments")

        j = run_job("preview", {"version": 1})
        assert j["status"] == "done", j.get("error")
        print("  preview result:", json.dumps(j["result"]))

        eid = uuid.uuid4().hex
        put("exports", eid, {"uid": uid, "project_id": pid, "version": 1, "preset": "shorts", "status": "queued",
                             "created_at": now(), "job_id": ""})
        j = run_job("export", {"export_id": eid})
        assert j["status"] == "done", j.get("error")
        e = fs.collection("exports").document(eid).get().to_dict()
        out = ROOT / "samples/runs/cloud_selftest.mp4"
        out.parent.mkdir(parents=True, exist_ok=True)
        bucket.blob(e["key"]).download_to_filename(str(out))
        print(f"  export: {e['width']}x{e['height']} {e['duration']:.1f}s {e['size_bytes'] / 1e6:.1f} MB "
              f"render {e['render_seconds']}s -> {out.relative_to(ROOT)}")
        print("SELF-TEST PASSED")
    finally:
        for coll, doc_id in reversed(created):
            fs.collection(coll).document(doc_id).delete()
        for prefix in blobs_prefixes:
            for b in gcs.list_blobs(bucket, prefix=prefix):
                b.delete()
        print("cleaned up test documents and files")


if __name__ == "__main__":
    main()
