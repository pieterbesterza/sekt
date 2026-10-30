"""Rule-based fast path: simple, unambiguous commands work instantly and offline.

A message is handled here only if *every* clause matches a rule; otherwise the LLM planner takes it.
"""
from __future__ import annotations

import re

from .types import PlannerResult

NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}
COLORS = {"yellow": "#FFE14D", "white": "#FFFFFF", "red": "#FF4D4D", "green": "#4DFF88", "blue": "#4DA6FF",
          "pink": "#FF6FD8", "orange": "#FF9F1C", "purple": "#B57BFF", "black": "#111111", "cyan": "#3DF5FF"}
PRESETS = {"youtube shorts": "shorts", "shorts": "shorts", "short": "shorts", "tiktok": "tiktok",
           "tik tok": "tiktok", "reels": "reels", "instagram reels": "reels", "instagram": "reels",
           "youtube": "youtube", "square": "square", "portrait": "portrait"}


def parse_time(s: str) -> float | None:
    s = s.strip().lower().rstrip("s").strip()
    m = re.fullmatch(r"(?:(\d+):)?(\d+(?:\.\d+)?)", s)
    if not m:
        return None
    return int(m.group(1) or 0) * 60 + float(m.group(2))


def _num(tok: str) -> int | None:
    tok = tok.lower()
    if tok.isdigit():
        return int(tok)
    return NUM_WORDS.get(tok)


def split_clauses(msg: str) -> list[str]:
    """Top-level split on commas, semicolons and 'then'. 'and' is only split later, as a last resort."""
    msg = msg.strip().rstrip(".!")
    parts = re.split(r"\s*(?:,|;|\band then\b|\bthen\b)\s*", msg, flags=re.I)
    return [p.strip() for p in parts if p and p.strip()]


def _part(p: str, res: PlannerResult) -> bool:
    if _clause(p, res):
        return True
    subs = [x for x in re.split(r"\s+(?:and|also|plus)\s+", p, flags=re.I) if x.strip()]
    return len(subs) > 1 and all(_clause(x, res) for x in subs)


def _clause(c: str, res: PlannerResult) -> bool:
    lc = c.lower().strip()
    lc = re.sub(r"^(please|can you|could you|now|ok|okay)\s+", "", lc).strip()
    lc = re.sub(r"\s+please$", "", lc)

    last = res.ops[-1] if res.ops else None
    if last and last.get("op") == "captions" and last.get("enabled") is not False:
        m = re.fullmatch(r"(?:make them |in )?(?:(big|bigger|large|larger|huge|small|smaller)(?: and )?)?(?:in )?(\w+)?",
                         lc)
        if m and (m.group(1) or m.group(2)) and (not m.group(2) or m.group(2) in COLORS):
            if m.group(1):
                last["size"] = "xl" if m.group(1) == "huge" else "s" if m.group(1).startswith("small") else "l"
            if m.group(2):
                last["highlight" if m.group(2) != "white" else "color"] = COLORS[m.group(2)]
            return True
    if re.fullmatch(r"(make it )?(a bit |much |a lot )?(shorter|longer)", lc):
        res.ops.append({"op": "_relative_length"})
        return True

    if re.fullmatch(r"(undo( that| it| the last (change|edit))?|go back( one)?|revert( that)?)", lc):
        res.action = {"type": "undo"}
        return True
    if re.fullmatch(r"redo( that| it)?", lc):
        res.action = {"type": "redo"}
        return True
    m = re.fullmatch(r"(?:go back to|revert to|restore|use|switch to) (?:version |v)(\d+)", lc)
    if m:
        res.action = {"type": "revert", "version": int(m.group(1))}
        return True
    m = re.fullmatch(r"export(?: it)?(?: (?:for|to|as))?(?: an?)? ?(.*?)(?: video)?", lc)
    if m:
        target = m.group(1).strip()
        preset = next((v for k, v in PRESETS.items() if target == k or target.startswith(k + " ")), None)
        if not target:
            preset = "youtube"
        if re.search(r"1080p?$", target):
            preset = "youtube"
        if preset:
            res.action = {"type": "export", "preset": preset}
            return True
        return False

    aspect = None
    if re.fullmatch(r"(make it |go |switch to |change to )?(vertical|portrait mode|9:16|tall)( video)?", lc):
        aspect = "9:16"
    elif re.fullmatch(r"(make it |go |switch to |change to )?(horizontal|landscape|widescreen|16:9)( video)?", lc):
        aspect = "16:9"
    elif re.fullmatch(r"(make it |go |switch to |change to )?(square|1:1)( video)?", lc):
        aspect = "1:1"
    elif re.fullmatch(r"(make it |go |switch to )?4:5", lc):
        aspect = "4:5"
    if aspect:
        res.ops.append({"op": "reframe", "aspect": aspect, "mode": "subject"})
        return True

    if re.fullmatch(r"(remove|turn off|hide|no|drop|delete) (the )?(captions|subtitles|subs)", lc):
        res.ops.append({"op": "captions", "enabled": False})
        return True
    m = re.fullmatch(r"(?:add|turn on|show|put|with|i want)? ?(?:some )?(?:(big|bigger|huge|large|small|smaller)\s+)?"
                     r"(?:(\w+)\s+)?(?:captions|subtitles|subs)(?:,? (?:big|bigger|large)?\s*(?:and )?(\w+)?)?", lc)
    if m and (lc.startswith(("add", "turn on", "show", "put", "with", "i want", "captions", "subtitles", "big",
                             "small", "large", "huge")) or m.group(2) in COLORS):
        op: dict = {"op": "captions", "enabled": True}
        size = m.group(1)
        color = m.group(2) if m.group(2) in COLORS else (m.group(3) if m.group(3) in COLORS else None)
        if m.group(2) and m.group(2) not in COLORS and m.group(2) not in ("the", "some", "auto", "automatic"):
            return False
        if size:
            op["size"] = "xl" if size == "huge" else "l" if size in ("big", "bigger", "large") else "s"
        if color:
            op["highlight" if color != "white" else "color"] = COLORS[color]
        res.ops.append(op)
        return True
    m = re.fullmatch(r"(?:make )?(?:the )?captions? (?:(?:in )?(\w+)|bigger|smaller|larger)", lc)
    if m:
        op = {"op": "captions"}
        if "bigger" in lc or "larger" in lc:
            op["size"] = "l"
        elif "smaller" in lc:
            op["size"] = "s"
        elif m.group(1) in COLORS:
            op["highlight"] = COLORS[m.group(1)]
        else:
            return False
        res.ops.append(op)
        return True

    color_rules = [
        (r"(make it |a bit |slightly |more )*(warmer|warm)( colou?rs?| tones?| look)?", {"preset": "warm"}),
        (r"(make it |a bit |slightly |more )*(cooler|cool|colder)( colou?rs?| tones?| look)?", {"preset": "cool"}),
        (r"(make it )?(black and white|b&w|b/w|monochrome|grayscale|greyscale)", {"preset": "bw"}),
        (r"(make it |a )?(film look|filmic|cinematic colou?rs?)", {"preset": "film"}),
        (r"(make it |a |give it a )?(vintage|retro|faded|old film|old school)( look| colou?rs?| feel)?",
         {"preset": "vintage"}),
        (r"(make it |a |give it a )?(teal and orange|teal & orange|orange and teal|blockbuster|hollywood|movie)"
         r"( look| colou?rs?| grade)?", {"preset": "teal_orange"}),
        (r"(make it )?(more )?(vibrant|more vivid|vivid|colou?rful|more colou?rful)( colou?rs?)?", {"preset": "vibrant"}),
        (r"(make it )?(more )?(punchy|punchier)( colou?rs?)?", {"preset": "punchy"}),
        (r"(make it )?(golden( hour)?)( look)?", {"preset": "golden"}),
        (r"(make it )?(moody|dark and moody)( look)?", {"preset": "moody"}),
        (r"(reset|remove|no) (the )?(colou?r|grade|grading|filter)( grade| grading)?|original colou?rs?",
         {"preset": "none"}),
    ]
    for pat, op in color_rules:
        if re.fullmatch(pat, lc):
            res.ops.append({"op": "color", **op})
            return True
    if _clause_extra(c, lc, res):
        return True
    if re.fullmatch(r"(make it )?(a bit |slightly |much )?(brighter|lighter)", lc):
        res.ops.append({"op": "color", "brightness": 0.08, "relative": True})
        return True
    if re.fullmatch(r"(make it )?(a bit |slightly |much )?darker", lc):
        res.ops.append({"op": "color", "brightness": -0.08, "relative": True})
        return True
    if re.fullmatch(r"(more|add|increase( the)?) contrast", lc):
        res.ops.append({"op": "color", "contrast": 1.12, "relative": True})
        return True

    if re.fullmatch(r"(remove|cut|delete|get rid of|take out) (all )?(the )?(ums?|uhs?|ums and uhs|filler( words)?|"
                    r"fillers|ums and ahs)( and (the )?(long )?(pauses|silences?|gaps))?", lc):
        res.ops.append({"op": "remove_fillers"})
        if "pause" in lc or "silenc" in lc or "gap" in lc:
            res.ops.append({"op": "remove_silences"})
        return True
    if re.fullmatch(r"(remove|cut|delete|get rid of|tighten|trim)( all)?( the)? (long |dead )?(pauses|silences?|gaps|"
                    r"dead air)", lc):
        res.ops.append({"op": "remove_silences"})
        return True
    if re.fullmatch(r"(make it )?(less shaky|stabili[sz]e( it| the (video|footage))?|steady( it)?|smooth out the shake)",
                    lc):
        res.ops.append({"op": "stabilize", "enabled": True})
        return True
    if re.fullmatch(r"(add |use )?(punch[- ]?ins?|zoom cuts)( on( the)?( jump)? cuts)?|(punch|zoom) in on( the| every)?"
                    r"( jump)? cuts?", lc):
        res.ops.append({"op": "punch_in", "enabled": True})
        return True
    if re.fullmatch(r"(remove|no|turn off|stop)( the)? (punch[- ]?ins?|zoom cuts)", lc):
        res.ops.append({"op": "punch_in", "enabled": False})
        return True
    if re.fullmatch(r"(use |add |smooth |with )?(smooth )?(cross ?fades?|dissolves?)( between( the)? clips)?"
                    r"|smooth transitions", lc):
        res.ops.append({"op": "transition", "type": "crossfade", "duration": 0.5})
        return True
    if re.fullmatch(r"(no transitions|hard cuts|just cuts|straight cuts|remove (the )?transitions)", lc):
        res.ops.append({"op": "transition", "type": "cut"})
        return True
    if re.fullmatch(r"(no|remove( the)?|turn off( the)?|kill( the)?) music", lc):
        res.ops.append({"op": "music", "track": "none"})
        return True
    if re.fullmatch(r"(normali[sz]e|even out|level)( the)? (audio|sound|volume)|make the (audio|sound) even", lc):
        res.ops.append({"op": "audio", "normalize": True})
        return True
    if re.fullmatch(r"(remove|reduce|clean up|get rid of)( the)? (background )?(hiss|noise|background noise|hum)", lc):
        res.ops.append({"op": "audio", "denoise": True})
        return True

    m = re.fullmatch(r"(?:cut|remove|delete) (?:from )?([\d:.]+s?) (?:to|-|until|through) ([\d:.]+s?)", lc)
    if m:
        a, b = parse_time(m.group(1)), parse_time(m.group(2))
        if a is not None and b is not None and b > a:
            res.ops.append({"op": "cut_range", "start": a, "end": b})
            return True
    m = re.fullmatch(r"(?:make it )?(?:exactly |about |around |under |less than |max(?:imum)? )?(\d+(?:\.\d+)?)"
                     r" ?(?:s|sec|secs|seconds?)(?: long)?", lc) or \
        re.fullmatch(r"(?:make it |cut it (?:down )?to |trim (?:it )?to )(?:exactly |about |under )?(\d+(?:\.\d+)?)"
                     r" ?(?:s|sec|secs|seconds?)(?: long)?", lc) or \
        re.fullmatch(r"(?:shorter|longer),? (?:make it |to )?(?:exactly |about |under )?(\d+(?:\.\d+)?) ?"
                     r"(?:s|sec|secs|seconds?)", lc)
    if m:
        secs = float(m.group(1))
        if re.search(r"under|less than|max", lc):
            secs = max(2.0, secs - 1.0)
        res.ops.append({"op": "length", "seconds": secs})
        return True
    m = re.fullmatch(r"swap (?:clips? )?(\w+) (?:and|with) (?:clip )?(\w+)", lc)
    if m and _num(m.group(1)) and _num(m.group(2)):
        res.ops.append({"op": "swap", "a": _num(m.group(1)), "b": _num(m.group(2))})
        return True
    m = re.fullmatch(r"(?:delete|remove|drop|cut) (?:the )?(?:clip (\w+)|(\w+) clip)", lc)
    if m:
        n = _num(m.group(1) or m.group(2) or "")
        if n:
            res.ops.append({"op": "delete", "segments": [n if n > 0 else "LAST"]})
            return True
    if re.fullmatch(r"mute( it| everything| the (audio|sound|video))?", lc):
        res.ops.append({"op": "audio", "mute": True})
        return True
    return False


def try_rules(message: str, n_segments: int) -> PlannerResult | None:
    res = PlannerResult(reply="", source="rules")
    if not _clause(message.strip().rstrip(".!"), res):
        res = PlannerResult(reply="", source="rules")
        clauses = split_clauses(message)
        if not clauses or len(clauses) > 6:
            return None
        for c in clauses:
            if not _part(c, res):
                return None
    # "shorter" alone needs judgment (the LLM); "shorter, 30 seconds" is just a length
    if any(o["op"] == "_relative_length" for o in res.ops):
        if not any(o["op"] == "length" for o in res.ops):
            return None
        res.ops = [o for o in res.ops if o["op"] != "_relative_length"]
    for op in res.ops:  # resolve "last"
        if op.get("op") == "delete":
            op["segments"] = [n_segments if s == "LAST" else s for s in op["segments"]]
        if op.get("op") == "swap":
            for k in ("a", "b"):
                if op[k] == -1:
                    op[k] = n_segments
    if res.action and res.ops:
        # e.g. "add captions and export for tiktok": apply the edits, then export
        res.action["after_ops"] = True
    return res


def _quoted(c: str, pattern: str) -> str | None:
    """Text in quotes after `pattern` in the ORIGINAL clause (titles keep their capitals)."""
    m = re.fullmatch(pattern + r"\s*[\"“'‘](.+?)[\"”'’]\s*", c.strip(), flags=re.I)
    return m.group(1).strip() if m else None


def _clause_extra(c: str, lc: str, res: PlannerResult) -> bool:
    """Instant edits added in the editing upgrade: captions position and pop style, music level, speed, titles,
    transitions, the hook and the brand watermark."""
    m = re.fullmatch(r"(?:move |put |place )?(?:the )?(?:captions|subtitles|subs) (?:at |to |on |in )?(?:the )?"
                     r"(top|middle|centre|center|bottom)(?: of the (?:screen|video|frame))?", lc)
    if m:
        pos = {"centre": "middle", "center": "middle"}.get(m.group(1), m.group(1))
        res.ops.append({"op": "captions", "enabled": True, "position": pos})
        return True
    if re.fullmatch(r"(?:use |add |switch to |make (?:them|the captions) )?(?:pop|tiktok|animated|bouncy|popping)"
                    r"(?: style)?(?: captions| subtitles| subs)?", lc):
        res.ops.append({"op": "captions", "enabled": True, "style": "pop"})
        return True
    if re.fullmatch(r"(?:make the |turn (?:up|the) )?music (?:a bit |much )?(?:louder|up)|(?:louder|turn up the) music", lc):
        res.ops.append({"op": "music", "volume": 0.65})
        return True
    if re.fullmatch(r"(?:make the |turn (?:down|the) )?music (?:a bit |much )?(?:quieter|softer|lower|down)"
                    r"|(?:quieter|softer|lower|turn down the) music", lc):
        res.ops.append({"op": "music", "volume": 0.15})
        return True
    m = re.fullmatch(r"add (?:some |a |an )?(upbeat|happy|energetic|chill|calm|relaxed|cinematic|epic|emotional|lofi)?"
                     r" ?(?:background )?(?:music|track|song|soundtrack)", lc)
    if m:
        res.ops.append({"op": "music", "mood": m.group(1) or "upbeat"})
        return True
    if re.fullmatch(r"(?:speed (?:it|this|everything) up|make it faster|faster|speed up|1\.5x(?: speed)?)", lc):
        res.ops.append({"op": "speed", "factor": 1.25})
        return True
    if re.fullmatch(r"(?:2x|double)(?: speed)?|twice as fast", lc):
        res.ops.append({"op": "speed", "factor": 2.0})
        return True
    if re.fullmatch(r"(?:slow (?:it|this|everything) down|make it slower|slower|slow down)", lc):
        res.ops.append({"op": "speed", "factor": 0.8})
        return True
    if re.fullmatch(r"(?:make it |in )?slow ?mo(?:tion)?", lc):
        res.ops.append({"op": "speed", "factor": 0.5})
        return True
    if re.fullmatch(r"(?:normal|original|regular) speed|reset (?:the )?speed", lc):
        res.ops.append({"op": "speed", "factor": 1.0})
        return True
    if re.fullmatch(r"(?:remove|delete|drop|take out|no) (?:the )?(?:title|titles|title card)", lc):
        res.ops.append({"op": "remove_text", "kind": "title"})
        return True
    if re.fullmatch(r"(?:remove|delete|drop|no) (?:the )?end ?card", lc):
        res.ops.append({"op": "remove_text", "kind": "end_card"})
        return True
    text = _quoted(c, r"(?:please )?(?:add |put |use )?(?:an? )?end ?card(?: that says| saying| reading|:)?")
    if text:
        res.ops.append({"op": "add_text", "kind": "end_card", "text": text[:120], "at": "end"})
        return True
    text = _quoted(c, r"(?:please )?(?:add |put |use |change the title to |set the title to )?(?:an? )?"
                      r"(?:title|heading)?(?: card)?(?: at the (?:start|beginning))?(?: that says| saying| reading|:)?")
    if text and re.search(r"title|heading", lc):
        res.ops.append({"op": "remove_text", "kind": "title"})
        res.ops.append({"op": "add_text", "kind": "title", "text": text[:120]})
        return True
    transitions = [(r"zoom(?:ing)?", "zoom"), (r"(?:dip|fade)s? (?:to|through) black|black fades?", "dip_black"),
                   (r"(?:white )?flash(?:es)?|(?:dip|fade)s? to white", "dip_white"), (r"slides?|sliding", "slide"),
                   (r"wipes?", "wipe")]
    for pat, kind in transitions:
        if re.fullmatch(r"(?:use |add |with )?(?:" + pat + r")(?: transitions?)?(?: between(?: the)? clips)?", lc):
            res.ops.append({"op": "transition", "type": kind})
            return True
    if re.fullmatch(r"(?:start|open|begin|lead) with (?:the |my )?(?:best|strongest|most exciting) (?:moment|shot|part|bit|clip)"
                    r"|(?:add a |make a )?hook(?: first| at the start)?|best (?:moment|shot) first", lc):
        res.ops.append({"op": "hook"})
        return True
    if re.fullmatch(r"(?:add|put|show|use) (?:my|the|our) (?:brand )?logo(?: watermark)?(?: on (?:it|the video))?"
                    r"|(?:add a )?watermark(?: it| the video)?", lc):
        res.ops.append({"op": "watermark", "enabled": True})
        return True
    if re.fullmatch(r"(?:remove|hide|no|drop) (?:my |the |our )?(?:brand )?(?:logo|watermark)", lc):
        res.ops.append({"op": "watermark", "enabled": False})
        return True
    return False
