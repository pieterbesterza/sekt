"""Plans and their limits. Creator and Pro are sold through Dodo Payments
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
    ai_credits_per_month: int  # included AI edits
    voice_chars_per_month: int = 0  # AI voiceover (paid plans), about 15 characters a second
    taste_rules: int | None = 3  # saved editing preferences sent to the AI (taste.py); None: unlimited
    versions_kept: int | None = 20  # versions kept per project (oldest unstarred go first); None: unlimited
    # exports (prompt 03). Long exports render in chunks (render/chunks.py), so the cap is a plan rule, not a
    # Cloud Tasks one. All of these are checked by the export API, not just hidden in the dialog.
    max_export_seconds: float = 15 * 60
    export_fps_max: int = 30  # the source frame rate is kept up to this
    export_hq: bool = False  # "High quality": CRF 16, slower preset
    export_hevc: bool = False
    export_4k: bool = False
    speaker_framing: bool = False  # two-person 9:16 reframes follow whoever is talking
    handoff: bool = False  # FCPXML / Premiere XML / EDL for other editors (the SRT alone is free)
    originals_4k: bool = False  # untouched originals over 1080p are kept for 4K masters
    priority: bool = False  # exports go in the priority render lane
    # publishing straight to YouTube / Instagram / TikTok (prompt 05, 5.1; api/publish.py)
    publish_accounts: int = 1  # connected accounts per platform
    publish_schedule: bool = False  # pick a time up to 30 days ahead
    publish_ai_copy: bool = False  # AI-written title, description and hashtags (no credit)


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    tagline: str
    price_month: float  # USD, for reference ("about $15")
    price_year: float  # USD, billed yearly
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
        "free", "Free", "Try SEKT with instant edits.", 0, 0, _free_limits(),
        ["5 free AI edits to try", "Try it on sample footage: the first AI edit there is free",
         "Instant edits and one-click styles", "Recut any edit for 16:9, 9:16, 1:1 or 4:5, free", "Story outline before the first cut",
         "Search your footage by what's in it", "AI remembers up to 3 of your editing preferences", "15 min of footage a day",
         "1080p exports for YouTube, Shorts, TikTok and Reels", "Exports up to 15 min, up to 30 fps",
         "9:16 reframes pan to follow the subject", "Fast upload: big clips shrink in your browser first",
         "Captions as an SRT file", "Exports carry a small Made with SEKT mark",
         "Post straight to YouTube, Instagram and TikTok (one account each)",
         "Version history: last 20 versions per project", "1 GB storage · originals kept 7 days"]),
    "creator": Plan(
        "creator", "Creator", "For people who post every week.", 15, 144,
        Limits(max_upload_bytes=4 * GB, max_asset_seconds=30 * 60, storage_bytes=25 * GB, raw_minutes_per_day=120,
               raw_minutes_per_month=400, render_minutes_per_day=120, original_retention_days=30,
               ai_credits_per_month=150, voice_chars_per_month=20_000, taste_rules=None,
               versions_kept=None, max_export_seconds=30 * 60, export_fps_max=60, export_hq=True,
               export_hevc=True, speaker_framing=True, priority=True, publish_accounts=5, publish_schedule=True,
               publish_ai_copy=True),
        ["AI editing: describe it, SEKT edits it", "150 AI edits a month (instant edits are free)", "AI voiceover: about 20 min of narration a month",
         "AI remembers all your editing preferences", "Unlimited version history", "No SEKT watermark",
         "400 min of footage a month · clips up to 30 min", "25 GB storage · originals kept 30 days",
         "Exports up to 30 min in the priority render lane", "60 fps, High quality and HEVC exports",
         "Speaker framing: two-person 9:16 follows whoever is talking",
         "Schedule posts to YouTube, Instagram and TikTok, up to 5 accounts each",
         "AI writes the title, description and hashtags (free, no AI edit used)",
         "Top up with extra AI edits any time"], highlight=True),
    "pro": Plan(
        "pro", "Pro", "For channels, agencies and businesses.", 29, 288,
        Limits(max_upload_bytes=10 * GB, max_asset_seconds=30 * 60, storage_bytes=100 * GB,
               raw_minutes_per_day=300, raw_minutes_per_month=1000, render_minutes_per_day=300,
               original_retention_days=30, ai_credits_per_month=300, voice_chars_per_month=60_000, taste_rules=None,
               versions_kept=None, max_export_seconds=60 * 60, export_fps_max=60, export_hq=True,
               export_hevc=True, export_4k=True, speaker_framing=True, handoff=True, originals_4k=True,
               priority=True, publish_accounts=5, publish_schedule=True, publish_ai_copy=True),
        ["Everything in Creator", "AI voiceover: about 1 hour of narration a month", "300 AI edits a month, including Opus (counts as 2)",
         "1,000 min of footage a month · clips up to 30 min", "4K exports from untouched 4K originals",
         "Exports up to 60 min", "Editor handoff: Final Cut (FCPXML), Premiere (XML) and EDL",
         "100 GB storage", "Priority support"]),
}


def plan_for(user: dict | None) -> Plan:
    """A paid plan applies while it's paid up (plan_until is set by Dodo's webhooks)."""
    u = user or {}
    pid = u.get("plan") or "free"
    if pid != "free" and (u.get("plan_until") or "") < datetime.now(timezone.utc).isoformat():
        pid = "free"
    return PLANS.get(pid, PLANS["free"])


def limits_for(user: dict | None) -> Limits:
    return plan_for(user).limits


PUBLISH_LINES = ("YouTube, Instagram and TikTok", "AI writes the title")


def public_plans() -> list[dict]:
    from .publishing import enabled as publishing_enabled  # lines about posting show once a platform is switched on
    on = bool(publishing_enabled())
    out = []
    for p in PLANS.values():
        d = asdict(p)
        if not on:
            d["features"] = [f for f in d["features"] if not any(k in f for k in PUBLISH_LINES)]
        lim = d.pop("limits")
        d["limits"] = {"storage_gb": lim["storage_bytes"] / GB, "raw_minutes_per_day": lim["raw_minutes_per_day"],
                       "raw_minutes_per_month": lim["raw_minutes_per_month"],
                       "max_clip_minutes": lim["max_asset_seconds"] / 60,
                       "original_retention_days": lim["original_retention_days"],
                       "ai_credits_per_month": lim["ai_credits_per_month"],
                       "voice_minutes_per_month": round(lim["voice_chars_per_month"] / 15 / 60),
                       "taste_rules": lim["taste_rules"], "versions_kept": lim["versions_kept"],
                       "max_export_minutes": lim["max_export_seconds"] / 60, "export_fps_max": lim["export_fps_max"],
                       "export_hq": lim["export_hq"], "export_hevc": lim["export_hevc"],
                       "export_4k": lim["export_4k"], "speaker_framing": lim["speaker_framing"],
                       "handoff": lim["handoff"], "originals_4k": lim["originals_4k"], "priority": lim["priority"],
                       "publish_accounts": lim["publish_accounts"], "publish_schedule": lim["publish_schedule"],
                       "publish_ai_copy": lim["publish_ai_copy"]}
        out.append(d)
    return out
