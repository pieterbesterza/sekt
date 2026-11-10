"""Creator program: creators with an audience apply to make a video about SEKT and get AI edits for it.

Cost stays small and in our hands: nothing is granted until an admin approves an application, and the credits come
in two parts, a starter amount to make the video with and the rest once the video is live and checked. Amounts
follow the audience size (TIERS) and an admin can change them per creator. One application per account (id = uid);
a rejected creator can apply again after REAPPLY_DAYS.

Statuses: pending -> approved (starter granted) -> posted (creator sent the link) -> completed (reward granted).
An admin can reject at any stage before completed, and can soft-delete any application (status "deleted",
reversible with restore) to clear it out of the queue. A deleted or rejected account can apply again.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import credits, mailer
from ..config import settings
from ..security import admin_user, audit, client_ip, current_user, limiter
from ..store import CREATORS, db, newest, now_iso

log = logging.getLogger(__name__)
router = APIRouter(tags=["creators"])

MIN_FOLLOWERS = 1_000
REAPPLY_DAYS = 60
MAX_GRANT = 2_000  # per step, a guard against a typo on the admin page
# (from followers, name, starter credits, credits once the video is live)
TIERS = [(1_000, "Growing", 25, 75), (10_000, "Established", 50, 200), (100_000, "Large", 100, 400)]
PLATFORMS = ("youtube", "tiktok", "instagram", "x", "twitch", "facebook", "other")


def tier_for(followers: int) -> dict:
    t = [x for x in TIERS if followers >= x[0]][-1]
    return {"min": t[0], "name": t[1], "starter": t[2], "reward": t[3]}


def _public(a: dict) -> dict:
    return {k: a.get(k) for k in ("status", "platform", "channel_url", "followers", "video_url", "created_at",
                                  "starter_credits", "reward_credits", "decided_at")}


@router.get("/api/creators/program")
def program() -> dict:
    return {"min_followers": MIN_FOLLOWERS, "platforms": PLATFORMS,
            "tiers": [{"min": m, "name": n, "starter": s, "reward": r, "total": s + r} for m, n, s, r in TIERS]}


@router.get("/api/creators/me")
def mine(u: dict = Depends(current_user)) -> dict:
    a = db().get(CREATORS, u["id"])
    if a and a.get("status") == "deleted":  # a deleted application is hidden; the account may apply again
        a = None
    return {"application": _public(a) if a else None}


class ApplyIn(BaseModel):
    platform: str = Field(pattern=f"^({'|'.join(PLATFORMS)})$")
    channel_url: str = Field(min_length=8, max_length=300, pattern=r"^https?://\S+$")
    followers: int = Field(ge=0, le=1_000_000_000)
    other_links: str = Field("", max_length=600)
    niche: str = Field(min_length=2, max_length=120)
    country: str = Field(min_length=2, max_length=60)
    idea: str = Field(min_length=20, max_length=2000)
    agree: bool


def _notify_admin(subject: str, text: str) -> None:
    if settings.mail != "smtp" or not settings.admin_emails:
        return
    try:
        mailer.send(settings.admin_emails[0], subject, text, "<pre style='font:14px/1.5 sans-serif;white-space:pre-wrap'>"
                    + text.replace("&", "&amp;").replace("<", "&lt;") + "</pre>")
    except mailer.MailError:
        log.warning("creator program mail not sent; it's on the admin page")


@router.post("/api/creators/apply")
def apply(body: ApplyIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"creator-apply:{u['id']}", 5, 3600)
    if not body.agree:
        raise HTTPException(400, "Please agree to the program rules.")
    if body.followers < MIN_FOLLOWERS:
        raise HTTPException(400, f"The program is for creators with at least {MIN_FOLLOWERS:,} followers on one platform.")
    old = db().get(CREATORS, u["id"])
    if old and old["status"] not in ("rejected", "deleted"):
        raise HTTPException(409, "You've already applied.")
    if old and old["status"] == "rejected" \
            and datetime.now(timezone.utc) - datetime.fromisoformat(old.get("decided_at") or old["created_at"]) \
            < timedelta(days=REAPPLY_DAYS):
        raise HTTPException(409, f"You can apply again {REAPPLY_DAYS} days after your last application.")
    t = tier_for(body.followers)
    db().put(CREATORS, u["id"], {"uid": u["id"], "email": u.get("email", ""), "name": u.get("name", ""),
                                 **body.model_dump(exclude={"agree"}), "tier": t["name"], "status": "pending",
                                 "agreed_at": now_iso(), "ip": client_ip(request), "created_at": now_iso(),
                                 "notes": [], "previous": (old or {}).get("created_at")})
    audit(u["id"], "creator.apply", {"followers": body.followers, "platform": body.platform}, client_ip(request))
    _notify_admin(f"[SEKT creators] {u.get('email')} applied ({body.followers:,} on {body.platform})",
                  f"{u.get('name')} <{u.get('email')}>\n{body.channel_url}\n{body.followers:,} followers on "
                  f"{body.platform} · {body.niche} · {body.country}\n\n{body.idea}\n\n{body.other_links}")
    return {"ok": True}


class VideoIn(BaseModel):
    url: str = Field(min_length=8, max_length=300, pattern=r"^https?://\S+$")


@router.post("/api/creators/video")
def video(body: VideoIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"creator-video:{u['id']}", 10, 3600)

    def post(a: dict | None) -> dict | None:
        return {**a, "video_url": body.url, "status": "posted", "posted_at": now_iso()} \
            if a and a["status"] in ("approved", "posted") else None
    if db().transact_update(CREATORS, u["id"], post) is None:
        raise HTTPException(409, "There's no approved application on this account.")
    _notify_admin(f"[SEKT creators] {u.get('email')} posted their video", body.url)
    audit(u["id"], "creator.video", {"url": body.url}, client_ip(request))
    return {"ok": True}


# ---------------------------------------------------------------- admin

class ReviewIn(BaseModel):
    action: str = Field(pattern="^(approve|complete|reject|delete|restore)$")
    credits: int = Field(0, ge=0, le=MAX_GRANT)
    note: str = Field("", max_length=1000)


NEXT = {"approve": (("pending",), "approved"), "complete": (("posted", "approved"), "completed"),
        "reject": (("pending", "approved", "posted"), "rejected")}


@router.post("/api/admin/creators/{uid}/review")
def review(uid: str, body: ReviewIn, request: Request, admin: dict = Depends(admin_user)) -> dict:
    # delete/restore grant nothing; only approve/complete move credits
    field = {"approve": "starter_credits", "complete": "reward_credits"}.get(body.action)

    def move(a: dict | None) -> dict | None:  # a double click can't grant twice
        if not a:
            return None
        notes = list(a.get("notes") or []) + ([{"at": now_iso(), "by": admin["email"], "text": body.note}]
                                              if body.note else [])
        if body.action == "delete":  # soft delete: remember where it was so restore can put it back
            if a["status"] == "deleted":
                return None
            return {**a, "prev_status": a["status"], "status": "deleted", "decided_at": now_iso(), "notes": notes}
        if body.action == "restore":
            if a["status"] != "deleted":
                return None
            return {**a, "status": a.get("prev_status") or "pending", "decided_at": now_iso(), "notes": notes}
        allowed, status = NEXT[body.action]
        if a["status"] not in allowed:
            return None
        return {**a, "status": status, "decided_at": now_iso(), "notes": notes,
                **({field: body.credits} if field else {})}
    a = db().transact_update(CREATORS, uid, move)
    if a is None:
        raise HTTPException(409, "This application isn't at that step any more. Reload the page.")
    if field and body.credits:
        # bought-credit bucket: kept until used, any model, and runs in the paid pool, not the sign-up pool
        credits.add(uid, body.credits, "topup", f"creator_{body.action}", by=admin["id"])
    letter = {
        "approve": ("You're in the SEKT creator program",
                    f"Welcome aboard. {body.credits} AI edits are in your SEKT account to make your video with. "
                    "Once it's posted, send us the link from sektvideo.com/creators to get the rest."),
        "complete": ("Thanks for your SEKT video",
                     f"We've seen your video. {body.credits} more AI edits are in your account. Thank you!"),
        "reject": ("Your SEKT creator program application",
                   "Thanks for applying. We can't take you into the creator program this time. "
                   f"You're welcome to apply again in {REAPPLY_DAYS} days."),
    }.get(body.action)  # delete/restore are internal housekeeping; no email to the creator
    if letter and a.get("email") and settings.mail == "smtp":
        subject, text = letter
        try:
            mailer.send(a["email"], subject, text + "\n\nThe SEKT team", f"<p>{text}</p><p>The SEKT team</p>")
        except mailer.MailError:
            log.warning("creator program mail to %s not sent", uid)
    audit(admin["id"], f"admin.creator.{body.action}", {"uid": uid, "credits": body.credits}, client_ip(request))
    return {"ok": True}


def overview() -> list[dict]:
    """For the admin page: the newest applications."""
    return [{k: a.get(k) for k in ("uid", "email", "name", "platform", "channel_url", "followers", "other_links",
                                   "niche", "country", "idea", "tier", "status", "prev_status", "video_url",
                                   "starter_credits", "reward_credits", "created_at", "decided_at")}
            | {"suggested": tier_for(max(a.get("followers") or 0, MIN_FOLLOWERS))}
            for a in newest(db().query(CREATORS), limit=200)]
