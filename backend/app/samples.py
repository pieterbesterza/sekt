"""The sample project: "Try with sample footage" (prompt 04.1).

A handful of CC0 / public-domain clips (samples/raw/manifest.json lists their sources) are analysed once per
environment into a template project owned by no one (uid SAMPLE_UID). An admin builds it with
POST /api/admin/samples/build after copying the clips to the bucket under samples/raw/. Starting a sample project
copies the template's analysed clips (index, proxy, thumbnail and the original, server-side in the bucket) into the
user's own storage, so there is no upload and no analysis wait, and deleting the project deletes only their copy.

Sample clips don't count towards the daily raw-footage allowance. The first AI edit on a sample project is free once
per account (editor._turn, the `sample_edit_used` claim), and doesn't touch the sign-up credits. Exports follow the
normal plan rules.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from . import jobs
from .store import ASSETS, PROJECTS, USERS, db, new_id, now_iso
from .storage import asset_prefix, original_key, storage

log = logging.getLogger(__name__)

SAMPLE_UID = "_samples"
SAMPLE_PID = "sample-template-v1"
SAMPLE_NAME = "Sample: golden hour"
RAW_PREFIX = "samples/raw"
# (file under samples/raw/, the name the user sees). All CC0 or public domain, from Wikimedia Commons.
CLIPS = [
    ("Sunset_on_Eiffel_Tower_in_Paris_Vimeo.webm", "Paris sunset.webm"),
    ("Fort_Kochi_Beach.webm", "Beach walk.webm"),
    ("Santa_Rosa_and_San_Jacinto_Mountains_National_Monument_29552.webm", "Desert mountains.webm"),
    ("Timelapse_Joshua_Tree_Clouds_and_Sunset_Near_West_Entrance.webm", "Joshua Tree timelapse.webm"),
    ("Steens_Mountain_East_Side_33900331335.webm", "Mountain ridge.webm"),
    ("Altocumulus_in_sunset_Galley_Common_2_Jan_2022.webm", "Sunset clouds.webm"),
]
LICENSE = "CC0 / public domain sample footage from Wikimedia Commons"


def _key(a: dict, name: str) -> str:
    return f"{asset_prefix(a['uid'], a['id'])}/{name}"


def template_assets() -> list[dict]:
    """The analysed sample clips, in order. Empty until an admin has built the template."""
    return sorted((a for a in db().query(ASSETS, project_id=SAMPLE_PID) if a.get("status") == "ready"),
                  key=lambda a: a.get("position", 0))


def status() -> dict:
    docs = db().query(ASSETS, project_id=SAMPLE_PID)
    return {"clips": len(CLIPS), "ready": sum(1 for a in docs if a.get("status") == "ready"),
            "analyzing": sum(1 for a in docs if a.get("status") in ("uploaded", "analyzing")),
            "failed": sum(1 for a in docs if a.get("status") == "failed"),
            "missing": [f for f, _ in CLIPS if not storage.exists(f"{RAW_PREFIX}/{f}")]}


def build_template() -> dict:
    """(Re)analyse the sample clips from samples/raw/ into the template project. Clips not in storage are skipped."""
    if not db().get(PROJECTS, SAMPLE_PID):
        db().put(PROJECTS, SAMPLE_PID, {"uid": SAMPLE_UID, "name": SAMPLE_NAME, "created_at": now_iso(),
                                        "updated_at": now_iso(), "current_version": 0, "version_count": 0,
                                        "export_count": 0, "template": True})
    queued = 0
    for pos, (file, name) in enumerate(CLIPS):
        src = f"{RAW_PREFIX}/{file}"
        if not storage.exists(src):
            log.warning("sample clip missing from storage: %s", src)
            continue
        aid = f"sample{pos + 1}"
        db().put(ASSETS, aid, {
            "uid": SAMPLE_UID, "project_id": SAMPLE_PID, "position": pos, "filename": name, "kind": "video",
            "size_bytes": storage.size(src), "content_type": "video/webm", "status": "uploaded", "error": "",
            "duration": 0, "width": 0, "height": 0, "fps": 0, "has_audio": False, "flags": [], "created_at": now_iso(),
            "original_key": src, "rights": {"sample": True, "license": LICENSE}, "role": "footage", "sample": True})
        jobs.enqueue(uid=SAMPLE_UID, project_id=SAMPLE_PID, kind="analyze", payload={"asset_id": aid},
                     message="Analysing sample clip")
        queued += 1
    return {"queued": queued, **status()}


class SampleUnavailable(Exception):
    pass


def clone(u: dict, retention_days: int) -> dict:
    """A new sample project for this user, with ready (pre-analysed) copies of the template clips."""
    tpl = template_assets()
    if not tpl:
        raise SampleUnavailable()
    uid = u["id"]
    p = db().put(PROJECTS, new_id(), {"uid": uid, "name": SAMPLE_NAME, "created_at": now_iso(),
                                      "updated_at": now_iso(), "current_version": 0, "version_count": 0,
                                      "export_count": 0, "style": None, "sample": True})
    for t in tpl:
        aid = new_id()
        a = {k: v for k, v in t.items() if k != "id"} | {
            "id": aid, "uid": uid, "project_id": p["id"], "created_at": now_iso(), "sample": True,
            "original_key": original_key(uid, aid, Path(t["original_key"]).suffix, retention_days)}
        raw = storage.local_path(_key(t, "index.json")).read_text() if storage.exists(_key(t, "index.json")) else ""
        if not raw:
            continue
        idx = json.loads(raw)
        idx["asset_id"] = aid  # the index names its clip; everything else in it is about the pictures
        storage.local_path(_key(a, "index.json")).write_text(json.dumps(idx))
        for name in ("proxy.mp4", "thumb.jpg"):
            storage.copy(_key(t, name), _key(a, name))
        storage.copy(t["original_key"], a["original_key"])
        db().put(ASSETS, aid, a)
    return p


def free_edit_open(u: dict) -> bool:
    """The one free AI edit on a sample project: once per account, verified email, not for refused sign-ups."""
    if u.get("sample_edit_used") or not u.get("email_verified"):
        return False
    return ((u.get("credits") or {}).get("signup")) not in ("disposable_email", "inbox_already_used")


def claim_free_edit(uid: str) -> bool:
    """Marks the free sample edit used. False when it already was (two edits at once: only one is free)."""
    won = False

    def claim(d: dict | None) -> dict | None:
        nonlocal won
        won = False
        if d is None or d.get("sample_edit_used"):
            return None
        won = True
        return {**d, "sample_edit_used": now_iso()}

    db().transact_update(USERS, uid, claim)
    return won
