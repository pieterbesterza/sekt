"""Analyse an uploaded file once and cache the footage index: proxy, thumbnails, shots, quality, faces,
speech, silences, loudness and (for music) beats."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np

from ..config import settings
from ..plan.footage import AssetIndex, Sentence, Shot, Word
from . import ffmpeg as ff

log = logging.getLogger(__name__)
SAMPLE_FPS = 4
SAMPLE_W = 160

Progress = Callable[[float, str], None]


def _frames_gray(path: Path, duration: float) -> tuple[np.ndarray, int, int]:
    """Decode small grayscale frames at SAMPLE_FPS straight into numpy."""
    probe_h = None
    r = ff.run([settings.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                "-of", "json", str(path)], timeout=30)
    info = json.loads(r.stdout or b"{}").get("streams", [{}])[0]
    w0, h0 = info.get("width", 16), info.get("height", 9)
    probe_h = int(round(SAMPLE_W * h0 / w0 / 2)) * 2 or 90
    cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path),
           "-vf", f"fps={SAMPLE_FPS},scale={SAMPLE_W}:{probe_h}:flags=area,format=gray", "-f", "rawvideo", "-"]
    r = ff.run(cmd, timeout=max(120, int(duration * 4)))
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (SAMPLE_W * probe_h)
    return raw[: n * SAMPLE_W * probe_h].reshape(n, probe_h, SAMPLE_W).astype(np.float32), SAMPLE_W, probe_h


def _laplacian_var(f: np.ndarray) -> float:
    lap = (-4 * f[1:-1, 1:-1] + f[:-2, 1:-1] + f[2:, 1:-1] + f[1:-1, :-2] + f[1:-1, 2:])
    return float(lap.var())


def _shift(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """Global translation between two frames by phase correlation."""
    A, B = np.fft.fft2(a - a.mean()), np.fft.fft2(b - b.mean())
    R = A * np.conj(B)
    R /= np.abs(R) + 1e-6
    corr = np.fft.ifft2(R).real
    y, x = np.unravel_index(np.argmax(corr), corr.shape)
    h, w = corr.shape
    if y > h // 2:
        y -= h
    if x > w // 2:
        x -= w
    return float(x), float(y)


def frame_stats(frames: np.ndarray) -> dict[str, np.ndarray]:
    n = len(frames)
    bright = frames.mean(axis=(1, 2)) / 255.0
    sharp = np.array([_laplacian_var(f) for f in frames]) if n else np.zeros(0)
    diff = np.zeros(n)
    hist_d = np.zeros(n)
    shifts = np.zeros((n, 2))
    hists = [np.histogram(f, bins=32, range=(0, 255))[0] / f.size for f in frames]
    for i in range(1, n):
        diff[i] = float(np.abs(frames[i] - frames[i - 1]).mean()) / 255.0
        hist_d[i] = float(np.abs(hists[i] - hists[i - 1]).sum()) / 2
        shifts[i] = _shift(frames[i], frames[i - 1])
    return {"bright": bright, "sharp": sharp, "diff": diff, "hist": hist_d, "shift": shifts}


def detect_cuts(st: dict[str, np.ndarray], duration: float, min_shot: float = 1.0) -> list[float]:
    """Scene cut times from histogram jumps that stand out from their neighbourhood."""
    h = st["hist"]
    cuts = [0.0]
    for i in range(1, len(h)):
        lo, hi = max(1, i - 6), min(len(h), i + 7)
        local = np.median(h[lo:hi])
        if h[i] > 0.28 and h[i] > local * 3 + 0.08:
            t = i / SAMPLE_FPS
            if t - cuts[-1] >= min_shot and duration - t >= min_shot * 0.5:
                cuts.append(t)
    return cuts


def detect_faces(path: Path, duration: float) -> list[tuple[float, float, float, float]]:
    """(time, x_center, y_center, rel_size) for the biggest face in frames sampled at 1 fps."""
    import cv2

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    W = 320
    r = ff.run([settings.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                "-of", "json", str(path)], timeout=30)
    info = json.loads(r.stdout or b"{}").get("streams", [{}])[0]
    H = int(round(W * info.get("height", 9) / max(1, info.get("width", 16)) / 2)) * 2 or 180
    r = ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-vf",
                f"fps=1,scale={W}:{H},format=gray", "-f", "rawvideo", "-"], timeout=max(120, int(duration * 3)))
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (W * H)
    out = []
    for i in range(n):
        img = raw[i * W * H:(i + 1) * W * H].reshape(H, W)
        faces = cascade.detectMultiScale(img, scaleFactor=1.15, minNeighbors=6, minSize=(max(16, H // 12),) * 2)
        if len(faces):
            x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
            out.append((i + 0.5, (x + w / 2) / W, (y + h / 2) / H, (w * h) / (W * H)))
    return out


TRACK_FPS = 4.0
TRACK_POINTS = 48  # the crop's position is one nested ffmpeg expression, so the path has to stay short


def camera_path(hits: list[tuple[float, float]], length: float) -> list[tuple[float, float]]:
    """A smooth virtual camera through face sightings (seconds, x 0..1). The whole clip is known up front, so the
    smoothing looks both ways: the camera moves with the head, not after it, and a fast lean stays in a narrow crop."""
    ts = np.array([t for t, _ in hits])
    xs = np.array([x for _, x in hits])
    xs = np.array([float(np.median(xs[max(0, i - 2):i + 3])) for i in range(len(xs))])  # drop one-frame misdetections
    step = 1 / TRACK_FPS
    grid = np.arange(0.0, max(length, step) + step, step)
    kernel = np.exp(-.5 * (np.arange(-3, 4) * step / .15) ** 2)
    path = np.convolve(np.pad(np.interp(grid, ts, xs), 3, mode="edge"), kernel / kernel.sum(), mode="valid")
    keep = [0, len(grid) - 1]  # the fewest straight lines that stay on the path, covering the whole clip
    while len(keep) < TRACK_POINTS:
        line = np.interp(grid, grid[keep], path[keep])
        worst = int(np.argmax(np.abs(line - path)))
        if abs(line[worst] - path[worst]) < .008:
            break
        keep = sorted({*keep, worst})
    return [(round(float(grid[i]), 3), round(float(path[i]), 4)) for i in keep]


def track_subject(path: Path, start: float, duration: float, fps: float = TRACK_FPS) -> list[tuple[float, float]]:
    """Where the main face is horizontally (0..1) through one clip range: (seconds from `start`, x). Empty if no face."""
    import cv2

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    W, H = 320, 180
    r = ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", f"{start:.3f}",
                "-t", f"{duration:.3f}", "-i", str(path), "-vf",
                f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=disable,format=gray", "-f", "rawvideo", "-"],
               timeout=max(60, int(duration * 4)))
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (W * H)
    hits: list[tuple[float, float]] = []
    for i in range(n):
        img = raw[i * W * H:(i + 1) * W * H].reshape(H, W)
        faces = cascade.detectMultiScale(img, scaleFactor=1.15, minNeighbors=5, minSize=(16, 16))
        if len(faces):
            x, y, w, h = max(faces, key=lambda f: f[2] * f[3])
            hits.append(((i + 0.5) / fps, (x + w / 2) / W))
    if len(hits) < max(2, n // 3):  # a face in under a third of the frames: not worth following
        return []
    return camera_path(hits, duration)


def audio_envelope(path: Path, duration: float, wav_out: Path | None = None) -> tuple[np.ndarray, int]:
    """Mono 16 kHz PCM as float32 (and optionally saved as WAV for whisper)."""
    sr = 16000
    if wav_out:
        ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-i", str(path), "-vn",
                "-ac", "1", "-ar", str(sr), "-c:a", "pcm_s16le", str(wav_out)], timeout=max(120, int(duration * 2)))
        with wave.open(str(wav_out), "rb") as wf:
            data = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16)
    else:
        r = ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-vn",
                    "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"], timeout=max(120, int(duration * 2)))
        data = np.frombuffer(r.stdout, dtype=np.int16)
    return data.astype(np.float32) / 32768.0, sr


def rms_db(pcm: np.ndarray, sr: int, hop: float = 0.05) -> np.ndarray:
    n = int(sr * hop)
    if pcm.size < n:
        return np.array([-90.0])
    frames = pcm[: (pcm.size // n) * n].reshape(-1, n)
    rms = np.sqrt((frames ** 2).mean(axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


def silences(db: np.ndarray, hop: float = 0.05, thresh: float = -42.0, min_len: float = 0.5) -> list[tuple[float, float]]:
    out, start = [], None
    for i, v in enumerate(db):
        if v < thresh and start is None:
            start = i
        elif v >= thresh and start is not None:
            if (i - start) * hop >= min_len:
                out.append((round(start * hop, 2), round(i * hop, 2)))
            start = None
    if start is not None and (len(db) - start) * hop >= min_len:
        out.append((round(start * hop, 2), round(len(db) * hop, 2)))
    return out


def integrated_loudness(path: Path, duration: float) -> float:
    r = ff.run([settings.ffmpeg, "-hide_banner", "-nostdin", "-i", str(path), "-vn", "-af", "ebur128=framelog=quiet",
                "-f", "null", "-"], timeout=max(120, int(duration * 2)))
    m = re.findall(rb"I:\s+(-?[\d.]+) LUFS", r.stderr or b"")
    return float(m[-1]) if m else -60.0


def detect_beats(pcm: np.ndarray, sr: int) -> tuple[list[float], float]:
    """Onset-envelope tempo + beat grid. Tempo by autocorrelation with a prior around 120 BPM (avoids octave
    errors); phase from low-frequency (kick/bass) onsets so the grid lands on the downbeats, not the hi-hats."""
    hop, n_fft = 256, 2048
    if pcm.size < sr * 4:
        return [], 0.0
    frames = np.lib.stride_tricks.sliding_window_view(pcm, n_fft)[::hop] * np.hanning(n_fft)
    spec = np.log1p(np.abs(np.fft.rfft(frames, axis=1)) * 10)
    freqs = np.fft.rfftfreq(n_fft, 1 / sr)
    d = np.maximum(0, np.diff(spec, axis=0))
    flux = d.sum(axis=1)
    low = d[:, freqs < 180].sum(axis=1)

    def norm(x: np.ndarray) -> np.ndarray:
        return (x - x.mean()) / (x.std() + 1e-9)

    flux, low = norm(flux), norm(low)
    fr = sr / hop
    ac = np.correlate(flux, flux, mode="full")[len(flux) - 1:]
    lags = np.arange(1, len(ac))
    bpm = 60 * fr / lags
    valid = (bpm >= 60) & (bpm <= 180)
    if not valid.any():
        return [], 0.0
    prior = np.exp(-0.5 * (np.log2(bpm[valid] / 120.0) / 0.9) ** 2)
    score = ac[1:][valid] * prior
    lag_f = float(lags[valid][np.argmax(score)])
    # refine the lag to sub-frame precision with a parabola through the peak
    i = int(lag_f)
    if 1 < i < len(ac) - 1:
        y0, y1, y2 = ac[i - 1], ac[i], ac[i + 1]
        denom = y0 - 2 * y1 + y2
        if denom != 0:
            lag_f = i + 0.5 * (y0 - y2) / denom
    tempo = 60 * fr / lag_f
    period = lag_f
    onset = low * 0.7 + flux * 0.3
    phases = np.arange(0, int(period))
    best = max(phases, key=lambda ph: onset[(ph + np.arange(0, (len(onset) - ph) / period) * period)
                                             .astype(int)].sum())
    # flux index i compares frames i and i+1; an onset peaks when it sits at the window centre
    latency = (hop + n_fft / 2) / sr
    first = (best / fr + latency) % (period / fr)
    beats = [round(first + k * period / fr, 3) for k in range(int((len(onset) / fr - first) / (period / fr)) + 1)]
    return beats, round(tempo, 1)


def make_proxy(src: Path, dst: Path, duration: float, on_progress: Callable[[float], None] | None = None,
               should_cancel: Callable[[], bool] | None = None, hdr: bool = False) -> None:
    """720p-short-side H.264 proxy with 1s GOP: fast seeking and enough pixels for vertical crops in preview.
    HDR footage is tone-mapped to normal (SDR) video here, so previews, thumbnails and the AI's look at the
    shots all see true colours."""
    vf = "scale='if(gt(iw,ih),-2,720)':'if(gt(iw,ih),720,-2)':flags=bicubic,fps=30"
    vf += f",{ff.TONEMAP}" if hdr else ",format=yuv420p"
    ff.ffmpeg(["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", "-vf", vf, *ff.SDR_TAGS,
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-g", "30", "-keyint_min", "30",
               "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-ar", "48000", "-movflags", "+faststart", str(dst)],
              duration=duration, on_progress=on_progress, should_cancel=should_cancel)


def best_still(src: Path, dst: Path, duration: float, width: int = 480) -> None:
    """The clearest of a few frames (well lit, with detail) as the still for a clip, preview or export, so a video
    that opens in the dark or on a fade doesn't get a black thumbnail."""
    import cv2

    times = sorted({round(min(max(0.0, duration - 0.1), t), 2) for t in
                    (duration * 0.12, duration * 0.3, duration * 0.5, duration * 0.7, min(1.0, duration / 3))})
    best, score = None, -1.0
    for i, t in enumerate(times):
        cand = dst.with_name(f"{dst.stem}.cand{i}.jpg")
        try:
            thumbnail(src, cand, t, width)
            img = cv2.imread(str(cand), cv2.IMREAD_GRAYSCALE)
            if img is None:
                continue
            mean, std = float(img.mean()), float(img.std())
            s = std * (1.0 - abs(mean - 120) / 160)  # detail, preferring mid exposure over near-black or blown out
            if s > score:
                best, score = cand, s
        except Exception:  # noqa: BLE001 - try the next moment
            continue
    for f in dst.parent.glob(f"{dst.stem}.cand*.jpg"):
        if f == best:
            f.replace(dst)
        else:
            f.unlink(missing_ok=True)


def thumbnail(src: Path, dst: Path, t: float, width: int = 480) -> None:
    ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", f"{max(0, t):.2f}",
            "-i", str(src), "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", str(dst)], timeout=60)


def score_shots(shots: list[Shot]) -> None:
    """Score shots relative to each other (rank-based, robust to camera differences) and set flags."""
    if not shots:
        return
    sharp = np.array([s.sharpness for s in shots])
    shake = np.array([s.shake for s in shots])

    def rank(v: np.ndarray) -> np.ndarray:
        if len(v) == 1:
            return np.array([0.5])
        return v.argsort().argsort() / (len(v) - 1)

    sharp_r = rank(sharp)
    shake_r = rank(shake)
    for i, s in enumerate(shots):
        exposure = 1 - min(1.0, abs(s.brightness - 0.48) * 2.2)
        motion_mid = 1 - min(1.0, abs(s.motion - 0.35) * 2)
        sc = 0.32 * sharp_r[i] + 0.22 * exposure + 0.18 * (1 - shake_r[i]) + 0.12 * min(1.0, s.faces * 1.5) \
            + 0.08 * motion_mid + 0.08 * min(1.0, s.duration / 3)
        flags = []
        if s.brightness < 0.16:
            flags.append("dark")
        elif s.brightness > 0.86:
            flags.append("overexposed")
        if s.sharpness < 25 or (len(shots) > 3 and sharp_r[i] < 0.12 and s.sharpness < 60):
            flags.append("blurry")
        if s.shake > 2.2:
            flags.append("shaky")
        if s.duration < 0.8:
            flags.append("very short")
        penalty = 0.12 * len([f for f in flags if f != "very short"])
        s.score = round(float(max(0.0, min(1.0, sc - penalty))), 3)
        s.flags = flags


def analyze(asset_id: str, name: str, position: int, src: Path, workdir: Path, progress: Progress,
            should_cancel: Callable[[], bool]) -> tuple[AssetIndex, dict]:
    """Full analysis. Returns the index and timings (seconds per stage)."""
    timings: dict[str, float] = {}
    t0 = time.monotonic()
    pr = ff.probe(src)
    timings["probe"] = time.monotonic() - t0
    idx = AssetIndex(asset_id=asset_id, name=name, kind=pr.kind, position=position, duration=round(pr.duration, 3),
                     width=pr.width, height=pr.height, fps=round(pr.fps, 3), has_audio=pr.has_audio,
                     creation_time=pr.creation_time)

    def check() -> None:
        if should_cancel():
            raise ff.Canceled()

    if pr.kind == "image":
        t = time.monotonic()
        thumbnail(src, workdir / "thumb.jpg", 0)
        idx.duration = 4.0
        idx.shots = [Shot(start=0, end=4.0, score=0.6)]
        timings["thumbs"] = time.monotonic() - t
        return idx, timings

    if pr.kind == "audio":
        t = time.monotonic()
        progress(0.2, "Finding the beat")
        pcm, sr = audio_envelope(src, pr.duration)
        idx.beats, idx.bpm = detect_beats(pcm, sr)
        idx.loudness = integrated_loudness(src, pr.duration)
        timings["beats"] = time.monotonic() - t
        return idx, timings

    # 1. proxy (everything else reads the small file: much faster)
    t = time.monotonic()
    proxy = workdir / "proxy.mp4"
    make_proxy(src, proxy, pr.duration, lambda f: progress(0.02 + 0.28 * f, "Making a preview copy"), should_cancel,
               hdr=pr.hdr)
    timings["proxy"] = time.monotonic() - t
    check()
    t = time.monotonic()
    best_still(proxy, workdir / "thumb.jpg", pr.duration)
    timings["thumbs"] = time.monotonic() - t

    # 2. visual signals
    progress(0.32, "Looking at every shot")
    t = time.monotonic()
    frames, _w, _h = _frames_gray(proxy, pr.duration)
    st = frame_stats(frames)
    cuts = detect_cuts(st, pr.duration)
    timings["visual"] = time.monotonic() - t
    check()
    progress(0.45, "Finding faces")
    t = time.monotonic()
    faces = detect_faces(proxy, pr.duration)
    timings["faces"] = time.monotonic() - t
    check()
    progress(0.5, "Recognising people")
    t = time.monotonic()
    from .people import detect_people
    try:
        idx.people = detect_people(proxy, pr.duration, should_cancel)
    except ff.Canceled:
        raise
    except Exception:  # noqa: BLE001 - who's who is a bonus; the clip is usable without it
        log.exception("people detection failed")
    timings["people"] = time.monotonic() - t
    check()

    # 3. audio + speech
    words, sentences, sil, db = [], [], [], np.array([-90.0])
    if pr.has_audio:
        t = time.monotonic()
        pcm, sr = audio_envelope(proxy, pr.duration)
        db = rms_db(pcm, sr)
        sil = silences(db)
        idx.loudness = integrated_loudness(proxy, pr.duration)
        timings["audio"] = time.monotonic() - t
        check()
        voiced = float((db > -38).mean()) if db.size else 0.0
        if voiced > 0.08:
            progress(0.55, "Transcribing speech")
            t = time.monotonic()
            from .transcribe import transcribe
            tr = transcribe(pcm, pr.duration, lambda f: progress(0.55 + 0.4 * f, "Transcribing speech"),
                            should_cancel)
            timings["transcribe"] = time.monotonic() - t
            # drop low-confidence hallucinations on music/noise
            words = [w for w in tr["words"] if w["p"] >= 0.15]
            sentences = tr["sentences"] if words else []
            idx.language = tr["language"] if words else ""
    idx.words = [Word(w=w["w"], s=float(w["s"]), e=float(w["e"]), p=float(w["p"])) for w in words]
    idx.sentences = [Sentence(s=float(x["s"]), e=float(x["e"]), text=x["text"]) for x in sentences]
    idx.silences = sil
    speech_time = sum(w["e"] - w["s"] for w in words)
    idx.speech_ratio = round(speech_time / pr.duration, 3) if pr.duration else 0.0

    # 4. shots with quality signals
    bounds = cuts + [pr.duration]
    shots = []
    for s, e in zip(bounds, bounds[1:]):
        lo, hi = int(s * SAMPLE_FPS), max(int(s * SAMPLE_FPS) + 1, int(e * SAMPLE_FPS))
        sl = slice(lo, min(hi, len(frames)))
        sh_shift = st["shift"][sl]
        # shake = jitter of the global motion (second difference), not smooth pans
        jitter = float(np.abs(np.diff(sh_shift, n=2, axis=0)).mean()) if len(sh_shift) > 3 else 0.0
        fs = [f for f in faces if s <= f[0] < e]
        n_samples = max(1, int(e - s))
        ws = [w for w in words if w["e"] > s and w["s"] < e]
        shot_db = db[int(s / 0.05):max(int(s / 0.05) + 1, int(e / 0.05))] if db.size > 1 else np.array([-90.0])
        shots.append(Shot(
            start=round(s, 3), end=round(e, 3),
            sharpness=round(float(np.median(st["sharp"][sl])) if len(st["sharp"][sl]) else 0.0, 2),
            brightness=round(float(np.median(st["bright"][sl])) if len(st["bright"][sl]) else 0.5, 3),
            motion=round(min(1.0, float(np.mean(st["diff"][sl])) * 12) if len(st["diff"][sl]) else 0.0, 3),
            shake=round(jitter, 3),
            faces=round(min(1.0, len(fs) / n_samples), 3),
            face_x=round(float(np.median([f[1] for f in fs])), 3) if fs else None,
            face_y=round(float(np.median([f[2] for f in fs])), 3) if fs else None,
            speech=round(min(1.0, sum(w["e"] - w["s"] for w in ws) / max(0.1, e - s)), 3),
            loudness=round(float(np.percentile(shot_db, 90)), 1),
        ))
    score_shots(shots)
    idx.shots = shots
    flags = set()
    for f in ("blurry", "shaky", "dark"):
        share = sum(sh.duration for sh in shots if f in sh.flags) / max(0.1, pr.duration)
        if share > 0.5:
            flags.add(f)
    if idx.speech_ratio >= 0.35:
        flags.add("speech")
    if not pr.has_audio:
        flags.add("no audio")
    idx.flags = sorted(flags)
    progress(1.0, "Ready")
    return idx, {k: round(v, 2) for k, v in timings.items()}


def ffmpeg_version() -> str:
    try:
        out = subprocess.run([settings.ffmpeg, "-version"], capture_output=True, text=True, timeout=10).stdout
        return out.splitlines()[0] if out else ""
    except OSError:
        return ""
