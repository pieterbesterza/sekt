"""Growth work that runs on the worker: measuring a shared video's style so visitors can remix it (prompt 05, 5.2).

The free tools (tools.py) and publishing (publishing.py) have their own modules.
"""
from __future__ import annotations

import logging

from . import jobs
from .store import EXPORTS, SHARES, db, now_iso
from .storage import storage

log = logging.getLogger(__name__)


@jobs.handler("share_style")
def handle_share_style(ctx: jobs.JobContext) -> dict:
    """Measure how a shared export is edited (pace, captions, moves, colour) with the same ruler as reference videos.
    Only these numbers travel to a remix: never the footage, never a frame. No vision call, so no AI cost."""
    from .media.reference import analyze_style

    e = db().get(EXPORTS, ctx.payload["export_id"])
    if not e or e.get("uid") != ctx.uid or e.get("status") != "done" or not e.get("key"):
        return {"skipped": True}
    if e.get("style"):
        return {"cached": True}
    path = storage.local_path(e["key"])
    if not path.exists():
        return {"skipped": True}
    dna = analyze_style(path).public()
    dna.update(notes="", elements=[], studied_at=now_iso(), from_share=True)
    db().update(EXPORTS, e["id"], {"style": dna})
    if ctx.payload.get("token"):
        db().update(SHARES, ctx.payload["token"], {"style_ready": True})
    return {"cuts_per_min": dna.get("cuts_per_min")}
