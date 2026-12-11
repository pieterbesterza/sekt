"""Who is talking, for vertical reframes of two-person footage (Creator and Pro).

Analysis already knows where each person's head is (media/people.py, YuNet) and when someone speaks (the
transcript's words). This adds the missing piece at render time: whose lips move. For each clip with two or more
people, frames are sampled at LIP_FPS, YuNet's mouth-corner landmarks give each face's mouth box, and the change in
that box from one frame to the next is the face's lip activity. While there are words, the camera goes to the face
whose lips move most (held at least MIN_HOLD so it doesn't ping-pong), cutting when the speakers are far apart and
panning when they are close.

Pure parts (`speaker_runs`, `speaker_path`) are separate from the decoding so they can be tested without video.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

from ..config import settings
from ..plan.footage import AssetIndex
from . import ffmpeg as ff
from .people import MIN_SCORE, available, model_path

log = logging.getLogger(__name__)

LIP_FPS = 8.0
DET_W = 640
MIN_HOLD = 1.2  # seconds on a speaker before the camera may move to someone else
CUT_DISTANCE = 0.18  # speakers further apart than this (share of the frame width): cut, closer: pan
MIN_PRESENCE = 0.4  # a person counts as "in the clip" when on screen this share of it


def people_in(a: AssetIndex, start: float, end: float) -> list[tuple[str, list[list[float]]]]:
    """(person id, head samples [t, cx, cy, w, h] in source seconds) of everyone on screen for a good part of
    [start, end), most screen time first."""
    out = []
    length = max(1e-6, end - start)
    for p in a.people or []:
        pts = [pt for tr in p.tracks for pt in tr.pts if start <= pt[0] < end]
        seen = sum(max(0.0, min(tr.end, end) - max(tr.start, start)) for tr in p.tracks)
        if pts and seen / length >= MIN_PRESENCE:
            out.append((p.id, seen, pts))
    out.sort(key=lambda x: -x[1])
    return [(pid, pts) for pid, _seen, pts in out]


def speaking(a: AssetIndex, start: float, end: float, pad: float = 0.25) -> list[tuple[float, float]]:
    """Stretches of speech in [start, end) from the transcript (source seconds), with small gaps closed."""
    spans: list[list[float]] = []
    for w in a.words:
        if w.e <= start or w.s >= end:
            continue
        s, e = max(start, w.s - pad), min(end, w.e + pad)
        if spans and s <= spans[-1][1] + 0.4:
            spans[-1][1] = max(spans[-1][1], e)
        else:
            spans.append([s, e])
    return [(s, e) for s, e in spans]


def speaker_runs(activity: dict[str, list[tuple[float, float]]], speech: list[tuple[float, float]],
                 start: float, end: float, step: float = 1 / LIP_FPS) -> list[tuple[float, float, str]]:
    """(from, to, person) runs covering [start, end): during speech, the person whose lips move most (smoothed over
    ~0.6 s); outside speech, whoever was last talking. A new speaker must lead for MIN_HOLD before the camera moves."""
    people = list(activity)
    if not people:
        return []
    grid = np.arange(start, end, step)
    if grid.size == 0:
        return [(start, end, people[0])]
    win = max(1, int(round(0.6 / step)))
    kernel = np.ones(win) / win
    scores = {}
    for pid, samples in activity.items():
        if samples:
            ts, vs = zip(*samples)
            raw = np.interp(grid, ts, vs, left=0.0, right=0.0)
        else:
            raw = np.zeros_like(grid)
        scores[pid] = np.convolve(raw, kernel, mode="same")
    talking = np.zeros(grid.size, dtype=bool)
    for s, e in speech:
        talking |= (grid >= s) & (grid < e)
    # the first speaker: the most active one over the first stretch of speech, else the most visible (first listed)
    cur = people[0]
    first = np.flatnonzero(talking)
    if first.size:
        seg = slice(first[0], min(grid.size, first[0] + int(MIN_HOLD / step) + 1))
        cur = max(people, key=lambda p: float(scores[p][seg].mean()))
    runs: list[list] = [[start, None, cur]]
    lead, lead_since = None, 0.0
    for i, t in enumerate(grid):
        if not talking[i]:
            lead = None
            continue
        best = max(people, key=lambda p: float(scores[p][i]))
        if best == cur or float(scores[best][i]) < 1.15 * float(scores[cur][i]) + 1e-3:
            lead = None
            continue
        if best != lead:
            lead, lead_since = best, float(t)
        if t - lead_since >= MIN_HOLD - 1e-9 and t - runs[-1][0] >= MIN_HOLD:
            switch = lead_since  # the camera goes to them when they started talking, not 1.2 s later
            if switch <= runs[-1][0]:
                switch = float(t)
            runs[-1][1] = switch
            runs.append([switch, None, best])
            cur, lead = best, None
    runs[-1][1] = end
    return [(round(a, 3), round(b, 3), p) for a, b, p in runs if b > a]


def speaker_path(runs: list[tuple[float, float, str]], heads: dict[str, list[list[float]]], start: float,
                 speed: float, max_points: int = 48) -> list[tuple[float, float]]:
    """The crop's path (seconds into the segment's output, x 0..1): smooth on each speaker, a cut (two points a
    millisecond apart) or a pan between them."""
    from .analyze import camera_path

    if not runs:
        return []
    per = max(4, max_points // len(runs) - 1)
    out: list[tuple[float, float]] = []
    for k, (a, b, pid) in enumerate(runs):
        pts = [(p[0] - a, p[1]) for p in heads.get(pid, []) if a - 0.5 <= p[0] < b + 0.5]
        if not pts:
            prev_x = out[-1][1] if out else 0.5
            pts = [(0.0, prev_x)]
        if len(pts) == 1:
            pts = pts + [(b - a, pts[0][1])]
        path = camera_path(pts, b - a)
        if len(path) > per:  # keep the ends and an even spread of the rest
            idx = np.linspace(0, len(path) - 1, per).round().astype(int)
            path = [path[i] for i in sorted(set(idx.tolist()))]
        seg_path = [((a - start + t) / speed, x) for t, x in path if t <= b - a + 1e-6]
        if out and seg_path:
            jump = abs(seg_path[0][1] - out[-1][1]) > CUT_DISTANCE
            t_switch = (a - start) / speed
            if jump:  # a cut: hold the old framing to the switch, then the new one from the next millisecond
                held = out[-1][1]
                out = [p for p in out if p[0] < t_switch - 0.001] or out[:1]
                out.append((max(out[-1][0], t_switch - 0.001), held))
                seg_path[0] = (t_switch, seg_path[0][1])
            else:  # a pan of ~0.5 s into the new speaker
                seg_path[0] = (t_switch + 0.5 / speed, seg_path[0][1])
        out += seg_path
    # strictly increasing times for the ffmpeg expression
    clean: list[tuple[float, float]] = []
    for t, x in out:
        t = round(t, 3)
        if clean and t <= clean[-1][0]:
            t = round(clean[-1][0] + 0.001, 3)
        clean.append((t, round(float(x), 4)))
    return clean


def lip_activity(path: Path, start: float, duration: float, heads: dict[str, list[list[float]]],
                 should_cancel=lambda: False) -> dict[str, list[tuple[float, float]]]:
    """Person id -> [(source seconds, lip movement)] for the people in `heads`, matching each detected face to the
    nearest known head. Empty when the face model isn't installed."""
    if not available():
        return {}
    import cv2

    r = ff.run([settings.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                "-of", "json", str(path)], timeout=30)
    info = (json.loads(r.stdout or b"{}").get("streams") or [{}])[0]
    w, h = info.get("width", 16), info.get("height", 9)
    W = min(DET_W, w if w % 2 == 0 else w - 1)
    H = int(round(W * h / max(1, w) / 2)) * 2
    r = ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{start:.3f}", "-t",
                f"{duration:.3f}", "-i", str(path), "-vf", f"fps={LIP_FPS},scale={W}:{H}", "-f", "rawvideo",
                "-pix_fmt", "bgr24", "-"], timeout=max(60, int(duration * 3)))
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (W * H * 3)
    det = cv2.FaceDetectorYN.create(str(model_path("yunet")), "", (W, H), MIN_SCORE)
    prev: dict[str, np.ndarray] = {}
    out: dict[str, list[tuple[float, float]]] = {pid: [] for pid in heads}
    for i in range(n):
        if i % 16 == 0 and should_cancel():
            raise ff.Canceled()
        t = start + (i + 0.5) / LIP_FPS
        fr = raw[i * W * H * 3:(i + 1) * W * H * 3].reshape(H, W, 3)
        _, faces = det.detect(fr)
        if faces is None:
            continue
        gray = cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY)
        for f in faces:
            cx = (f[0] + f[2] / 2) / W
            pid = _nearest(heads, t, cx)
            if pid is None:
                continue
            (rx, ry), (lx, ly) = (f[10], f[11]), (f[12], f[13])  # mouth corners
            mw = max(6.0, float(np.hypot(lx - rx, ly - ry)))
            mx, my = (rx + lx) / 2, (ry + ly) / 2
            x0, x1 = int(mx - mw * 0.75), int(mx + mw * 0.75)
            y0, y1 = int(my - mw * 0.45), int(my + mw * 0.55)
            if x0 < 0 or y0 < 0 or x1 > W or y1 > H or x1 - x0 < 4 or y1 - y0 < 4:
                continue
            patch = cv2.resize(gray[y0:y1, x0:x1], (24, 16)).astype(np.float32)
            patch = (patch - patch.mean()) / (patch.std() + 1e-3)  # lighting changes aren't speech
            if pid in prev:
                out[pid].append((round(t, 3), float(np.mean(np.abs(patch - prev[pid])))))
            prev[pid] = patch
    return out


def _nearest(heads: dict[str, list[list[float]]], t: float, cx: float) -> str | None:
    best, dist = None, 0.12  # a face further than this from every known head is someone else
    for pid, pts in heads.items():
        near = [p for p in pts if abs(p[0] - t) <= 0.5]
        if not near:
            continue
        p = min(near, key=lambda q: abs(q[0] - t))
        d = abs(p[1] - cx)
        if d < dist:
            best, dist = pid, d
    return best
