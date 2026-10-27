"""Plans and their limits. Free is the beta (bring your own Anthropic key). Creator and Pro are sold through PayFast
subscriptions (api/billing.py); the public can buy once SEKT_BILLING=1. The pricing maths is in PRICING.md.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone

from .config import settings

GB = 1024**3


@dataclass(frozen=True)
class Limits:
    max_upload_bytes: int
    max_asset_seconds: float
    storage_bytes: int
    raw_minutes_per_day: float
    raw_minutes_per_month: float | None  # None: only the daily limit applies
    render_minutes_per_day: float
    original_retention_days: int
    ai_credits_per_month: int  # included AI edits (no key needed); 0 means bring your own key


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    tagline: str
    price_month: float  # USD, for reference ("about $15")
    price_year: float  # USD, billed yearly
    price_zar_month: int  # what PayFast charges
    price_zar_year: int
    limits: Limits
    features: list[str] = field(default_factory=list)
    highlight: bool = False


def _free_limits() -> Limits:
    return Limits(max_upload_bytes=settings.max_upload_bytes, max_asset_seconds=settings.max_asset_seconds,
                  storage_bytes=settings.max_user_storage_bytes, raw_minutes_per_day=settings.max_raw_minutes_per_day,
                  raw_minutes_per_month=None, render_minutes_per_day=settings.max_render_minutes_per_day,
                  original_retention_days=settings.original_retention_days, ai_credits_per_month=0)


PLANS: dict[str, Plan] = {
    "free": Plan(
        "free", "Free", "The beta. Bring your own Anthropic key.", 0, 0, 0, 0, _free_limits(),
        ["AI editing with your own Anthropic key", "Simple edits without any key", "15 min of footage a day",
         "1080p exports for YouTube, Shorts, TikTok and Reels", "1 GB storage · originals kept 7 days"]),
    "creator": Plan(
        "creator", "Creator", "For people who post every week.", 15, 144, 279, 2679,
        Limits(max_upload_bytes=4 * GB, max_asset_seconds=60 * 60, storage_bytes=25 * GB, raw_minutes_per_day=120,
               raw_minutes_per_month=400, render_minutes_per_day=120, original_retention_days=30,
               ai_credits_per_month=150),
        ["AI editing included, no API key needed", "150 AI edits a month (simple edits are free)",
         "400 min of footage a month · clips up to 1 hour", "25 GB storage · originals kept 30 days",
         "Faster processing queue"], highlight=True),
    "pro": Plan(
        "pro", "Pro", "For channels, agencies and businesses.", 29, 288, 549, 5269,
        Limits(max_upload_bytes=10 * GB, max_asset_seconds=3 * 60 * 60, storage_bytes=100 * GB,
               raw_minutes_per_day=300, raw_minutes_per_month=1000, render_minutes_per_day=300,
               original_retention_days=30, ai_credits_per_month=300),
        ["Everything in Creator", "300 AI edits a month, including Opus (counts as 2)",
         "1,000 min of footage a month · clips up to 3 hours", "100 GB storage", "Priority processing and support"]),
}


def plan_for(user: dict | None) -> Plan:
    """A paid plan applies while it's paid up (plan_until is set by PayFast payment notifications)."""
    u = user or {}
    pid = u.get("plan") or "free"
    if pid != "free" and (u.get("plan_until") or "") < datetime.now(timezone.utc).isoformat():
        pid = "free"
    return PLANS.get(pid, PLANS["free"])


def limits_for(user: dict | None) -> Limits:
    return plan_for(user).limits


def public_plans() -> list[dict]:
    out = []
    for p in PLANS.values():
        d = asdict(p)
        lim = d.pop("limits")
        d["limits"] = {"storage_gb": lim["storage_bytes"] / GB, "raw_minutes_per_day": lim["raw_minutes_per_day"],
                       "raw_minutes_per_month": lim["raw_minutes_per_month"],
                       "max_clip_minutes": lim["max_asset_seconds"] / 60,
                       "original_retention_days": lim["original_retention_days"],
                       "ai_credits_per_month": lim["ai_credits_per_month"]}
        out.append(d)
    return out
