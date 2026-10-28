"""Referrals: every user has an invite code; a friend who signs up with it and the person who invited them each get
free AI edits.

Abuse limits: the friend must be a new account (REFERRAL_WINDOW_DAYS) whose own sign-up credits were granted, which
already means a verified, non-disposable, not-yet-used inbox inside the per-IP and daily limits (credits.py). Each
account can be referred once, never by itself, and an inviter is rewarded at most REFERRER_MONTHLY_CAP times a month.
"""
from __future__ import annotations

import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from .. import credits
from ..security import audit, client_ip, current_user, limiter
from ..store import REFERRALS, USERS, db, now_iso

router = APIRouter(prefix="/api/referrals", tags=["referrals"])

REWARD = 5  # AI edits, for each side
REFERRAL_WINDOW_DAYS = 14
REFERRER_MONTHLY_CAP = 20
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O or 1/I: codes get read out loud and typed


def code_for(uid: str) -> str:
    """The user's invite code, created on first use."""
    u = db().get(USERS, uid) or {}
    if u.get("ref_code"):
        return u["ref_code"]
    for _ in range(8):
        code = "".join(secrets.choice(ALPHABET) for _ in range(7))
        claimed = db().transact_update(REFERRALS, code, lambda d: None if d else {"uid": uid, "created_at": now_iso()})
        if claimed is not None:
            def keep_first(d: dict | None) -> dict | None:  # two tabs at once: the first code wins
                return None if d is None or d.get("ref_code") else {**d, "ref_code": code}
            db().transact_update(USERS, uid, keep_first)
            return (db().get(USERS, uid) or {}).get("ref_code") or code
    raise HTTPException(503, "Couldn't create an invite code. Try again.")


def _month_rewards(uid: str) -> int:
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    return sum(1 for u in db().query(USERS, referred_by=uid) if (u.get("referral_rewarded_at") or "").startswith(month))


@router.get("")
def mine(u: dict = Depends(current_user)) -> dict:
    friends = db().query(USERS, referred_by=u["id"])
    rewarded = sum(1 for f in friends if f.get("referral_rewarded_at"))
    return {"code": code_for(u["id"]), "reward": REWARD, "joined": len(friends), "rewarded": rewarded,
            "earned": rewarded * REWARD, "monthly_cap": REFERRER_MONTHLY_CAP}


class ClaimIn(BaseModel):
    code: str = Field(min_length=4, max_length=16)


@router.post("/claim")
def claim(body: ClaimIn, request: Request, u: dict = Depends(current_user)) -> dict:
    limiter.hit(f"ref-claim:{u['id']}", 10, 3600)
    code = body.code.strip().upper()
    ref = db().get(REFERRALS, code)
    if not ref:
        raise HTTPException(404, "That invite link isn't valid.")
    inviter = db().get(USERS, ref["uid"])
    if not inviter or inviter["id"] == u["id"]:
        raise HTTPException(400, "You can't use your own invite link.")
    if u.get("referred_by"):
        raise HTTPException(409, "This account already joined through an invite.")
    created = datetime.fromisoformat(u.get("created_at") or now_iso())
    if datetime.now(timezone.utc) - created > timedelta(days=REFERRAL_WINDOW_DAYS):
        raise HTTPException(409, "Invite links are for new accounts.")
    # the friend's own sign-up credits must have been granted: verified, real, unused inbox within the IP limits
    ip = client_ip(request)
    c = credits.balance(u, ip)
    if not (c.get("signup") == "granted" or (u.get("credits") or {}).get("signup_granted")):
        raise HTTPException(409, "This account can't use an invite.")

    def mark(d: dict | None) -> dict | None:  # once per account, even with two requests racing
        return None if d is None or d.get("referred_by") else {**d, "referred_by": inviter["id"], "referred_at": now_iso()}
    if db().transact_update(USERS, u["id"], mark) is None:
        raise HTTPException(409, "This account already joined through an invite.")
    credits.add(u["id"], REWARD, "free", "referral_joined", inviter=inviter["id"])
    inviter_rewarded = False
    if not inviter.get("suspended") and _month_rewards(inviter["id"]) < REFERRER_MONTHLY_CAP:
        credits.add(inviter["id"], REWARD, "free", "referral_reward", friend=u["id"])
        db().update(USERS, u["id"], {"referral_rewarded_at": now_iso()})
        inviter_rewarded = True
    audit(u["id"], "referral.claimed", {"inviter": inviter["id"], "inviter_rewarded": inviter_rewarded}, ip)
    return {"ok": True, "credits": REWARD}
