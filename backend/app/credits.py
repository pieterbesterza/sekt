"""AI credits. AI edits run on SEKT's Anthropic key and cost credits: 1 for a Sonnet edit, 2 for an Opus edit.
Instant (rule-based) edits and styles are free, and a request only costs credits when it actually changes the video.

A user's balance has three buckets, spent in this order:
  plan    - the monthly allowance of a paid plan (refilled each month, unused credits don't roll over)
  free    - the one-time sign-up credits
  topup   - bought packs (kept until used)
Every change is written to the credits ledger (collection "credits") so balances can be audited and exported.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .config import settings
from .plans import plan_for
from .store import CREDITS, USAGE, USERS, db, new_id, now_iso

MODEL_COST = {"claude-sonnet-5-5": 1, "claude-opus-5-5": 2}
DEFAULT_MODEL = "claude-sonnet-5-5"
BUCKETS = ("plan", "free", "topup")
# Top-up packs: credits, US dollars shown on the site, rand charged by PayFast
PACKS = {
    "s": {"credits": 50, "usd": 5, "zar": 89},
    "m": {"credits": 150, "usd": 12, "zar": 219},
    "l": {"credits": 400, "usd": 29, "zar": 529},
}


class OutOfCredits(Exception):
    pass


def cost_of(model: str) -> int:
    return MODEL_COST.get(model, 1)


def model_for(user: dict) -> str:
    """Sonnet unless the user picked Opus in Settings (older accounts were saved with Opus as the default)."""
    s = user.get("settings") or {}
    m = s.get("model")
    return m if s.get("model_chosen") and m in MODEL_COST else DEFAULT_MODEL


def _empty() -> dict:
    return {"plan": 0, "free": 0, "topup": 0, "plan_refilled_at": None, "signup_granted": False}


def _ledger(uid: str, delta: int, reason: str, bucket: str, balance: dict, **extra) -> None:
    db().put(CREDITS, new_id(), {"uid": uid, "delta": delta, "reason": reason, "bucket": bucket,
                                 "balance_after": sum(balance[b] for b in BUCKETS), "created_at": now_iso(), **extra})


def _months_between(a: datetime, b: datetime) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


def balance(user: dict) -> dict:
    """The user's buckets, refilling the monthly plan allowance and the sign-up grant when due."""
    uid = user["id"]
    plan = plan_for(user)
    allowance = plan.limits.ai_credits_per_month
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    grant_free = False
    if not (user.get("credits") or {}).get("signup_granted") and user.get("email_verified"):
        granted_today = len([c for c in db().query(CREDITS, reason="signup", day=today)])
        grant_free = granted_today < settings.signup_grants_per_day

    def refill(u: dict | None) -> dict | None:
        if u is None:
            return None
        c = {**_empty(), **(u.get("credits") or {})}
        now = datetime.now(timezone.utc)
        changed = False
        if allowance:
            last = datetime.fromisoformat(c["plan_refilled_at"]) if c.get("plan_refilled_at") else None
            # refill monthly, and straight away when the plan changes (an upgrade gets the bigger allowance now)
            if last is None or _months_between(last, now) >= 1 or c.get("plan_refilled_for") != plan.id:
                c["plan"], c["plan_refilled_at"], c["plan_refilled_for"] = allowance, now.isoformat(), plan.id
                c["_refilled"], changed = True, True
        elif c["plan"] or c.get("plan_refilled_for"):
            c["plan"], c["plan_refilled_for"], changed = 0, None, True  # plan ended: the allowance goes with it
        if grant_free and not c.get("signup_granted"):
            c["free"] += settings.signup_credits
            c["signup_granted"], changed = True, True
            c["_granted"] = True
        return {**u, "credits": c} if changed else None

    new = db().transact_update(USERS, uid, refill)
    if new is not None:
        c = new["credits"]
        if c.pop("_refilled", False):
            _ledger(uid, allowance, "plan_allowance", "plan", c, plan=plan.id)
        if c.pop("_granted", False):
            _ledger(uid, settings.signup_credits, "signup", "free", c, day=today)
        db().update(USERS, uid, {"credits": c})
        user["credits"] = c
    c = {**_empty(), **(user.get("credits") or {})}
    return {**{b: c[b] for b in BUCKETS}, "total": sum(c[b] for b in BUCKETS), "allowance": allowance,
            "plan_refilled_at": c.get("plan_refilled_at")}


def spend(user: dict, amount: int, *, project_id: str, model: str, version: int | None) -> dict:
    """Take `amount` credits (plan first, then free, then top-up). Raises OutOfCredits without changing anything."""
    uid = user["id"]
    taken: dict[str, int] = {}

    def take(u: dict | None) -> dict | None:
        if u is None:
            raise OutOfCredits()
        c = {**_empty(), **(u.get("credits") or {})}
        if sum(c[b] for b in BUCKETS) < amount:
            raise OutOfCredits()
        left = amount
        taken.clear()
        for b in BUCKETS:
            n = min(left, c[b])
            if n:
                c[b] -= n
                taken[b] = n
                left -= n
        return {**u, "credits": c}

    new = db().transact_update(USERS, uid, take)
    c = new["credits"]
    for b, n in taken.items():
        _ledger(uid, -n, "ai_edit", b, c, project_id=project_id, model=model, version=version)
    user["credits"] = c
    return c


def add(uid: str, amount: int, bucket: str, reason: str, **extra) -> dict:
    def put(u: dict | None) -> dict | None:
        if u is None:
            return None
        c = {**_empty(), **(u.get("credits") or {})}
        c[bucket] += amount
        return {**u, "credits": c}

    new = db().transact_update(USERS, uid, put)
    if new is not None:
        _ledger(uid, amount, reason, bucket, new["credits"], **extra)
        return new["credits"]
    return _empty()


def platform_spend_today() -> float:
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return round(sum(u.get("cost_usd", 0) for u in db().query(USAGE, day=day) if u.get("billed_to") == "sekt"), 4)


def ai_paused() -> bool:
    return platform_spend_today() >= settings.ai_daily_budget_usd
