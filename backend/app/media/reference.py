"""Style DNA: measure how a reference video is edited, so its *style* can be applied to the user's own footage.

Pure measurement, nothing of the reference ends up in the output: cut rhythm, how fast the opening is, where the
captions sit and how many words they show at once, their colours, camera punch-ins, flashes, colour feel and how loud
it is. scripts/trend_scan.py runs this over trending videos to keep the trend library honest; the app runs it on a
reference video the user uploads.
"""
from __future__ import annotations

import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from ..config import settings
from .ffmpeg import probe

SAMPLE_FPS = 10.0
WORK_W = 216  # analysis width: text and cuts survive this, and it keeps a minute of video under a few seconds


@dataclass
class StyleDNA:
    duration: float = 0.0
    width: int = 0
    height: int = 0
    cuts: int = 0
    cuts_per_min: float = 0.0
    median_shot: float = 0.0  # seconds
    first_cut: float = 0.0  # seconds until the first cut
    open_cuts_5s: int = 0  # cuts in the first five seconds
    shot_spread: float = 0.0  # 0: metronome, 1+: long and short shots mixed
    text_cover: float = 0.0  # share of the video with burned-in text
    caption_y: float | None = None  # centre of the main text band, 0 top .. 1 bottom
    caption_h: float = 0.0  # height of the text band, share of the frame
    caption_changes_per_s: float = 0.0  # how often the words change: ~3 = word by word, ~0.5 = sentences
    caption_fill: str | None = None  # main text colour (#RRGGBB)
    caption_accent: str | None = None  # the strongest saturated colour inside the text band
    text_boxed: float = 0.0  # 0 outlined text .. 1 text on a solid box
    flashes: int = 0  # white/black flashes
    zoom_moves: int = 0  # shots with a clear push in or pull out
    brightness: float = 0.0
    saturation: float = 0.0
    contrast: float = 0.0
    warmth: float = 0.0  # -1 cool .. 1 warm
    notes: list[str] = field(default_factory=list)

    def public(self) -> dict:
        return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in asdict(self).items()}


def _hist(small: np.ndarray) -> np.ndarray:
    h = cv2.calcHist([small], [0, 1, 2], None, [8, 8, 8], [0, 256, 0, 256, 0, 256])
    return cv2.normalize(h, None).flatten()


def text_mask(bgr: np.ndarray) -> np.ndarray:
    """Pixels that look like burned-in text: a bright or strongly coloured fill hard against a dark outline, in compact
    strokes. Scenery rarely has both at once."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    fill = ((gray > 205) | ((hsv[..., 1] > 170) & (hsv[..., 2] > 200))).astype(np.uint8)
    dark = (gray < 60).astype(np.uint8)
    near_dark = cv2.dilate(dark, np.ones((3, 3), np.uint8))
    edge = fill & near_dark
    # also light text on a flat box: strong local contrast with a very smooth neighbourhood
    grad = cv2.morphologyEx(gray, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    edge |= ((grad > 150) & (fill > 0)).astype(np.uint8)
    return cv2.morphologyEx(edge, cv2.MORPH_CLOSE, np.ones((3, 7), np.uint8))


def _band(rows: np.ndarray) -> tuple[int, int] | None:
    """The strongest run of rows carrying text."""
    if rows.max() <= 0:
        return None
    k = max(3, len(rows) // 40)
    sm = np.convolve(rows, np.ones(k) / k, "same")
    peak = int(sm.argmax())
    lo = hi = peak
    floor = sm[peak] * 0.35
    while lo > 0 and sm[lo - 1] >= floor:
        lo -= 1
    while hi < len(sm) - 1 and sm[hi + 1] >= floor:
        hi += 1
    return lo, hi


def _hex(bgr: np.ndarray) -> str:
    b, g, r = (int(x) for x in bgr)
    return f"#{r:02X}{g:02X}{b:02X}"


def _zoom_rate(a: np.ndarray, b: np.ndarray) -> float:
    """Scale change between two frames from sparse optical flow: > 0 pushing in, < 0 pulling out."""
    pts = cv2.goodFeaturesToTrack(a, 60, 0.02, 8)
    if pts is None or len(pts) < 12:
        return 0.0
    nxt, st, _ = cv2.calcOpticalFlowPyrLK(a, b, pts, None, winSize=(15, 15), maxLevel=2)
    ok = st.flatten() == 1
    if ok.sum() < 12:
        return 0.0
    m, _inl = cv2.estimateAffinePartial2D(pts[ok], nxt[ok])
    if m is None:
        return 0.0
    return float(np.hypot(m[0, 0], m[1, 0]) - 1.0)


def analyze_style(path: Path, max_seconds: float = 180.0) -> StyleDNA:
    pr = probe(path)
    W, H = pr.width, pr.height
    if not W or not H:
        raise ValueError("couldn't read that video")
    dna = StyleDNA(width=W, height=H)
    wh = int(WORK_W * H / W) // 2 * 2
    # decoded by ffmpeg, not OpenCV: its bundled decoders miss AV1, which is what most downloads from platforms are
    raw = subprocess.run(
        [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-t", f"{max_seconds:.1f}", "-i", str(path),
         "-vf", f"fps={SAMPLE_FPS},scale={WORK_W}:{wh}:flags=area", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
        capture_output=True, timeout=300, check=False).stdout
    size = WORK_W * wh * 3
    frames = [np.frombuffer(raw, np.uint8, size, k * size).reshape(wh, WORK_W, 3) for k in range(len(raw) // size)]
    times = [k / SAMPLE_FPS for k in range(len(frames))]
    if len(frames) < 5:
        raise ValueError("that video is too short to read its style")
    dna.duration = times[-1] + 1 / SAMPLE_FPS

    # ---- cuts: a sudden jump in colour histogram, well above the local level of movement
    hists = [_hist(f) for f in frames]
    diffs = np.array([0.0] + [float(cv2.compareHist(hists[k - 1], hists[k], cv2.HISTCMP_BHATTACHARYYA))
                              for k in range(1, len(hists))])
    grays = [cv2.cvtColor(f, cv2.COLOR_BGR2GRAY) for f in frames]
    means = np.array([g.mean() for g in grays])
    cuts: list[int] = []
    for k in range(1, len(diffs)):
        local = np.median(diffs[max(0, k - 8):k + 9])
        if diffs[k] > max(0.22, local * 3.5) and (not cuts or k - cuts[-1] >= 2):
            cuts.append(k)
    # flashes: a very bright or very dark frame with its neighbours both normal, not a scene change
    for k in range(1, len(means) - 1):
        if abs(means[k] - means[k - 1]) > 55 and abs(means[k] - means[k + 1]) > 55:
            dna.flashes += 1
    cut_t = [times[k] for k in cuts]
    dna.cuts = len(cut_t)
    dna.cuts_per_min = len(cut_t) / max(1e-3, dna.duration) * 60
    edges = [0.0, *cut_t, dna.duration]
    shots = np.diff(edges)
    shots = shots[shots > 0.05]
    dna.median_shot = float(np.median(shots)) if len(shots) else dna.duration
    dna.shot_spread = float(np.std(shots) / max(1e-3, np.mean(shots))) if len(shots) > 2 else 0.0
    dna.first_cut = cut_t[0] if cut_t else dna.duration
    dna.open_cuts_5s = sum(1 for t in cut_t if t < 5.0)

    # ---- text: where it sits, how often it changes, what colours it uses
    masks = [text_mask(f) for f in frames]
    rows = np.mean([m.mean(axis=1) for m in masks], axis=0)
    centre = rows.copy()
    centre[: int(wh * 0.06)] = 0  # logos and handles in the corners aren't the caption
    band = _band(centre)
    if band:
        lo, hi = band
        dna.caption_y = (lo + hi) / 2 / wh
        dna.caption_h = (hi - lo + 1) / wh
        hits, changes, fills, accents, boxed = 0, 0, [], [], []
        prev = None
        for f, m in zip(frames, masks):
            part = m[lo:hi + 1]
            on = part.mean() > 0.012
            hits += on
            if on:
                if prev is not None and float(np.mean(part != prev)) > 0.035:
                    changes += 1
                prev = part
                px = f[lo:hi + 1][part > 0]
                if len(px) > 12:
                    hsv = cv2.cvtColor(px.reshape(-1, 1, 3), cv2.COLOR_BGR2HSV).reshape(-1, 3)
                    sat = hsv[:, 1] > 130
                    if sat.mean() > 0.12:
                        accents.append(np.median(px[sat], axis=0))
                    if (~sat).any():
                        fills.append(np.median(px[~sat], axis=0))
                # a solid box: the rows around the text are one flat colour
                strip = cv2.cvtColor(f[lo:hi + 1], cv2.COLOR_BGR2GRAY)
                boxed.append(float(strip[:, wh // 40:].std() < 45))
            else:
                prev = None
        dna.text_cover = hits / len(frames)
        dna.caption_changes_per_s = changes / max(1e-3, dna.duration)
        if fills:
            dna.caption_fill = _hex(np.median(fills, axis=0))
        if len(accents) >= 3:
            dna.caption_accent = _hex(np.median(accents, axis=0))
        dna.text_boxed = float(np.mean(boxed)) if boxed else 0.0
        if dna.text_cover < 0.08:
            dna.caption_y = None

    # ---- camera: clear push-ins inside shots
    bounds = [0, *cuts, len(grays)]
    for a, b in zip(bounds, bounds[1:]):
        if b - a < 4:
            continue
        rate = sum(_zoom_rate(grays[k], grays[k + 1]) for k in range(a, min(b - 1, a + 12), 2))
        if abs(rate) > 0.035:
            dna.zoom_moves += 1

    # ---- colour feel
    sample = np.stack(frames[:: max(1, len(frames) // 40)]).astype(np.float32)
    hsv = cv2.cvtColor(sample.reshape(-1, WORK_W, 3).astype(np.uint8), cv2.COLOR_BGR2HSV)
    dna.brightness = float(hsv[..., 2].mean() / 255)
    dna.saturation = float(hsv[..., 1].mean() / 255)
    dna.contrast = float(np.mean([g.std() for g in grays[:: max(1, len(grays) // 40)]]) / 128)
    b, _g, r = sample[..., 0].mean(), sample[..., 1].mean(), sample[..., 2].mean()
    dna.warmth = float(np.clip((r - b) / 60, -1, 1))
    return dna
