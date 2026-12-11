"""Opt-in showcase (prompt 05, 5.5): "Feature my video" at export. Every plan.

The consent is recorded with the version of its wording, the time and the IP. The admin queue marks each video "Used"
or "Not used"; only "Used" earns SHOWCASE_REWARD free AI edits and a thank-you email, at most once per video.
Withdrawing takes the video out of the queue straight away (a video already used stays used, and keeps its credits;
we take it down from where we posted it by hand, see the admin note).
"""
from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from .. import credits, mailer
from ..config import settings
from ..security import admin_user, audit, client_ip, current_user, limiter
from ..store import EXPORTS, PROJECTS, SHOWCASE, USERS, db, newest, now_iso
from .common import media_url, own_export

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["showcase"])

SHOWCASE_REWARD = 50
CONSENT_VERSION = "2026-11-23"
CONSENT_TEXT = ("SEKT may show this video on its website and social accounts, with or without credit to me. I own it or "
                "have permission from everyone in it. I can withdraw this any time; if SEKT uses it, I get 50 free AI edits.")


class ConsentIn(BaseModel):
    consent: bool
    version: str


def _state(eid: str) -> dict:
    d = db().get(SHOWCASE, eid)
    return {"status": d["status"], "consented_at": d["consent"]["at"]} if d else {"status": None}


@router.get("/showcase/terms")
def terms() -> dict:
    return {"version": CONSENT_VERSION, "text": CONSENT_TEXT, "reward": SHOWCASE_REWARD}


@router.get("/exports/{eid}/showcase")
def showcase_state(eid: str, u: dict = Depends(current_user)) -> dict:
    own_export(u, eid)
    return _state(eid)


@router.post("/exports/{eid}/showcase")
def opt_in(eid: str, body: ConsentIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"showcase:{u['id']}", 30, 3600)
    e = own_export(u, eid)
    if not body.consent:
        raise HTTPException(400, "Tick the box to offer this video.")
    if body.version != CONSENT_VERSION:
        raise HTTPException(409, "The wording changed. Reload and read it again.")
    if e.get("status") in ("failed", "canceled"):
        raise HTTPException(400, "This export didn't finish.")
    if db().get(SHOWCASE, eid):
        return _state(eid)
    ip = client_ip(request)
    db().put(SHOWCASE, eid, {"uid": u["id"], "export_id": eid, "project_id": e["project_id"], "status": "pending",
                             "created_at": now_iso(),
                             "consent": {"version": CONSENT_VERSION, "text": CONSENT_TEXT, "at": now_iso(), "ip": ip}})
    db().update(EXPORTS, eid, {"showcase": "pending"})
    audit(u["id"], "showcase.opt_in", {"export": eid, "version": CONSENT_VERSION}, ip)
    return _state(eid)


@router.delete("/exports/{eid}/showcase")
def withdraw(eid: str, request: Request, u: dict = Depends(current_user)) -> dict:
    """Consent withdrawn: out of the queue now. Credits already earned stay."""
    own_export(u, eid)
    d = db().get(SHOWCASE, eid)
    if d:
        db().delete(SHOWCASE, eid)
        audit(u["id"], "showcase.withdrawn", {"export": eid, "was": d.get("status")}, client_ip(request))
        if d.get("status") == "used":
            from ..alerts import admin_alert
            admin_alert("Showcase consent withdrawn", [f"The owner withdrew consent for export {eid}, which was already "
                                                       "used. Take it down where it was posted."])
    db().update(EXPORTS, eid, {"showcase": None})
    return {"status": None}


# ---- admin queue -------------------------------------------------------------------------------------------------

@router.get("/admin/showcase")
def queue(_: dict = Depends(admin_user)) -> dict:
    rows = []
    for d in newest(db().query(SHOWCASE), limit=200):
        e = db().get(EXPORTS, d["export_id"]) or {}
        owner = db().get(USERS, d["uid"]) or {}
        p = db().get(PROJECTS, d["project_id"]) or {}
        done = e.get("status") == "done"
        rows.append({"id": d["id"], "status": d["status"], "created_at": d["created_at"], "decided_at": d.get("decided_at"),
                     "title": p.get("name", "Video"), "email": owner.get("email", ""), "export_status": e.get("status"),
                     "duration": e.get("duration", 0), "width": e.get("width", 0), "height": e.get("height", 0),
                     "consent_version": d["consent"]["version"],
                     "watch": media_url("xwatch", e["id"], e["uid"]) if done else None,
                     "file": media_url("xfile", e["id"], e["uid"]) if done else None,
                     "thumb": media_url("xthumb", e["id"], e["uid"]) if done and e.get("thumb_key") else None})
    return {"items": rows, "reward": SHOWCASE_REWARD}


class DecisionIn(BaseModel):
    decision: Literal["used", "not_used"]


@router.post("/admin/showcase/{eid}")
def decide(eid: str, body: DecisionIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    d = db().get(SHOWCASE, eid)
    if not d:
        raise HTTPException(404, "Not in the queue (the owner may have withdrawn it).")
    if d["status"] == "used":
        raise HTTPException(409, "Already marked as used.")
    db().update(SHOWCASE, eid, {"status": body.decision, "decided_at": now_iso(), "decided_by": admin["id"]})
    db().update(EXPORTS, eid, {"showcase": body.decision})
    audit(admin["id"], f"showcase.{body.decision}", {"export": eid, "owner": d["uid"]}, client_ip(request))
    if body.decision == "used":
        credits.add(d["uid"], SHOWCASE_REWARD, "free", "showcase_used", once=f"showcase:{eid}", export=eid)
        _thank(d)
    return {"ok": True, "status": body.decision}


def _thank(d: dict) -> None:
    owner = db().get(USERS, d["uid"]) or {}
    if not owner.get("email"):
        return
    title = (db().get(PROJECTS, d["project_id"]) or {}).get("name", "your video")
    heading = "We're featuring your video"
    paras = [f"Thanks for letting us show \"{title}\". It's going up on SEKT's site or social accounts.",
             f"We've added {SHOWCASE_REWARD} free AI edits to your wallet as a thank-you.",
             "Changed your mind? Open the export in SEKT and turn off \"Feature my video\". We'll take it down."]
    try:
        mailer.send(owner["email"], heading, "\n\n".join(paras + [f"{settings.site_url}/wallet"]),
                    mailer.layout(heading, paras, ("Open your wallet", f"{settings.site_url}/wallet")))
    except mailer.MailError:
        log.warning("showcase thank-you email not sent for %s", d["id"])
