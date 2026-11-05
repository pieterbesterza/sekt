"""Jobs: analyse / preview / export.

State lives in the document store (so the UI can poll progress). Dispatch differs by backend:
- local: worker threads in this process claim queued jobs (one lane for analysis, one for rendering)
- gcp:   each job becomes a Cloud Task that POSTs to the private worker service (/internal/run/<job_id>)
Handlers are idempotent: a job that is already running/finished is skipped if delivered twice.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import traceback
from typing import Callable

from . import store
from .config import settings
from .store import JOBS, db, now_iso, oldest

log = logging.getLogger(__name__)

LANES = {"analyze": "analyze", "reference": "analyze", "preview": "render", "export": "render"}
Handler = Callable[["JobContext"], dict]
HANDLERS: dict[str, Handler] = {}
FAIL_HOOKS: dict[str, Callable[[dict, str], None]] = {}
DONE_HOOKS: list[Callable[[dict], None]] = []


class JobCanceled(Exception):
    pass


def handler(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn
    return deco


class JobContext:
    def __init__(self, job: dict) -> None:
        self.id = job["id"]
        self.kind = job["kind"]
        self.uid = job["uid"]
        self.project_id = job["project_id"]
        self.payload = dict(job.get("payload") or {})
        self._last_write = 0.0
        self._cancel_cache = (0.0, False)

    def progress(self, fraction: float, message: str | None = None, force: bool = False) -> None:
        t = time.monotonic()
        # Firestore bills writes: at most one progress write every ~1.5 s per job
        if not force and t - self._last_write < 1.5:
            return
        self._last_write = t
        fields: dict = {"progress": round(max(0.0, min(1.0, fraction)), 3)}
        if message is not None:
            fields["message"] = message[:200]
        db().update(JOBS, self.id, fields)

    def canceled(self) -> bool:
        t = time.monotonic()
        if t - self._cancel_cache[0] < 2.0:
            return self._cancel_cache[1]
        j = db().get(JOBS, self.id) or {}
        flag = bool(j.get("cancel_requested"))
        self._cancel_cache = (t, flag)
        return flag


def enqueue(*, uid: str, project_id: str, kind: str, payload: dict, message: str = "Queued") -> dict:
    job = db().put(JOBS, store.new_id(), {
        "uid": uid, "project_id": project_id, "kind": kind, "lane": LANES[kind], "status": "queued", "active": True,
        "progress": 0.0, "message": message, "payload": payload, "result": {}, "error": "",
        "cancel_requested": False, "created_at": now_iso(), "started_at": None, "finished_at": None,
    })
    if settings.backend == "gcp":
        _dispatch_cloud_task(job["id"])
    return job


def _dispatch_cloud_task(job_id: str) -> None:
    from google.cloud import tasks_v2
    from google.protobuf import duration_pb2

    client = tasks_v2.CloudTasksClient()
    parent = client.queue_path(settings.gcp_project, settings.gcp_region, settings.tasks_queue)
    task = tasks_v2.Task(
        http_request=tasks_v2.HttpRequest(
            http_method=tasks_v2.HttpMethod.POST, url=f"{settings.worker_url}/internal/run/{job_id}",
            headers={"Content-Type": "application/json"}, body=json.dumps({"job_id": job_id}).encode(),
            oidc_token=tasks_v2.OidcToken(service_account_email=settings.service_account,
                                          audience=settings.worker_url)),
        dispatch_deadline=duration_pb2.Duration(seconds=1800),  # Cloud Tasks' maximum for HTTP targets
    )
    client.create_task(parent=parent, task=task)


def claim(job_id: str) -> dict | None:
    """Atomically move a job from queued to running. Returns None if someone else has it or it's finished."""
    def fn(cur: dict | None) -> dict | None:
        if not cur or cur.get("status") != "queued":
            return None
        cur.update(status="running", started_at=now_iso(), message="Starting")
        return cur
    return db().transact_update(JOBS, job_id, fn)


def finish(job: dict, **fields) -> None:
    fields.setdefault("finished_at", now_iso())
    fields["active"] = False
    db().update(JOBS, job["id"], fields)
    try:
        db().update(store.PROJECTS, job["project_id"], {"last_job_at": fields["finished_at"]})
    except KeyError:
        pass


def run_one(job: dict) -> None:
    ctx = JobContext(job)
    fn = HANDLERS.get(job["kind"])
    t0 = time.monotonic()
    try:
        if fn is None:
            raise RuntimeError(f"no handler for {job['kind']}")
        if ctx.canceled():
            raise JobCanceled()
        result = fn(ctx) or {}
        result.setdefault("seconds", round(time.monotonic() - t0, 2))
        finish(job, status="done", progress=1.0, message="Done", result=result)
    except JobCanceled:
        finish(job, status="canceled", message="Canceled")
        _on_fail(job, "canceled")
    except Exception as e:  # noqa: BLE001 - a failed job must never kill the worker
        log.error("job %s (%s) failed: %s\n%s", job["id"], job["kind"], e, traceback.format_exc())
        # Users see our own messages (RuntimeError/ValueError are written for them); ffmpeg output, storage paths
        # and library errors stay in the logs and the job's error_detail.
        from .media.ffmpeg import FFmpegError
        public = (str(e)[:300] if type(e) in (RuntimeError, ValueError) and not isinstance(e, FFmpegError)
                  else "Something went wrong while processing this. Please try again; if it keeps happening, "
                       "contact support.")
        finish(job, status="failed", message="Failed", error=public, error_detail=str(e)[:1500])
        _on_fail(job, str(e))


def _on_fail(job: dict, err: str) -> None:
    hook = FAIL_HOOKS.get(job["kind"])
    if hook:
        try:
            hook(job, err)
        except Exception:  # noqa: BLE001
            log.exception("fail hook for %s", job["kind"])


def request_cancel(job: dict) -> dict:
    if job["status"] == "queued":
        finish(job, status="canceled", message="Canceled")
        _on_fail(job, "canceled")
        job.update(status="canceled", message="Canceled")
    elif job["status"] == "running":
        db().update(JOBS, job["id"], {"cancel_requested": True})
        job["cancel_requested"] = True
    return job


# ------------------------------------------------------------------ local worker threads

class Worker(threading.Thread):
    def __init__(self, lane: str) -> None:
        super().__init__(name=f"worker-{lane}", daemon=True)
        self.lane = lane
        self.stop_event = threading.Event()

    def run(self) -> None:
        log.info("worker %s started", self.lane)
        while not self.stop_event.is_set():
            job = None
            try:
                for cand in oldest(db().query(JOBS, status="queued", lane=self.lane)):
                    job = claim(cand["id"])
                    if job:
                        break
            except Exception:  # noqa: BLE001
                log.exception("claim failed")
            if job is None:
                self.stop_event.wait(0.5)
                continue
            run_one(job)


_workers: list[Worker] = []


def start_local_workers() -> None:
    for j in db().query(JOBS, status="running"):  # interrupted by a restart -> try again
        db().update(JOBS, j["id"], {"status": "queued", "message": "Requeued"})
    for lane in ("analyze", "render"):
        w = Worker(lane)
        w.start()
        _workers.append(w)


def stop_workers() -> None:
    for w in _workers:
        w.stop_event.set()
