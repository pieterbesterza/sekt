"""Taste memory: short editing rules a user saved ("Keep captions small and low"), sent to the AI with every edit.

The app offers "Remember this?" when the user corrects or undoes the same kind of AI choice twice. Rules live in
users.settings.taste. Free keeps up to FREE_RULES; Creator and Pro are unlimited (MAX_RULES is only a sanity cap).
Both limits hold on the server: when a rule is saved and when rules are sent to the AI."""
from __future__ import annotations

from typing import Any

from .ai import guard
from .plan.schema import EditPlan
from .plans import plan_for
from .store import USERS, db, new_id, now_iso

RULE_CHARS = 140
MAX_RULES = 50
OFFER_AFTER = 2  # the same kind of correction this many times -> offer to remember it

KINDS = {"captions": "Captions", "music": "Music", "color": "Colour", "text": "On-screen text", "pace": "Pacing",
         "transitions": "Transitions", "framing": "Framing", "graphics": "Graphics", "sfx": "Sound effects",
         "audio": "Audio", "voiceover": "Voiceover"}


class TasteLimit(Exception):
    pass


def rule_cap(user: dict) -> int | None:
    """None: unlimited."""
    return plan_for(user).limits.taste_rules


def rules(user: dict) -> list[dict]:
    return list(((user.get("settings") or {}).get("taste")) or [])


def for_planner(user: dict) -> list[str]:
    """What the AI sees: the rules this plan allows, oldest first (a lapsed plan keeps its first rules working)."""
    cap = rule_cap(user)
    keep = rules(user)[:cap if cap is not None else MAX_RULES]
    return [r["text"] for r in keep if r.get("text")]


def clean_rule(text: Any) -> str:
    t = guard.clean(text, RULE_CHARS).strip()
    if not t:
        raise ValueError("Write the rule in a few words.")
    return t


def add(user: dict, text: str, kind: str | None = None) -> dict:
    """Save a rule. Raises TasteLimit when the plan's limit is reached (checked inside the transaction)."""
    rule = {"id": new_id()[:12], "text": clean_rule(text), "kind": kind if kind in KINDS else None,
            "created_at": now_iso()}
    cap = rule_cap(user)

    def put(u: dict | None) -> dict | None:
        if u is None:
            raise TasteLimit("account not found")
        s = dict(u.get("settings") or {})
        have = list(s.get("taste") or [])
        if len(have) >= (cap if cap is not None else MAX_RULES):
            raise TasteLimit(f"Free keeps up to {cap} preferences. Upgrade to Creator for unlimited, or delete one."
                             if cap is not None else f"You can keep up to {MAX_RULES} preferences.")
        if any(r.get("text", "").lower() == rule["text"].lower() for r in have):
            return None  # already saved: nothing to write
        s["taste"] = have + [rule]
        if rule["kind"]:  # remembered: stop counting this kind
            s["taste_signals"] = {k: v for k, v in (s.get("taste_signals") or {}).items() if k != rule["kind"]}
        return {**u, "settings": s}

    new = db().transact_update(USERS, user["id"], put)
    if new is not None:
        user["settings"] = new["settings"]
    return rule


def edit(user: dict, rid: str, text: str) -> dict:
    s = dict(user.get("settings") or {})
    have = list(s.get("taste") or [])
    for r in have:
        if r.get("id") == rid:
            r["text"] = clean_rule(text)
            s["taste"] = have
            db().update(USERS, user["id"], {"settings": s})
            user["settings"] = s
            return r
    raise KeyError(rid)


def remove(user: dict, rid: str) -> None:
    s = dict(user.get("settings") or {})
    have = list(s.get("taste") or [])
    left = [r for r in have if r.get("id") != rid]
    if len(left) == len(have):
        raise KeyError(rid)
    s["taste"] = left
    db().update(USERS, user["id"], {"settings": s})
    user["settings"] = s


def dismiss(user: dict, kind: str) -> None:
    """'Not now': don't offer this kind again."""
    if kind not in KINDS:
        return
    s = dict(user.get("settings") or {})
    s["taste_dismissed"] = sorted(set(s.get("taste_dismissed") or []) | {kind})
    s["taste_signals"] = {k: v for k, v in (s.get("taste_signals") or {}).items() if k != kind}
    db().update(USERS, user["id"], {"settings": s})
    user["settings"] = s


# ---------------------------------------------------------------- noticing corrections

def _dump(items: list) -> list:
    return [x.model_dump(exclude={"id", "anchor"}) if hasattr(x, "model_dump") else x for x in items]


def kinds_changed(a: EditPlan, b: EditPlan) -> set[str]:
    """Which kinds of thing differ between two edits."""
    out = set()
    if a.captions != b.captions:
        out.add("captions")
    if a.music != b.music:
        out.add("music")
    if a.color != b.color or [s.look for s in a.segments] != [s.look for s in b.segments]:
        out.add("color")
    if _dump(a.texts) != _dump(b.texts):
        out.add("text")
    if [(s.asset_id, round(s.start, 2), round(s.end, 2), s.speed) for s in a.segments] != \
            [(s.asset_id, round(s.start, 2), round(s.end, 2), s.speed) for s in b.segments] or \
            a.target_duration != b.target_duration:
        out.add("pace")
    if a.transition != b.transition or [s.transition_in for s in a.segments] != [s.transition_in for s in b.segments]:
        out.add("transitions")
    if a.reframe != b.reframe or a.punch_in != b.punch_in or a.finish != b.finish:
        out.add("framing")
    if _dump(a.elements) != _dump(b.elements) or _dump(a.overlays) != _dump(b.overlays):
        out.add("graphics")
    if _dump(a.sfx) != _dump(b.sfx):
        out.add("sfx")
    if a.audio != b.audio or a.cleanup != b.cleanup:
        out.add("audio")
    if _dump(a.voiceover) != _dump(b.voiceover):
        out.add("voiceover")
    return out


def corrected(ai_before: EditPlan, ai_after: EditPlan, now: EditPlan) -> set[str]:
    """The user changed again what the AI had just changed: a correction of the AI's choice."""
    return kinds_changed(ai_before, ai_after) & kinds_changed(ai_after, now)


def undone(ai_before: EditPlan, ai_after: EditPlan) -> set[str]:
    """An undo of a targeted AI edit (one or two kinds of change). Undoing a whole first cut says nothing specific."""
    k = kinds_changed(ai_before, ai_after)
    return k if 0 < len(k) <= 2 else set()


def notice(user: dict, kinds: set[str]) -> str | None:
    """Count corrections per kind. Returns the kind to offer "Remember this?" for, if one just reached OFFER_AFTER and
    the user has no rule of that kind, hasn't said "not now" to it, and has room for another rule."""
    if not kinds:
        return None
    hit: dict = {}

    def bump(u: dict | None) -> dict | None:
        if u is None:
            return None
        s = dict(u.get("settings") or {})
        have = {r.get("kind") for r in (s.get("taste") or [])}
        skip = set(s.get("taste_dismissed") or []) | have
        sig = dict(s.get("taste_signals") or {})
        for k in sorted(kinds - skip):
            sig[k] = int(sig.get(k, 0)) + 1
            if sig[k] >= OFFER_AFTER and "kind" not in hit:
                hit["kind"] = k
                sig[k] = 0
        s["taste_signals"] = sig
        return {**u, "settings": s}

    new = db().transact_update(USERS, user["id"], bump)
    if new is not None:
        user["settings"] = new["settings"]
    k = hit.get("kind")
    if k is None:
        return None
    cap = rule_cap(user)
    if cap is not None and len(rules(user)) >= cap:
        return None  # no room: don't offer what can't be saved
    return k


def offer(kind: str, proposal: str | None, words: str) -> dict:
    """The "Remember this?" card: the AI's proposed rule if it gave one, else the user's own words for that kind."""
    text = guard.clean(proposal, RULE_CHARS) if proposal else ""
    if not text:
        text = guard.clean(f"{KINDS[kind]}: {words}", RULE_CHARS)
    return {"kind": kind, "label": KINDS[kind], "text": text}
