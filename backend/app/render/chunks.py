"""Chunked exports: the edit is split at hard cuts into stretches that render as separate tasks (two worker
instances share them), joined without re-encoding by the concat demuxer, and cached by a hash of what each stretch
contains, so re-exporting after a small change only renders the stretches that changed.

Pure functions only: services.py runs the jobs. Picture only: the sound is mixed once over the whole video in the
final pass (builder.join_args), so music, ducking and loudness never restart at a chunk boundary.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

from ..plan.schema import EditPlan

CHUNK_RENDERER = "c1"  # bump when a chunk's output changes for the same inputs
MIN_CHUNKED_SECONDS = 90.0  # shorter exports render in one pass, as before
TASK_BUDGET = 20 * 60  # one Cloud Task may run 30 minutes: a chunk (estimate x1.3 margin) must fit inside that


@dataclass(frozen=True)
class Chunk:
    lo: int  # segment indexes [lo, hi)
    hi: int
    start: float  # seconds on the whole video's timeline
    end: float
    frame0: int  # first output frame
    frames: int  # number of output frames

    def as_dict(self) -> dict:
        return {"lo": self.lo, "hi": self.hi, "start": self.start, "end": self.end, "frame0": self.frame0,
                "frames": self.frames}


def cost_factor(W: int, H: int, fps: int, codec: str, hq: bool) -> float:
    """Render seconds per output second on one 4-CPU Cloud Run worker (prerender plus the final encode). Base: about
    1.2 at 1080p30 H.264 (PRICING.md; staging, 2026-11-17). Encoder costs measured against x264 medium at
    1080x1920@60: x264 slow 1.4x, x265 fast 1.1x, x265 medium 1.5x. Used to size chunks and to refuse exports a task
    could never finish."""
    f = 1.2
    f *= (W * H) / (1920 * 1080)
    f *= fps / 30
    f *= {("h264", False): 1.0, ("h264", True): 1.4, ("hevc", False): 1.15, ("hevc", True): 1.55}[(codec, hq)]
    return f


def target_seconds(W: int, H: int, fps: int, codec: str, hq: bool) -> float:
    """How much video one chunk holds: about 2-3 minutes of work each, never under 10 s of video."""
    return max(10.0, min(90.0, 150.0 / cost_factor(W, H, fps, codec, hq)))


def plan_chunks(plan: EditPlan, fps: int, target: float) -> list[Chunk]:
    """Split at hard cuts (no transition overlap) once a stretch reaches `target` seconds. A single clip longer
    than that stays whole (it can't be split without changing its camera moves)."""
    tl = plan.timeline()
    total = plan.total_duration()
    n = len(plan.segments)
    bounds = [0]
    acc_start = 0.0
    for i in range(1, n):
        start_i = tl[i][1]
        if plan.cut_into(i)[1] > 0:
            continue
        if start_i - acc_start >= target and total - start_i >= target * 0.3:
            bounds.append(i)
            acc_start = start_i
    bounds.append(n)
    out = []
    for a, b in zip(bounds, bounds[1:]):
        start = tl[a][1]
        end = tl[b][1] if b < n else total
        f0, f1 = round(start * fps), round(end * fps)
        out.append(Chunk(a, b, round(start, 6), round(end, 6), f0, f1 - f0))
    return out


def worst_chunk_seconds(chunks: list[Chunk], factor: float) -> float:
    return max((c.end - c.start) * factor for c in chunks) if chunks else 0.0


_ASS_TIME = re.compile(r"^Dialogue: \d+,(\d+):(\d+):(\d+(?:\.\d+)?),(\d+):(\d+):(\d+(?:\.\d+)?),")


def _ass_window(ass: str, start: float, end: float) -> str:
    """The subtitle file's styles plus the events that show inside [start, end): what a chunk's captions depend on."""
    keep = []
    for line in ass.splitlines():
        m = _ASS_TIME.match(line)
        if not m:
            keep.append(line)
            continue
        a = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
        b = int(m[4]) * 3600 + int(m[5]) * 60 + float(m[6])
        if a < end and b > start:
            keep.append(line)
    return "\n".join(keep)


def chunk_hash(plan: EditPlan, chunk: Chunk, *, settings: dict, ass_text: str, asset_marks: dict[str, str],
               tracks: dict, punch: dict[str, float]) -> str:
    """A key for one chunk's picture: its clips, the b-roll, graphics and captions that overlap it, the look of the
    whole video, the output settings and the footage itself (asset_marks: id -> fingerprint)."""
    segs = plan.segments[chunk.lo:chunk.hi]
    start, end = chunk.start, chunk.end
    used = {s.asset_id for s in segs}
    overlays = [o.model_dump() for o in plan.overlays if o.start < end and o.start + o.duration > start]
    used |= {o["asset_id"] for o in overlays}
    body = {
        "r": CHUNK_RENDERER,
        "chunk": chunk.as_dict(),
        "total": plan.total_duration(),  # the fade-out at the very end lands in the last chunk
        "segments": [s.model_dump() for s in segs],
        "cuts": [plan.cut_into(i) for i in range(chunk.lo + 1, chunk.hi)],
        "overlays": overlays,
        "elements": [e.model_dump() for e in plan.elements if e.start < end and e.start + e.duration > start],
        "look": {"color": plan.color.model_dump(), "finish": plan.finish.model_dump(),
                 "reframe": plan.reframe.model_dump(), "watermark": plan.watermark.model_dump(),
                 "stabilize": plan.stabilize, "punch_in": plan.punch_in.model_dump()},
        "ass": _ass_window(ass_text, start, end),
        "assets": {a: asset_marks.get(a, "") for a in sorted(used)},
        "tracks": {s.id: tracks.get(s.id) for s in segs},
        "punch": {s.id: punch.get(s.id) for s in segs},
        "settings": settings,
    }
    raw = json.dumps(body, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()[:32]
