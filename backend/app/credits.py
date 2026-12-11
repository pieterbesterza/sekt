"""AI credits. AI edits run on SEKT's Anthropic keys and cost credits: 1 for a Sonnet edit, 2 for an Opus edit.
Instant (rule-based) edits and styles are free, and a request only costs credits when it actually changes the video.

A user's balance has three buckets:
  plan    - the monthly allowance of a paid plan (refilled each month, unused credits don't roll over)
  topup   - bought packs (kept until used)
  free    - the one-time sign-up credits
Paid credits (plan, then top-up) are used first and run in the "paid" pool; sign-up credits run in the "free" pool,
on Sonnet only. Each pool has its own Anthropic key and daily budget, so abuse of free credits can never pause AI
for paying users.

Sign-up credits are granted once per real inbox (Gmail dots and +tags don't make a new inbox), never to throwaway
email domains, at most a few per IP address per day and a capped number per day overall.
Every change is written to the credits ledger (collection "credits").
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from .config import settings
from .plans import plan_for
from .store import CREDITS, SIGNUP_GRANTS, USAGE, USERS, db, new_id, now_iso

log = logging.getLogger(__name__)

MODEL_COST = {"claude-sonnet-5-5": 1, "claude-opus-5-5": 2}
DEFAULT_MODEL = "claude-sonnet-5-5"
FREE_MODEL = "claude-sonnet-5-5"
BUCKETS = ("plan", "topup", "free")
POOL_BUCKETS = {"paid": ("plan", "topup"), "free": ("free",)}
# Top-up packs: credits and their US dollar price (the same prices exist in Dodo's catalog)
PACKS = {
    "s": {"credits": 50, "usd": 5},
    "m": {"credits": 150, "usd": 12},
    "l": {"credits": 400, "usd": 29},
}
GMAIL = {"gmail.com", "googlemail.com"}


class OutOfCredits(Exception):
    pass


def cost_of(model: str) -> int:
    return MODEL_COST.get(model, 1)


def model_for(user: dict) -> str:
    """Sonnet unless the user picked Opus in Settings (older accounts were saved with Opus as the default)."""
    s = user.get("settings") or {}
    m = s.get("model")
    return m if s.get("model_chosen") and m in MODEL_COST else DEFAULT_MODEL


# ---------------------------------------------------------------- sign-up credits: anti-abuse

def canonical_email(email: str) -> str:
    """One inbox, one address: lower-case, no +tags, and no dots for Gmail."""
    local, _, domain = (email or "").strip().lower().partition("@")
    local = local.split("+", 1)[0]
    if domain in GMAIL:
        local, domain = local.replace(".", ""), "gmail.com"
    return f"{local}@{domain}"


DISPOSABLE_LIST = Path(__file__).parent / "data" / "disposable_domains.txt"


@lru_cache(maxsize=1)
def _disposable() -> frozenset[str]:
    try:
        text = DISPOSABLE_LIST.read_text()
    except OSError:  # never let a missing data file break sign-in; /api/health reports it
        log.error("disposable email list missing at %s", DISPOSABLE_LIST)
        return frozenset()
    return frozenset(line.strip() for line in text.splitlines() if line.strip() and not line.startswith("#"))


def is_disposable(email: str) -> bool:
    domain = (email or "").rsplit("@", 1)[-1].lower()
    parts = domain.split(".")
    return any(".".join(parts[i:]) in _disposable() for i in range(len(parts) - 1))


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _try_signup_grant(user: dict, ip: str) -> str:
    """Grant the sign-up credits if allowed. Returns what happened (for the user record and the logs)."""
    email = user.get("email", "")
    if is_disposable(email):
        return "disposable_email"
    day = _today()
    if ip and len(db().query(SIGNUP_GRANTS, ip=ip, day=day)) >= settings.signup_grants_per_ip_per_day:
        return "ip_limit"  # try again another day
    if len(db().query(SIGNUP_GRANTS, day=day)) >= settings.signup_grants_per_day:
        return "daily_limit"
    key = hashlib.sha256(canonical_email(email).encode()).hexdigest()

    def claim(d: dict | None) -> dict | None:
        return None if d else {"uid": user["id"], "ip": ip, "day": day, "created_at": now_iso()}

    if db().transact_update(SIGNUP_GRANTS, key, claim) is None:
        return "inbox_already_used"
    add(user["id"], settings.signup_credits, "free", "signup", day=day)
    log.info("free_credit_grant uid=%s ip=%s", user["id"], ip)  # counted by a log-based metric (spike alert)
    return "granted"


# ---------------------------------------------------------------- balance

def _empty() -> dict:
    return {"plan": 0, "free": 0, "topup": 0, "plan_refilled_at": None, "signup": None}


def _ledger(uid: str, delta: int, reason: str, bucket: str, balance: dict, **extra) -> None:
    db().put(CREDITS, new_id(), {"uid": uid, "delta": delta, "reason": reason, "bucket": bucket,
                                 "balance_after": sum(balance[b] for b in BUCKETS), "created_at": now_iso(), **extra})


def _months_between(a: datetime, b: datetime) -> int:
    return (b.year - a.year) * 12 + (b.month - a.month) - (1 if b.day < a.day else 0)


def next_refill(last: datetime) -> datetime:
    """When an allowance refilled at `last` refills again (same day next month, clamped to the month's end)."""
    import calendar  # noqa: PLC0415

    y, m = (last.year + 1, 1) if last.month == 12 else (last.year, last.month + 1)
    return last.replace(year=y, month=m, day=min(last.day, calendar.monthrange(y, m)[1]))


def balance(user: dict, ip: str = "", grant: bool = True) -> dict:
    """The user's buckets, refilling the monthly plan allowance and (when `grant`, with the client's IP) granting
    sign-up credits when due."""
    uid = user["id"]
    plan = plan_for(user)
    allowance = plan.limits.ai_credits_per_month

    monthly: list[bool] = [False]  # a monthly refill of the same plan (not a new plan): worth a "they're back" email

    def refill(u: dict | None) -> dict | None:
        if u is None:
            return None
        c = {**_empty(), **(u.get("credits") or {})}
        now = datetime.now(timezone.utc)
        if allowance:
            last = datetime.fromisoformat(c["plan_refilled_at"]) if c.get("plan_refilled_at") else None
            # refill monthly, and straight away when the plan changes (an upgrade gets the bigger allowance now)
            if last is None or _months_between(last, now) >= 1 or c.get("plan_refilled_for") != plan.id:
                monthly[:] = [last is not None and c.get("plan_refilled_for") == plan.id]
                c["plan"], c["plan_refilled_at"], c["plan_refilled_for"] = allowance, now.isoformat(), plan.id
                return {**u, "credits": c}
        elif c["plan"] or c.get("plan_refilled_for"):
            c["plan"], c["plan_refilled_for"] = 0, None  # plan ended: the allowance goes with it
            return {**u, "credits": c}
        return None

    new = db().transact_update(USERS, uid, refill)
    if new is not None:
        user["credits"] = new["credits"]
        if allowance:
            _ledger(uid, allowance, "plan_allowance", "plan", new["credits"], plan=plan.id)
            if monthly[0]:
                from . import lifecycle  # noqa: PLC0415 - lifecycle imports credits lazily too

                lifecycle.credits_refilled(uid, allowance, new["credits"]["plan_refilled_at"][:7])

    c = {**_empty(), **(user.get("credits") or {})}
    # older accounts stored a boolean; anything final (granted / refused for good) isn't retried
    done = c.get("signup") in ("granted", "disposable_email", "inbox_already_used") or c.get("signup_granted")
    if grant and user.get("email_verified") and not done:
        outcome = _try_signup_grant(user, ip)
        fresh = (db().get(USERS, uid) or {}).get("credits") or {}
        c = {**_empty(), **fresh, "signup": outcome}
        db().update(USERS, uid, {"credits": c})
        user["credits"] = c
    total = sum(c[b] for b in BUCKETS)
    topup_cap = (c.get("topup_peak") or 0) if c["topup"] else 0
    free_cap = (c.get("free_peak") or settings.signup_credits) if c["free"] else 0  # older grants had no peak
    capacity = allowance + topup_cap + free_cap
    return {**{b: c[b] for b in BUCKETS}, "total": total, "allowance": allowance, "capacity": max(capacity, total),
            "plan_refilled_at": c.get("plan_refilled_at"), "signup": c.get("signup")}


def funding(user: dict) -> tuple[str, str] | None:
    """Which pool pays for the next AI edit, and with which model: paid credits first (any model), then sign-up
    credits (Sonnet only). None when the user can't afford an edit."""
    c = {**_empty(), **(user.get("credits") or {})}
    model = model_for(user)
    if c["plan"] + c["topup"] >= cost_of(model):
        return "paid", model
    if c["plan"] + c["topup"] >= cost_of(FREE_MODEL) and model != FREE_MODEL:
        return "paid", FREE_MODEL  # not enough paid credits left for Opus: use Sonnet rather than refuse
    if c["free"] >= cost_of(FREE_MODEL):
        return "free", FREE_MODEL
    return None


def spend(user: dict, amount: int, *, pool: str, project_id: str, model: str, version: int | None) -> dict:
    """Take `amount` credits from the pool's buckets. Raises OutOfCredits without changing anything."""
    uid = user["id"]
    buckets = POOL_BUCKETS[pool]
    taken: dict[str, int] = {}

    def take(u: dict | None) -> dict | None:
        if u is None:
            raise OutOfCredits()
        c = {**_empty(), **(u.get("credits") or {})}
        if sum(c[b] for b in buckets) < amount:
            raise OutOfCredits()
        left = amount
        taken.clear()
        for b in buckets:
            n = min(left, c[b])
            if n:
                c[b] -= n
                taken[b] = n
                left -= n
        return {**u, "credits": c}

    new = db().transact_update(USERS, uid, take)
    c = new["credits"]
    for b, n in taken.items():
        _ledger(uid, -n, "ai_edit", b, c, project_id=project_id, model=model, version=version, pool=pool)
    user["credits"] = c
    return c


def add(uid: str, amount: int, bucket: str, reason: str, once: str | None = None, **extra) -> dict:
    """Add credits. With `once` (a payment id) the grant happens at most once, checked in the same transaction
    as the grant, so a retried or duplicated payment notification can never add the credits twice."""
    seen = False

    def put(u: dict | None) -> dict | None:
        nonlocal seen
        seen = False  # Firestore may run this more than once
        if u is None:
            return None
        applied = list(u.get("applied_payments") or [])
        if once and once in applied:
            seen = True
            return None  # no write
        c = {**_empty(), **(u.get("credits") or {})}
        c[bucket] += amount
        c[f"{bucket}_peak"] = c[bucket]  # what the wallet bar counts down from
        out = {**u, "credits": c}
        if once:
            out["applied_payments"] = (applied + [once])[-200:]
        return out

    new = db().transact_update(USERS, uid, put)
    if new is not None:
        _ledger(uid, amount, reason, bucket, new["credits"], **extra)
        return new["credits"]
    if seen:
        return {**_empty(), **((db().get(USERS, uid) or {}).get("credits") or {})}
    return _empty()


# ---------------------------------------------------------------- pools and budgets

def key_for(pool: str) -> str:
    return (settings.anthropic_paid_key or settings.anthropic_key) if pool == "paid" else settings.anthropic_key


def pool_spend_today(pool: str) -> float:
    return round(sum(u.get("cost_usd", 0) for u in db().query(USAGE, day=_today()) if u.get("pool", "paid") == pool), 4)


def pool_paused(pool: str) -> bool:
    budget = settings.free_ai_daily_budget_usd if pool == "free" else settings.ai_daily_budget_usd
    return pool_spend_today(pool) >= budget


def grants_today() -> int:
    return len(db().query(SIGNUP_GRANTS, day=_today()))
