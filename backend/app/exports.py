"""Export options and who may use them (prompt 03). Pure: the export API checks a request with `option_error`
before queueing, and the export job turns the stored options into render settings with `resolve`. Plan limits
live in plans.py.

Options (stored on the export as `options`):
  fps         None = keep the source frame rate up to the plan's cap; or an explicit 24-60
  hq          "High quality": CRF 16 and a slower preset (Creator, Pro)
  codec       "h264" | "hevc" (HEVC: Creator, Pro)
  resolution  "hd" (1080p) | "4k" (2160p, Pro; never above the footage's own size)
"""
from __future__ import annotations

from .plans import Limits

DEFAULT_OPTIONS = {"fps": None, "hq": False, "codec": "h264", "resolution": "hd"}
UPGRADE = "Upgrade to {plan} to use it."


def normalize(options: dict | None) -> dict:
    o = {**DEFAULT_OPTIONS, **{k: v for k, v in (options or {}).items() if k in DEFAULT_OPTIONS}}
    o["fps"] = int(o["fps"]) if o["fps"] else None
    o["hq"] = bool(o["hq"])
    o["codec"] = "hevc" if o["codec"] == "hevc" else "h264"
    o["resolution"] = "4k" if o["resolution"] == "4k" else "hd"
    return o


def option_error(options: dict, limits: Limits, duration: float) -> str | None:
    """Why this plan can't export this (shown to the user), or None. The dialog hides locked options too, but this
    is the rule."""
    o = normalize(options)
    if duration > limits.max_export_seconds + 0.5:
        mins = int(limits.max_export_seconds // 60)
        more = " Creator exports up to 30 min and Pro up to 60." if mins < 60 else ""
        return f"Your plan exports videos up to {mins} minutes. Make it shorter first.{more}"
    if o["fps"] and o["fps"] > limits.export_fps_max:
        return f"{o['fps']} fps exports are on Creator and Pro. " + UPGRADE.format(plan="Creator")
    if o["hq"] and not limits.export_hq:
        return "High quality exports are on Creator and Pro. " + UPGRADE.format(plan="Creator")
    if o["codec"] == "hevc" and not limits.export_hevc:
        return "HEVC exports are on Creator and Pro. " + UPGRADE.format(plan="Creator")
    if o["resolution"] == "4k" and not limits.export_4k:
        return "4K exports are on Pro. " + UPGRADE.format(plan="Pro")
    return None


def snap_fps(source_fps: float | None, cap: int) -> int:
    """The source's frame rate, kept as is up to `cap` (29.97 -> 30, 59.94 -> 60); above the cap it's halved when
    that stays smooth (50 -> 25 on a 30 fps plan, 120 -> 60), otherwise the cap."""
    src = round(source_fps or 0)
    if src < 20:  # unknown, stills or time-lapse: the usual rate
        return min(30, cap)
    if src <= cap:
        return src
    for div in (2, 4):
        if 24 <= src / div <= cap and src % div == 0:
            return src // div
    return cap


def resolve(preset: dict, options: dict | None, limits: Limits, source_fps: float | None,
            source_short: int | None) -> dict:
    """Render settings for one export: short side, fps, codec, hq. Re-checks the plan (an export queued on a paid
    plan that lapsed before it ran falls back to what the plan allows instead of failing)."""
    o = normalize(options)
    cap = limits.export_fps_max
    fps = min(o["fps"], cap) if o["fps"] else snap_fps(source_fps, cap)
    short = preset["short"]
    if o["resolution"] == "4k" and limits.export_4k and short >= 1080:
        # 4K from 4K footage; never upscaled past the footage (a 1440p source gives a 1440p master)
        short = max(1080, min(2160, (source_short or 1080) // 2 * 2))
    return {"short": short, "fps": fps, "codec": o["codec"] if limits.export_hevc else "h264",
            "hq": o["hq"] and limits.export_hq, "options": o}
