"""Lifecycle emails (prompt 04.3): a few useful nudges by email, never push. Sent through the same SMTP account as
the verification codes (Resend's free tier: 3,000 a month, 100 a day).

  ready    "Your video is ready"     an export finished and SEKT wasn't open (no request for a few minutes)
  finish   "Finish your first video" a day after sign-up, if nothing has been exported yet
  refill   "Your AI edits are back"  a paid plan's monthly allowance refilled
  unused   "AI edits waiting"        sign-up credits unused after 3 days; or a paid allowance mostly unused 3 days
                                     before it resets
  winback  "Pick up where you left"  once after 14 days away (at most every 60 days)

Every kind can be switched off in Settings (user field `email_off`, a list of kinds) and every email carries a
one-click unsubscribe link and List-Unsubscribe headers (RFC 8058) signed with the app secret. Each email is sent at
most once (an EMAIL_LOG document per uid:kind:key, claimed in a transaction), and at most
settings.lifecycle_daily_cap lifecycle emails go out a day, so the free tier also has room for verification codes.

The time-based kinds are sent by sweep(), which Cloud Scheduler calls every few hours (POST /internal/lifecycle on
the API, OIDC-checked). Queries are equality-only on day fields (signup_day, active_day, plan), so a sweep reads a
handful of documents, not every user.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

from . import mailer
from .config import settings
from .crypto import sign, verify
from .store import EMAIL_LOG, EXPORTS, PROJECTS, USERS, db, now_iso

log = logging.getLogger(__name__)

KINDS: dict[str, tuple[str, str]] = {
    "ready": ("Video ready", "When an export finishes while SEKT isn't open"),
    "finish": ("Finish your first video", "A day after you sign up, if you haven't exported yet"),
    "refill": ("AI edits refilled", "When your plan's monthly AI edits come back"),
    "unused": ("Unused AI edits", "When AI edits are about to go unused"),
    "winback": ("Pick up where you left off", "Once, after two weeks away"),
}
AWAY_SECONDS = 150  # no request for this long: the tab is closed (or asleep), so "your video is ready" is worth an email
SEEN_EVERY = 60  # how often a request refreshes last_seen_at (one write a minute at most while someone is active)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _day(d: datetime) -> str:
    return d.strftime("%Y-%m-%d")


# ---------------------------------------------------------------- activity (security.signed_in calls touch)

def touch(u: dict) -> None:
    """Remember that this person is here. Throttled to one write a minute."""
    now = _now()
    last = u.get("last_seen_at")
    try:
        if last and (now - datetime.fromisoformat(last)).total_seconds() < SEEN_EVERY:
            return
    except ValueError:
        pass
    fields = {"last_seen_at": now.isoformat(timespec="seconds"), "active_day": _day(now)}
    try:
        db().update(USERS, u["id"], fields)
        u.update(fields)
    except Exception:  # noqa: BLE001 - never fail a request over this
        log.exception("touch failed for %s", u.get("id"))


def away(u: dict) -> bool:
    last = u.get("last_seen_at")
    if not last:
        return True
    try:
        return (_now() - datetime.fromisoformat(last)).total_seconds() >= AWAY_SECONDS
    except ValueError:
        return True


# ---------------------------------------------------------------- preferences and unsubscribe

def prefs(u: dict) -> dict[str, bool]:
    off = set(u.get("email_off") or [])
    return {k: k not in off for k in KINDS}


def prefs_out(u: dict) -> list[dict]:
    on = prefs(u)
    return [{"id": k, "label": label, "about": about, "on": on[k]} for k, (label, about) in KINDS.items()]


def set_prefs(uid: str, changes: dict[str, bool]) -> list[str]:
    """Apply {kind: on}; unknown kinds are ignored. Returns the kinds now switched off."""
    out: list[str] = []

    def upd(d: dict | None) -> dict | None:
        if d is None:
            return None
        off = set(d.get("email_off") or [])
        for k, on in changes.items():
            if k in KINDS:
                (off.discard if on else off.add)(k)
        out[:] = sorted(off)
        return {**d, "email_off": out[:]}

    db().transact_update(USERS, uid, upd)
    return out


def unsubscribe_token(uid: str, kind: str) -> str:
    return sign("unsubscribe", uid, kind)


def unsubscribe_query(uid: str, kind: str) -> str:
    return urlencode({"u": uid, "k": kind, "s": unsubscribe_token(uid, kind)})


def unsubscribe(uid: str, kind: str, sig: str) -> bool:
    """One-click unsubscribe from one kind ("all": every lifecycle email). False when the link is bad."""
    if kind not in KINDS and kind != "all":
        return False
    if not verify(sig, "unsubscribe", uid, kind) or not db().get(USERS, uid):
        return False
    set_prefs(uid, {k: False for k in (KINDS if kind == "all" else [kind])})
    log.info("unsubscribed uid=%s kind=%s", uid, kind)
    return True


# ---------------------------------------------------------------- sending

def sent_today() -> int:
    return len(db().query(EMAIL_LOG, day=_day(_now())))


def may_email(u: dict | None, kind: str) -> bool:
    if not u or not u.get("email") or not u.get("email_verified") or u.get("suspended"):
        return False
    if not (u.get("consent") or {}).get("terms_version"):
        return False  # never finished signing up
    return prefs(u).get(kind, False)


def send(u: dict, kind: str, key: str, subject: str, heading: str, paragraphs: list[str],
         button: tuple[str, str]) -> bool:
    """Send one lifecycle email at most once (per uid, kind and key), inside the daily cap. Never raises."""
    if settings.mail not in ("smtp", "log") or not may_email(u, kind):
        return False
    if sent_today() >= settings.lifecycle_daily_cap:
        log.warning("lifecycle email cap reached (%s today); skipped %s", settings.lifecycle_daily_cap, kind)
        return False
    doc_id = f"{u['id']}:{kind}:{key}"
    won = False

    def claim(d: dict | None) -> dict | None:
        nonlocal won
        won = d is None
        return {"uid": u["id"], "kind": kind, "key": key, "day": _day(_now()), "created_at": now_iso()} if won else None

    db().transact_update(EMAIL_LOG, doc_id, claim)
    if not won:
        return False
    q = unsubscribe_query(u["id"], kind)
    page = f"{settings.site_url}/unsubscribe?{q}"
    one_click = f"{settings.public_api}/api/email/unsubscribe?{q}"
    label = KINDS[kind][0]
    footer = (f'You get this because you have a SEKT account. <a href="{page}" style="color:{mailer.ACCENT};'
              f'text-decoration:none">Stop “{label}” emails</a> or change them in Settings.')
    html = mailer.layout(heading, paragraphs, button, footer)
    text = "\n\n".join([heading, *paragraphs, f"{button[0]}: {button[1]}",
                        f"Stop these emails: {page}", "SEKT - sektvideo.com"])
    try:
        mailer.send(u["email"], subject, text, html, headers={
            "List-Unsubscribe": f"<{one_click}>", "List-Unsubscribe-Post": "List-Unsubscribe=One-Click"})
    except Exception:  # noqa: BLE001 - a missed nudge must never fail the job or request that triggered it
        log.exception("lifecycle email %s failed for %s", kind, u["id"])
        db().delete(EMAIL_LOG, doc_id)  # may be tried again later
        return False
    log.info("lifecycle_email kind=%s uid=%s", kind, u["id"])
    return True


def _link(path: str) -> str:
    return f"{settings.site_url}{path}"


# ---------------------------------------------------------------- event emails

def video_ready(uid: str, project_id: str, export_id: str, label: str) -> bool:
    """From the export job: only when the person isn't looking at SEKT (otherwise they've already seen it)."""
    u = db().get(USERS, uid)
    if not u or not away(u):
        return False
    p = db().get(PROJECTS, project_id) or {}
    name = p.get("name") or "Your video"
    return send(u, "ready", export_id, f"Your video is ready: {name}", "Your video is ready",
                [f"{name} has finished exporting ({label}).", "Open SEKT to download it or share it."],
                ("Open your video", _link(f"/p/{project_id}")))


def credits_refilled(uid: str, allowance: int, period: str) -> bool:
    """From credits.balance when a paid plan's monthly allowance comes back (not the first one of a plan)."""
    u = db().get(USERS, uid)
    if not u:
        return False
    return send(u, "refill", period, f"Your {allowance} AI edits are back", f"{allowance} fresh AI edits",
                ["Your plan's AI edits for this month are in your wallet. Instant edits and styles stay free.",
                 "Got footage waiting? Describe the video and SEKT will cut it."],
                ("Make a video", _link("/dashboard")))


# ---------------------------------------------------------------- the sweep (Cloud Scheduler)

def _created(u: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(u["created_at"])
    except (KeyError, TypeError, ValueError):
        return None


def _finish(now: datetime) -> int:
    n = 0
    for d in (1, 2):
        for u in db().query(USERS, signup_day=_day(now - timedelta(days=d))):
            c = _created(u)
            if not c or now - c < timedelta(hours=24) or now - c > timedelta(hours=72):
                continue
            if db().query(EXPORTS, uid=u["id"], status="done"):
                continue
            projects = [p for p in db().query(PROJECTS, uid=u["id"]) if p.get("current_version")]
            if projects:
                p = max(projects, key=lambda p: p.get("updated_at") or "")
                paras = [f"You started “{p['name']}”. It's one click from done: open it, check the cut and press "
                         "Export."]
                button = ("Finish your video", _link(f"/p/{p['id']}"))
            else:
                paras = ["Your first video is a minute away. Drop in a few clips (or try SEKT's sample footage), say "
                         "what you want, and SEKT makes the first cut."]
                button = ("Make your first video", _link("/dashboard"))
            n += send(u, "finish", "once", "Finish your first video", "Finish your first video",
                      paras + ["Instant edits, styles and captions are free on every plan."], button)
    return n


def _unused(now: datetime) -> int:
    from . import credits  # noqa: PLC0415 - credits imports this module
    from .plans import plan_for  # noqa: PLC0415

    n = 0
    for d in (3, 4):  # sign-up credits sitting unused
        for u in db().query(USERS, signup_day=_day(now - timedelta(days=d))):
            free = int((u.get("credits") or {}).get("free") or 0)
            if free < settings.signup_credits or plan_for(u).id != "free":
                continue
            n += send(u, "unused", "signup", f"You have {free} free AI edits waiting", f"{free} free AI edits waiting",
                      [f"Your {free} free AI edits haven't been used yet. Describe the video you want and SEKT cuts "
                       "it: shot choice, order, captions and music on the beat.",
                       "No footage handy? Try it with SEKT's sample clips in one tap."],
                      ("Try an AI edit", _link("/dashboard")))
    for plan_id in ("creator", "pro"):  # a paid allowance about to reset mostly unused
        for u in db().query(USERS, plan=plan_id):
            plan = plan_for(u)
            if plan.id == "free":
                continue
            c = u.get("credits") or {}
            allowance = plan.limits.ai_credits_per_month
            try:
                refilled = datetime.fromisoformat(c.get("plan_refilled_at") or "")
            except ValueError:
                continue
            resets = credits.next_refill(refilled)
            left = int(c.get("plan") or 0)
            if not allowance or left < allowance / 2 or not timedelta(0) < resets - now <= timedelta(days=3):
                continue
            n += send(u, "unused", refilled.strftime("%Y-%m"), f"{left} AI edits reset on {resets:%-d %B}",
                      f"{left} AI edits left this month",
                      [f"Your plan's AI edits refill on {resets:%-d %B}, and unused ones don't roll over.",
                       "Recut an old video for another platform, or make something new while they're here."],
                      ("Use them", _link("/dashboard")))
    return n


def _winback(now: datetime) -> int:
    n = 0
    for d in (14, 15):
        day = _day(now - timedelta(days=d))
        for u in db().query(USERS, active_day=day):
            last = u.get("winback_at") or ""
            if last and last > (now - timedelta(days=60)).isoformat():
                continue
            if send(u, "winback", day, "Your next video is waiting", "Pick up where you left off",
                    ["It's been two weeks. SEKT's instant edits, styles and recuts for other platforms are free, "
                     "so your old projects are one click from a new post.",
                     "Open a project and try “Recut for 9:16”, or start a new one in the style you used last."],
                    ("Open SEKT", _link("/dashboard"))):
                db().update(USERS, u["id"], {"winback_at": now.isoformat(timespec="seconds")})
                n += 1
    return n


def _refills() -> int:
    """Refill paid allowances that are due, so "your AI edits are back" doesn't wait for a visit."""
    from . import credits  # noqa: PLC0415

    n = 0
    for plan_id in ("creator", "pro"):
        for u in db().query(USERS, plan=plan_id):
            try:
                credits.balance(u, grant=False)
                n += 1
            except Exception:  # noqa: BLE001
                log.exception("refill in sweep failed for %s", u.get("id"))
    return n


def sweep(now: datetime | None = None) -> dict:
    now = now or _now()
    from .api.tools import sweep_old_runs
    out = {"tool_runs_swept": sweep_old_runs(), "refills_checked": _refills(), "finish": _finish(now), "unused": _unused(now), "winback": _winback(now),
           "sent_today": sent_today(), "cap": settings.lifecycle_daily_cap}
    log.info("lifecycle sweep %s", out)
    return out
