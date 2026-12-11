"""SEKT Advent: a holiday calendar inside the signed-in app. One door a day from 1 to 25 December.

Behind each door is a festive video idea (with a prompt that starts a project), an editing tip, or a few bonus AI
credits. The credits are a gift on the day only: a door opened late still shows its idea, but its credits have
"melted". The Christmas Eve door grows with every door opened on its day, so coming back daily pays off.

Cost guard (free-tier rule): every advent credit goes into the "free" bucket, so it runs on the free pool (Sonnet,
its own key and daily budget) and can never use up AI budget meant for paying users. The most one account can get
in a season is MAX_CREDITS. Accounts whose sign-up credits were refused for abuse (a reused inbox or a throwaway
address) get the ideas but no credits, and a daily cap limits how many credit gifts go out across all users.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from . import credits
from .config import settings
from .store import ADVENT_DAYS, USERS, db, now_iso

# (kind, title, body, credits, prompt). kind: credits | idea | tip | eve | christmas
DOORS: dict[int, tuple[str, str, str, int, str]] = {
    1: ("credits", "Two edits on us", "The calendar is open. Here are two AI edits to start the season.", 2, ""),
    2: ("idea", "Advent countdown reel", "One short clip a day, cut together on the 24th into a countdown to Christmas.", 0,
        "Make a countdown reel from these clips: one beat per clip, a big day number on each, upbeat festive music, 9:16."),
    3: ("tip", "Copy a style you love", "Found a holiday ad with the perfect pace? Use Copy a video's style in the editor and SEKT studies how it's cut.", 0, ""),
    4: ("idea", "Tree-decorating time-lapse", "Film the tree going up in short bursts. SEKT speeds up the slow parts and keeps the moments.", 0,
        "Turn this into a 30 second tree-decorating time-lapse: speed up the slow parts, keep the laughs at normal speed, warm cosy music."),
    5: ("tip", "Ask for the outline first", "For a talking video, SEKT shows a story outline before it cuts. Reword a beat and press Build it.", 0, ""),
    6: ("credits", "A small gift", "One more AI edit for your holiday videos.", 1, ""),
    7: ("idea", "Gift guide in 60 seconds", "Hold each gift up to the camera and say one line about it. SEKT cuts out the ums.", 0,
        "Make a 60 second gift guide: one gift per beat, remove fillers and pauses, add the gift's name as a title, captions on, 9:16."),
    8: ("tip", "Try two versions side by side", "Open Versions, pick two and compare them with the wipe line before you export.", 0, ""),
    9: ("idea", "Baking day", "Mixing, the oven door, the first bite. A short, warm recipe video.", 0,
        "Cut a 45 second baking video: steps in order, quick cuts on the mixing, slow down the first bite, step titles, cosy music."),
    10: ("credits", "Treat yourself", "One AI edit to spend on whatever you're making.", 1, ""),
    11: ("idea", "Lights tour", "Walk past the best lights in your street at night and let SEKT find the prettiest shots.", 0,
         "Make a 30 second night-time lights tour: pick the brightest, steadiest shots, slow gentle cuts, soft piano music."),
    12: ("tip", "Send it for review", "Share a private watch link from Exports. Family can watch without signing in.", 0, ""),
    13: ("credits", "Halfway there", "Two AI edits for getting this far.", 2, ""),
    14: ("idea", "Ugly jumper contest", "Everyone does a twirl. SEKT lines them up with a name title for each.", 0,
         "Edit an ugly-jumper contest: one person per beat with their name as a title, punchy cuts on the beat, funny music, end on the winner."),
    15: ("tip", "Teach SEKT your taste", "Correct the same thing twice and SEKT offers to remember it for every edit.", 0, ""),
    16: ("idea", "Year in review", "Your best clips of the year in under a minute.", 0,
         "Make a year-in-review video under 60 seconds: the strongest moments, a month title on each section, building music, end with Happy New Year."),
    17: ("credits", "A stocking filler", "One AI edit, tucked in your stocking.", 1, ""),
    18: ("idea", "Thank-you message", "A short video to say thank you to your customers or followers.", 0,
         "Cut a 30 second thank-you video: keep only the warmest lines, captions on, a soft festive track, a Happy Holidays title at the end."),
    19: ("tip", "Make it vertical in one line", "Type 'make it vertical' and SEKT reframes every shot for Reels and Shorts. That one is free.", 0, ""),
    20: ("credits", "Almost Christmas", "One more AI edit for the last-minute videos.", 1, ""),
    21: ("idea", "Shortest day, longest night", "A moody winter short: candles, windows, breath in the cold.", 0,
         "Make a calm 30 second winter mood video: slow cuts, keep the candle and window shots, gentle ambient music, no text."),
    22: ("tip", "Captions people read", "Ask for 'big captions, one word at a time' so people watching on mute still follow.", 0, ""),
    23: ("idea", "Wrapping fail compilation", "Tape everywhere, a cat in the box. Funniest moments only.", 0,
         "Make a wrapping-fails compilation: keep only the funniest moments, quick cuts, a comedy sound on each fail, under 45 seconds."),
    24: ("eve", "Christmas Eve", "The big one. It grew with every door you opened on its day.", 0, ""),
    25: ("christmas", "Merry Christmas", "From everyone at SEKT, merry Christmas. Here's one more edit for the family videos.", 2,
         "Make a Christmas Day highlight video from these clips: the best moments of the day, warm festive music, Merry Christmas title at the start."),
}
EVE_BASE, EVE_PER, EVE_EVERY, EVE_MAX = 3, 1, 4, 5  # 3 credits, +1 for every 4 doors opened on their day, at most +5
MAX_CREDITS = sum(d[3] for d in DOORS.values()) + EVE_BASE + EVE_MAX
REFUSED = ("inbox_already_used", "disposable_email")


def local_today(tz_minutes: int) -> date:
    """The user's own calendar date. The browser sends its UTC offset; it's clamped to real time zones."""
    tz_minutes = max(-720, min(840, int(tz_minutes)))
    return (datetime.now(timezone.utc) + timedelta(minutes=tz_minutes)).date()


def season(today: date) -> dict:
    """Which advent day it is for `today`. On the staging copy, November behaves like December so the calendar can
    be reviewed early."""
    year = today.year if today.month >= 11 else today.year - 1
    d = today
    if settings.staging and today.month == 11:
        d = date(today.year, 12, min(today.day, 25))
    if d.month == 12 and d.day <= 25:
        phase, day = "open", d.day
    elif d.month == 12 or (d.month == 1 and d.day <= 6):
        phase, day = "after", 26
    elif d.month == 11 and settings.holiday_from_day and d.day >= settings.holiday_from_day:
        phase, day = "before", 0
    else:
        phase, day = "off", 0
    to_go = (date(year, 12, 1) - today).days if phase == "before" else 0
    return {"year": year, "phase": phase, "day": day, "days_to_go": to_go, "theme": phase != "off"}


def _state(user: dict, year: int) -> dict:
    return ((user.get("advent") or {}).get(str(year))) or {"opened": {}}


def _tz(user: dict, tz_minutes: int) -> int:
    """The time zone the calendar runs on. It's fixed by the first door the person opens, so changing the computer's
    clock or time zone can't turn yesterday's door back into today's (and bring back credits that already melted)."""
    for st in (user.get("advent") or {}).values():
        if isinstance(st, dict) and st.get("tz") is not None:
            return int(st["tz"])
    return tz_minutes


def _reserve(key: str) -> bool:
    """Take one of today's credit gifts for this door, atomically, under the daily cap."""
    def take(d: dict | None) -> dict | None:
        n = (d or {}).get("given", 0)
        return None if n >= settings.advent_grants_per_day else {"given": n + 1, "updated_at": now_iso()}
    return db().transact_update(ADVENT_DAYS, key, take) is not None


def eligible(user: dict) -> bool:
    """Who gets the credit gifts (everyone gets the ideas and tips)."""
    c = user.get("credits") or {}
    return bool(user.get("email_verified")) and not user.get("suspended") and c.get("signup") not in REFUSED \
        and not credits.is_disposable(user.get("email", ""))


def eve_credits(opened: dict) -> int:
    on_time = sum(1 for k, v in opened.items() if int(k) < 24 and v.get("on_day"))
    return EVE_BASE + min(EVE_MAX, (on_time // EVE_EVERY) * EVE_PER)


def gift(day: int, opened: dict, rec: dict | None = None) -> dict:
    kind, title, body, n, prompt = DOORS[day]
    if kind == "eve":
        n = eve_credits(opened)
    out = {"kind": kind, "title": title, "body": body, "prompt": prompt or None, "credits": n}
    if rec is not None:
        out["credits_given"] = rec.get("credits", 0)
        out["on_day"] = bool(rec.get("on_day"))
        out["note"] = rec.get("note")
    return out


def view(user: dict, tz_minutes: int) -> dict:
    s = season(local_today(_tz(user, tz_minutes)))
    st = _state(user, s["year"])
    opened = st.get("opened") or {}
    doors = []
    for day in DOORS:
        rec = opened.get(str(day))
        if rec:
            state = "opened"
        elif s["phase"] == "open" and day == s["day"]:
            state = "today"
        elif (s["phase"] == "open" and day < s["day"]) or s["phase"] == "after":
            state = "late"
        else:
            state = "locked"
        door = {"day": day, "state": state}
        if rec:
            door["gift"] = gift(day, opened, rec)
        doors.append(door)
    on_time = sum(1 for k, v in opened.items() if v.get("on_day"))
    return {**s, "doors": doors, "opened": len(opened), "on_time": on_time, "eligible": eligible(user),
            "eve_credits": eve_credits(opened), "max_credits": MAX_CREDITS,
            "credits_won": sum(v.get("credits", 0) for v in opened.values())}


class DoorError(Exception):
    pass


def open_door(user: dict, day: int, tz_minutes: int) -> dict:
    tz_minutes = _tz(user, tz_minutes)
    s = season(local_today(tz_minutes))
    if day not in DOORS:
        raise DoorError("There's no door with that number.")
    if s["phase"] not in ("open", "after") or (s["phase"] == "open" and day > s["day"]):
        raise DoorError("No peeking! This door opens on its day.")
    year = s["year"]
    already = (_state(user, year).get("opened") or {}).get(str(day))
    if not already:
        on_day = s["phase"] == "open" and day == s["day"]
        kind, _, _, n, _ = DOORS[day]
        note = None
        if not on_day:
            n, note = 0, "late" if (kind in ("credits", "eve", "christmas")) else None
        elif kind == "eve":
            n = eve_credits(_state(user, year).get("opened") or {})
        if n and not eligible(user):
            n, note = 0, "not_eligible"
        if n and not _reserve(s_day(year, day)):
            n, note = 0, "sold_out"
        rec = {"at": now_iso(), "on_day": on_day, "credits": n, "note": note}
    first = False

    def put(u: dict | None) -> dict | None:
        nonlocal first
        first = False
        if u is None or already:
            return None
        adv = dict(u.get("advent") or {})
        st = dict(adv.get(str(year)) or {"opened": {}})
        opened = dict(st.get("opened") or {})
        if str(day) in opened:
            return None  # opened by a parallel request: nothing to write
        first = True
        opened[str(day)] = rec
        st["opened"] = opened
        st.setdefault("tz", tz_minutes)
        adv[str(year)] = st
        return {**u, "advent": adv}

    new = db().transact_update(USERS, user["id"], put)
    fresh = new or db().get(USERS, user["id"]) or user
    opened = _state(fresh, year).get("opened") or {}
    stored = opened.get(str(day)) or {}
    if stored.get("credits"):
        # paid from the stored record on every request; `once` means a retry after a failed grant pays exactly once
        credits.add(user["id"], stored["credits"], "free", "advent", once=f"advent-{year}-{day}", day=s_day(year, day), door=day)
    return {"door": {"day": day, "state": "opened", "gift": gift(day, opened, stored)}, "first": first}


def s_day(year: int, day: int) -> str:
    return f"{year}-12-{day:02d}"
