"""Deterministic editing algorithms the planner can invoke: scoring, assembly, span removal, length fitting,
beat snapping. The LLM decides *what* to do; these decide the exact frames."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from .footage import AssetIndex, FootageIndex, Shot
from .schema import EditPlan, Segment

FILLERS = {"um", "umm", "uh", "uhh", "uhm", "erm", "er", "ah", "ahh", "hmm", "mm", "mhm", "eh"}
MIN_PIECE = 0.35  # seconds; shorter leftovers are dropped
PAD = 0.06  # seconds kept around a removed span so we don't clip neighbouring words


def norm_word(w: str) -> str:
    return re.sub(r"[^\w']+", "", w.lower())


# ---------------------------------------------------------------- scoring

def segment_score(index: FootageIndex, seg: Segment) -> float:
    try:
        a = index.get(seg.asset_id)
    except KeyError:
        return 0.0
    shots = a.shots_in(seg.start, seg.end)
    if not shots:
        return 0.5
    total = sum(min(sh.end, seg.end) - max(sh.start, seg.start) for sh in shots) or 1.0
    return sum(sh.score * (min(sh.end, seg.end) - max(sh.start, seg.start)) for sh in shots) / total


# ---------------------------------------------------------------- base plan

def base_plan(plan: EditPlan, index: FootageIndex) -> EditPlan:
    """If the plan is empty, start from every clip in order (whole length)."""
    if plan.segments:
        return plan
    for a in index.ordered():
        dur = a.duration if a.kind == "video" else 3.0
        if dur >= 0.2:
            plan.segments.append(Segment(id=plan.new_id(), asset_id=a.asset_id, start=0.0, end=round(dur, 3),
                                         note="whole clip"))
    return plan


# ---------------------------------------------------------------- assembly

@dataclass
class Unit:
    asset_id: str
    start: float
    end: float
    score: float
    order: int
    note: str

    @property
    def duration(self) -> float:
        return self.end - self.start


def _units_for(a: AssetIndex, order: int, unit_len: float) -> list[Unit]:
    units: list[Unit] = []
    if a.kind == "image":
        return [Unit(a.asset_id, 0.0, unit_len, 0.6, order, "photo")]
    if a.is_speech and a.sentences:
        for s in a.sentences:
            sh = a.shot_at((s.s + s.e) / 2)
            sc = sh.score if sh else 0.5
            units.append(Unit(a.asset_id, max(0.0, s.s - 0.08), min(a.duration, s.e + 0.15), sc, order,
                              f'says "{s.text[:60]}"'))
        return units
    for sh in a.shots or [Shot(start=0.0, end=a.duration)]:
        # skip the first/last few frames of a shot: camera settling, cut flashes
        lo, hi = sh.start + min(0.3, sh.duration * 0.1), sh.end - min(0.2, sh.duration * 0.05)
        if hi - lo < 0.8:
            continue
        sc = _pick_score(sh)
        if hi - lo <= unit_len * 1.6:
            units.append(Unit(a.asset_id, lo, hi, sc, order, _shot_note(sh)))
            continue
        # long shot: offer a few windows spread across it
        n = min(4, int((hi - lo) // (unit_len * 1.5)) + 1)
        step = (hi - lo - unit_len) / max(1, n - 1)
        for k in range(n):
            s = lo + k * step
            units.append(Unit(a.asset_id, s, min(hi, s + unit_len), sc - 0.02 * k, order, _shot_note(sh)))
    return units


def _pick_score(sh: Shot) -> float:
    """Technical quality, nudged by how striking the shot looked to the vision pass when there was one."""
    return sh.score if sh.hook is None else round(0.7 * sh.score + 0.3 * sh.hook, 3)


def _shot_note(sh: Shot) -> str:
    if sh.desc:
        return sh.desc[:80]
    bits = []
    if sh.faces > 0.4:
        bits.append("faces")
    if sh.motion > 0.5:
        bits.append("action")
    if not sh.flags:
        bits.append("sharp, steady")
    else:
        bits.append(", ".join(sh.flags))
    return "shot score %.2f (%s)" % (sh.score, "; ".join(bits))


def assemble(plan: EditPlan, index: FootageIndex, target: float | None, *, strategy: str = "best",
             asset_ids: list[str] | None = None, pace: str = "medium", beats: list[float] | None = None) -> EditPlan:
    """Pick and order the best moments into a new sequence of about `target` seconds."""
    assets = [a for a in index.ordered() if not asset_ids or a.asset_id in asset_ids]
    if not assets:
        raise ValueError("there are no analysed video clips to assemble")
    raw_total = sum(a.duration for a in assets)
    speech_assets = [a for a in assets if a.is_speech]
    if target is None:
        target = min(60.0, max(10.0, raw_total * 0.4)) if not speech_assets else min(raw_total, 90.0)
    # never ask for more than the footage holds: padding a short clip out to 45 s meant showing it twice
    usable = sum(a.duration if a.kind == "video" else 4.0 for a in assets)
    target = min(target, max(3.0, usable * 0.92))
    unit_len = {"fast": 1.8, "medium": 2.8, "slow": 4.5}.get(pace, 2.8)
    if beats and len(beats) > 4:
        beat = _median_interval(beats)
        k = max(1, round(unit_len / beat))
        unit_len = k * beat
    units: list[Unit] = []
    for order, a in enumerate(assets):
        units.extend(_units_for(a, order, unit_len))
    if not units:
        raise ValueError("no usable shots found (everything was too short or too poor)")

    if strategy == "chronological" or (speech_assets and len(speech_assets) == len(assets)):
        chosen = _chrono_fill(units, target)
    else:
        chosen = _best_fill(units, target, len(assets))
    chosen.sort(key=lambda u: (u.order, u.start))
    seen = any(sh.hook is not None for a in assets for sh in a.shots)
    if strategy == "best" and seen and not speech_assets and len(chosen) > 2:
        # open on the most attention-grabbing moment (as judged by the vision pass): the first second decides
        # whether people keep watching
        hooks = {a.asset_id: a for a in assets}
        def grab(u: Unit) -> float:
            sh = hooks[u.asset_id].shot_at((u.start + u.end) / 2)
            return (sh.hook if sh and sh.hook is not None else 0.0) * 2 + u.score
        best = max(chosen, key=grab)
        chosen.remove(best)
        chosen.insert(0, best)

    plan.segments = []
    for u in chosen:
        end = u.end
        if not index.get(u.asset_id).is_speech and u.duration > unit_len * 1.25:
            # trim long montage units to the pace, keeping the middle
            mid = (u.start + u.end) / 2
            s, end = mid - unit_len / 2, mid + unit_len / 2
            u = Unit(u.asset_id, max(u.start, s), end, u.score, u.order, u.note)
            end = u.end
        plan.segments.append(Segment(id=plan.new_id(), asset_id=u.asset_id, start=round(u.start, 3),
                                     end=round(end, 3), note=u.note))
    # windows taken from one long shot can overlap a little: trim so no frame is shown twice (a visible stutter)
    for i, s in enumerate(plan.segments):
        for o in plan.segments[:i]:
            if o.asset_id == s.asset_id and o.start < s.end and s.start < o.end:
                if s.start >= o.start:
                    s.start = round(min(o.end, s.end - MIN_PIECE), 3)
                else:
                    s.end = round(max(o.start, s.start + MIN_PIECE), 3)
    plan.target_duration = target
    return fit_length(plan, index, target)


def _best_fill(units: list[Unit], target: float, n_assets: int) -> list[Unit]:
    ranked = sorted(units, key=lambda u: u.score, reverse=True)
    avg = sum(u.duration for u in ranked) / len(ranked)
    per_asset_cap = max(1, math.ceil(target / max(avg, 0.5) / max(1, n_assets)) + 1)
    chosen: list[Unit] = []
    used: dict[str, int] = {}
    total = 0.0
    for relaxed in (False, True):
        for u in ranked:
            if total >= target:
                break
            if u in chosen:
                continue
            if not relaxed and used.get(u.asset_id, 0) >= per_asset_cap:
                continue
            if any(c.asset_id == u.asset_id and c.start < u.end + 0.5 and u.start < c.end + 0.5 for c in chosen):
                continue
            chosen.append(u)
            used[u.asset_id] = used.get(u.asset_id, 0) + 1
            total += u.duration
    return chosen


def _chrono_fill(units: list[Unit], target: float) -> list[Unit]:
    ordered = sorted(units, key=lambda u: (u.order, u.start))
    if sum(u.duration for u in ordered) <= target:
        return ordered
    # drop the weakest units until we fit, keeping order
    keep = sorted(ordered, key=lambda u: u.score, reverse=True)
    out, total = [], 0.0
    for u in keep:
        if total + u.duration <= target * 1.05 or not out:
            out.append(u)
            total += u.duration
    return out


# ---------------------------------------------------------------- span removal

def remove_spans(plan: EditPlan, asset_id: str, spans: list[tuple[float, float]], reason: str = "") -> int:
    """Remove source time spans of one asset from every segment that uses it. Returns seconds removed."""
    spans = sorted((max(0.0, s), e) for s, e in spans if e - s > 0.02)
    if not spans:
        return 0
    removed = 0.0
    out: list[Segment] = []
    for seg in plan.segments:
        if seg.asset_id != asset_id:
            out.append(seg)
            continue
        pieces = [(seg.start, seg.end)]
        for s, e in spans:
            nxt = []
            for ps, pe in pieces:
                if e <= ps or s >= pe:
                    nxt.append((ps, pe))
                    continue
                if s > ps:
                    nxt.append((ps, s))
                if e < pe:
                    nxt.append((e, pe))
            pieces = nxt
        pieces = [(ps, pe) for ps, pe in pieces if pe - ps >= MIN_PIECE]
        kept = sum(pe - ps for ps, pe in pieces)
        removed += (seg.end - seg.start) - kept
        if len(pieces) == 1 and pieces[0] == (seg.start, seg.end):
            out.append(seg)
            continue
        for i, (ps, pe) in enumerate(pieces):
            data = seg.model_dump()
            data.update(start=round(ps, 3), end=round(pe, 3), hold=seg.hold if i == len(pieces) - 1 else 0.0)
            data["id"] = seg.id if i == 0 else plan.new_id()
            if reason:
                data["note"] = (seg.note + "; " if seg.note else "") + reason
            out.append(Segment(**data))
    plan.segments = out
    return removed


def filler_spans(a: AssetIndex) -> list[tuple[float, float]]:
    spans = []
    for i, w in enumerate(a.words):
        nw = norm_word(w.w)
        is_filler = nw in FILLERS
        # "like" / "you know" are too risky to cut automatically; only obvious repeats ("I I", "the the")
        if not is_filler and i > 0 and nw and nw == norm_word(a.words[i - 1].w) and len(nw) <= 4 \
                and w.s - a.words[i - 1].e < 0.3:
            is_filler = True
        if is_filler:
            prev_end = a.words[i - 1].e if i > 0 else w.s - 0.2
            next_start = a.words[i + 1].s if i + 1 < len(a.words) else w.e + 0.2
            # remove from the end of the previous word to the start of the next (minus a little air)
            spans.append((max(prev_end + PAD, w.s - 0.12), min(next_start - PAD, w.e + 0.12)))
    return spans


def pause_spans(a: AssetIndex, min_gap: float) -> list[tuple[float, float]]:
    """Gaps between words longer than min_gap; keep ~0.18s of air either side."""
    keep_air = 0.18
    spans = []
    words = [w for w in a.words if norm_word(w.w) not in FILLERS]
    if not words:
        return spans
    if words[0].s > min_gap:
        spans.append((0.0, words[0].s - keep_air))
    for prev, nxt in zip(words, words[1:]):
        if nxt.s - prev.e >= min_gap:
            spans.append((prev.e + keep_air, nxt.s - keep_air))
    if a.duration - words[-1].e > min_gap:
        spans.append((words[-1].e + keep_air, a.duration))
    return spans


def apply_cleanup(plan: EditPlan, index: FootageIndex) -> float:
    removed = 0.0
    for aid in {s.asset_id for s in plan.segments}:
        try:
            a = index.get(aid)
        except KeyError:
            continue
        if not a.words:
            continue
        if plan.cleanup.fillers:
            removed += remove_spans(plan, aid, filler_spans(a))
        if plan.cleanup.silences and a.is_speech:
            removed += remove_spans(plan, aid, pause_spans(a, plan.cleanup.min_pause))
    return removed


def find_text(index: FootageIndex, text: str, asset_id: str | None = None) -> list[tuple[str, float, float]]:
    """Find a phrase in transcripts (case/punctuation-insensitive). Returns (asset_id, start, end)."""
    target = [norm_word(t) for t in text.split() if norm_word(t)]
    if not target:
        return []
    hits = []
    for a in index.assets.values():
        if asset_id and a.asset_id != asset_id:
            continue
        words = [norm_word(w.w) for w in a.words]
        n = len(target)
        for i in range(len(words) - n + 1):
            if words[i:i + n] == target:
                hits.append((a.asset_id, a.words[i].s, a.words[i + n - 1].e))
    return hits


# ---------------------------------------------------------------- length fitting

def _snap_to_words(a: AssetIndex, t: float, direction: str) -> float:
    """Move a cut point to the nearest gap between words so we never cut mid-word."""
    for w in a.words:
        if w.s < t < w.e:
            return w.e + 0.05 if direction == "later" else max(0.0, w.s - 0.05)
    return t


def fit_length(plan: EditPlan, index: FootageIndex, target: float) -> EditPlan:
    """Fit the edit to `target` output seconds (±0.3s) by trimming/extending and, if needed, dropping clips."""
    plan.target_duration = target
    for _ in range(6):
        total = plan.total_duration()
        diff = total - target
        if abs(diff) <= 0.3 or not plan.segments:
            break
        if diff > 0:
            _shrink(plan, index, diff)
        else:
            if not _grow(plan, index, -diff) and not _add_units(plan, index, -diff):
                break
    # final exact trim on the last segment if we're slightly long
    total = plan.total_duration()
    if plan.segments and total - target > 0.05:
        last = plan.segments[-1]
        new_end = last.end - (total - target) * last.speed
        if new_end - last.start >= MIN_PIECE:
            last.end = round(new_end, 3)
    return plan


def _shrink(plan: EditPlan, index: FootageIndex, excess: float) -> None:
    segs = plan.segments
    speechy = {s.id for s in segs if _is_speech(index, s.asset_id)}
    # 1) drop weakest non-speech segments while we're well over and still have plenty
    while excess > 0.3 and len(segs) > 2:
        cands = [s for s in segs if s.id not in speechy]
        if not cands:
            break
        worst = min(cands, key=lambda s: segment_score(index, s))
        if worst.duration > excess * 1.5 and len(cands) < len(segs):
            break
        if worst.duration > excess + 1.0:
            break
        segs.remove(worst)
        excess -= worst.duration
    if excess <= 0.3:
        return
    # 2) proportional trim; montage clips trim around the middle, speech clips trim the tail at word gaps
    floor = 1.0
    trimmable = sum(max(0.0, s.duration - floor) for s in segs if s.id not in speechy)
    if trimmable > 0:
        ratio = min(1.0, excess / trimmable)
        for s in segs:
            if s.id in speechy:
                continue
            cut = max(0.0, s.duration - floor) * ratio * s.speed
            s.start = round(s.start + cut / 2, 3)
            s.end = round(s.end - cut / 2, 3)
        excess -= trimmable * ratio
    if excess <= 0.3:
        return
    # 3) speech: drop whole segments from the end, then trim the last one at a word gap
    while excess > 0.3 and len(segs) > 1:
        last = segs[-1]
        if last.duration <= excess + 0.3:
            segs.pop()
            excess -= last.duration
        else:
            a = index.assets.get(last.asset_id)
            new_end = last.end - excess * last.speed
            if a:
                new_end = _snap_to_words(a, new_end, "earlier")
            last.end = round(max(last.start + MIN_PIECE, new_end), 3)
            break


def _grow(plan: EditPlan, index: FootageIndex, missing: float) -> bool:
    grown = 0.0
    per = missing / max(1, len(plan.segments))
    for s in plan.segments:
        a = index.assets.get(s.asset_id)
        if not a or a.kind != "video":
            if a and a.kind == "image":
                s.end = round(s.end + per, 3)
                grown += per
            continue
        # never grow into material another piece of the same clip already shows (that read as a repeat)
        others = [o for o in plan.segments if o is not s and o.asset_id == s.asset_id]
        limit_after = min([o.start for o in others if o.start >= s.end - 0.01] + [a.duration])
        limit_before = max([o.end for o in others if o.end <= s.start + 0.01] + [0.0])
        if any(o.start < s.end and s.start < o.end for o in others):
            continue
        room_after = max(0.0, limit_after - s.end)
        room_before = max(0.0, s.start - limit_before)
        want = per * s.speed
        add_after = min(room_after, want / 2 + max(0.0, want / 2 - room_before))
        add_before = min(room_before, want - add_after)
        s.start = round(s.start - add_before, 3)
        s.end = round(s.end + add_after, 3)
        grown += (add_before + add_after) / s.speed
    return grown > 0.05


def _add_units(plan: EditPlan, index: FootageIndex, missing: float) -> bool:
    """Bring back unused good moments (in story order) when extending existing clips isn't enough."""
    used_assets = {s.asset_id for s in plan.segments}
    order = {a.asset_id: i for i, a in enumerate(index.ordered())}
    cands: list[Unit] = []
    for a in index.ordered():
        if a.is_speech and a.asset_id in used_assets:
            continue  # don't splice random sentences into a talk
        for u in _units_for(a, order[a.asset_id], 3.0):
            if any(s.asset_id == u.asset_id and s.start < u.end + 0.3 and u.start < s.end + 0.3
                   for s in plan.segments):
                continue
            cands.append(u)
    if not cands:
        return False
    added = 0.0
    for u in sorted(cands, key=lambda u: -u.score):
        if added >= missing:
            break
        if any(s.asset_id == u.asset_id and s.start < u.end + 0.3 and u.start < s.end + 0.3 for s in plan.segments):
            continue
        seg = Segment(id=plan.new_id(), asset_id=u.asset_id, start=round(u.start, 3), end=round(u.end, 3),
                      note=u.note + " (added to reach the length)")
        key = (u.order, u.start)
        pos = next((i for i, s in enumerate(plan.segments)
                    if (order.get(s.asset_id, 99), s.start) > key), len(plan.segments))
        plan.segments.insert(pos, seg)
        added += seg.duration - plan.effective_transition()
    return added > 0.05


def _is_speech(index: FootageIndex, asset_id: str) -> bool:
    a = index.assets.get(asset_id)
    return bool(a and a.is_speech)


# ---------------------------------------------------------------- beats

def _median_interval(beats: list[float]) -> float:
    gaps = sorted(b - a for a, b in zip(beats, beats[1:]) if b > a)
    return gaps[len(gaps) // 2] if gaps else 0.5


def beat_snap(plan: EditPlan, index: FootageIndex, beats: list[float]) -> None:
    """Move each cut to the nearest music beat (cuts only; speech clips are left alone)."""
    if len(beats) < 4 or not plan.segments:
        return
    t = 0.0
    td = plan.effective_transition()
    for seg in plan.segments:
        a = index.assets.get(seg.asset_id)
        if a is None:
            t += seg.duration - td
            continue
        desired_end = t + seg.duration
        if a.is_speech:
            t = desired_end - td
            continue
        cands = [b for b in beats if b > t + 0.7]
        if not cands:
            t = desired_end - td
            continue
        b = min(cands, key=lambda x: abs(x - desired_end))
        new_src_end = seg.start + (b - t) * seg.speed
        max_end = a.duration if a.kind == "video" else seg.start + 30
        if new_src_end > max_end:
            earlier = [x for x in cands if seg.start + (x - t) * seg.speed <= max_end]
            if not earlier:
                t = desired_end - td
                continue
            b = earlier[-1]
            new_src_end = seg.start + (b - t) * seg.speed
        seg.end = round(new_src_end, 3)
        t = b - td
