"""Job queue. Locally: rows in the DB claimed by worker threads (one lane for analysis, one for rendering, so a
long analysis never blocks a preview). On GCP the same handlers run behind Cloud Tasks / Cloud Run Jobs."""
from __future__ import annotations

import logging
import threading
import time
import traceback
from datetime import timedelta
from typing import Callable

from sqlalchemy import select, update

from .db import Job, now, session_scope

log = logging.getLogger(__name__)

LANES = {"analyze": "analyze", "preview": "render", "export": "render"}
Handler = Callable[["JobContext"], dict]
HANDLERS: dict[str, Handler] = {}


class JobCanceled(Exception):
    pass


def handler(kind: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn
    return deco


class JobContext:
    def __init__(self, job: Job) -> None:
        self.id = job.id
        self.kind = job.kind
        self.user_id = job.user_id
        self.project_id = job.project_id
        self.payload = dict(job.payload or {})
        self._last_write = 0.0
        self._cancel_cache = (0.0, False)

    def progress(self, fraction: float, message: str | None = None, force: bool = False) -> None:
        t = time.monotonic()
        if not force and t - self._last_write < 0.4:
            return
        self._last_write = t
        values: dict = {"progress": round(max(0.0, min(1.0, fraction)), 3)}
        if message is not None:
            values["message"] = message[:250]
        with session_scope() as s:
            s.execute(update(Job).where(Job.id == self.id).values(**values))

    def canceled(self) -> bool:
        t = time.monotonic()
        if t - self._cancel_cache[0] < 0.5:
            return self._cancel_cache[1]
        with session_scope() as s:
            flag = bool(s.scalar(select(Job.cancel_requested).where(Job.id == self.id)))
        self._cancel_cache = (t, flag)
        return flag


def enqueue(s, *, user_id: str, project_id: str, kind: str, payload: dict, message: str = "Queued") -> Job:
    job = Job(user_id=user_id, project_id=project_id, kind=kind, lane=LANES[kind], payload=payload, message=message)
    s.add(job)
    s.flush()
    return job


def _claim(lane: str) -> Job | None:
    with session_scope() as s:
        job = s.scalars(select(Job).where(Job.status == "queued", Job.lane == lane)
                        .order_by(Job.created_at).limit(1)).first()
        if not job:
            return None
        res = s.execute(update(Job).where(Job.id == job.id, Job.status == "queued")
                        .values(status="running", started_at=now(), message="Starting"))
        if res.rowcount != 1:  # someone else got it
            return None
        s.refresh(job)
        return job


def run_one(job: Job) -> None:
    ctx = JobContext(job)
    fn = HANDLERS.get(job.kind)
    t0 = time.monotonic()
    try:
        if fn is None:
            raise RuntimeError(f"no handler for {job.kind}")
        if ctx.canceled():
            raise JobCanceled()
        result = fn(ctx) or {}
        result.setdefault("seconds", round(time.monotonic() - t0, 2))
        with session_scope() as s:
            s.execute(update(Job).where(Job.id == job.id).values(
                status="done", progress=1.0, message="Done", result=result, finished_at=now()))
    except JobCanceled:
        with session_scope() as s:
            s.execute(update(Job).where(Job.id == job.id).values(status="canceled", message="Canceled",
                                                                  finished_at=now()))
        _on_fail(job, "canceled")
    except Exception as e:  # noqa: BLE001 - a failed job must never kill the worker
        log.error("job %s (%s) failed: %s\n%s", job.id, job.kind, e, traceback.format_exc())
        with session_scope() as s:
            s.execute(update(Job).where(Job.id == job.id).values(
                status="failed", message="Failed", error=str(e)[:2000], finished_at=now()))
        _on_fail(job, str(e))


FAIL_HOOKS: dict[str, Callable[[Job, str], None]] = {}


def _on_fail(job: Job, err: str) -> None:
    hook = FAIL_HOOKS.get(job.kind)
    if hook:
        try:
            hook(job, err)
        except Exception:  # noqa: BLE001
            log.exception("fail hook for %s", job.kind)


class Worker(threading.Thread):
    def __init__(self, lane: str) -> None:
        super().__init__(name=f"worker-{lane}", daemon=True)
        self.lane = lane
        self.stop_event = threading.Event()

    def run(self) -> None:
        log.info("worker %s started", self.lane)
        while not self.stop_event.is_set():
            try:
                job = _claim(self.lane)
            except Exception:  # noqa: BLE001
                log.exception("claim failed")
                job = None
            if job is None:
                self.stop_event.wait(0.5)
                continue
            run_one(job)


_workers: list[Worker] = []


def start_workers() -> None:
    # jobs left 'running' by a previous crash go back to the queue
    with session_scope() as s:
        s.execute(update(Job).where(Job.status == "running").values(status="queued", message="Requeued"))
        cutoff = now() - timedelta(days=7)
        s.execute(update(Job).where(Job.status == "queued", Job.created_at < cutoff).values(status="failed",
                                                                                           error="expired"))
    for lane in ("analyze", "render"):
        w = Worker(lane)
        w.start()
        _workers.append(w)


def stop_workers() -> None:
    for w in _workers:
        w.stop_event.set()
