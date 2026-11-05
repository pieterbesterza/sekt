"""Who is on screen, and where their head is, through a clip.

Faces are found with YuNet and recognised with SFace (both OpenCV models, a few MB of ONNX, CPU only). Detections
are linked into tracks from frame to frame (a track ends at a scene cut or when the face is gone for a second), each
track gets a face fingerprint (SFace embedding, averaged over its clearest frames), and tracks with matching
fingerprints become one person. Across clips, people are matched the same way (`project_people`), so "Samir" in
clip 1 is the same "Samir" in clip 3.

What this enables: "pause on each person", "a name tag that follows his head", "zoom in on her when she talks".
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

import numpy as np

from ..config import ROOT, settings
from ..plan.footage import AssetIndex, FaceTrack, Person
from . import ffmpeg as ff

log = logging.getLogger(__name__)

SAMPLE_FPS = 4.0
DET_W = 640  # detection width (YuNet works on any size; 640 finds faces down to ~3% of the frame)
MIN_SCORE = 0.7
SAME_PERSON = 0.42  # SFace cosine similarity; OpenCV's published threshold for "same identity" is 0.363
MODELS = {"yunet": "face_detection_yunet_2023mar.onnx", "sface": "face_recognition_sface_2021dec.onnx"}


def model_path(name: str) -> Path | None:
    """The model file: baked into the image at /opt/models, or downloaded to data/models when running locally."""
    for d in (Path("/opt/models"), settings.data_dir / "models", ROOT / "data" / "models"):
        for fn in (MODELS[name], f"{name}.onnx"):
            if (d / fn).exists():
                return d / fn
    return None


def available() -> bool:
    return model_path("yunet") is not None and model_path("sface") is not None


def _frames(path: Path, duration: float):
    """BGR frames at SAMPLE_FPS, DET_W wide, as (time, frame)."""
    r = ff.run([settings.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                "-of", "json", str(path)], timeout=30)
    info = json.loads(r.stdout or b"{}").get("streams", [{}])[0]
    w, h = info.get("width", 16), info.get("height", 9)
    W = min(DET_W, w if w % 2 == 0 else w - 1)
    H = int(round(W * h / max(1, w) / 2)) * 2
    r = ff.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(path), "-vf",
                f"fps={SAMPLE_FPS},scale={W}:{H}", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
               timeout=max(120, int(duration * 4)))
    raw = np.frombuffer(r.stdout, dtype=np.uint8)
    n = raw.size // (W * H * 3)
    for i in range(n):
        yield (i + 0.5) / SAMPLE_FPS, raw[i * W * H * 3:(i + 1) * W * H * 3].reshape(H, W, 3)


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


class _Track:
    def __init__(self, t: float, box: np.ndarray):
        self.pts: list[list[float]] = []
        self.feats: list[tuple[float, np.ndarray]] = []  # (quality, embedding): the 3 clearest frames
        self.last_t = t
        self.last_box = box

    def add(self, t: float, box: np.ndarray, W: int, H: int) -> None:
        x, y, w, h = (float(v) for v in box[:4])
        self.pts.append([round(t, 2), round((x + w / 2) / W, 4), round((y + h / 2) / H, 4), round(w / W, 4),
                         round(h / H, 4)])
        self.last_t, self.last_box = t, box


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    ix = max(0.0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0.0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return float(inter / max(1e-6, aw * ah + bw * bh - inter))


def detect_people(path: Path, duration: float, should_cancel=lambda: False) -> list[Person] | None:
    """The people in one clip with their head tracks (times in source seconds, positions 0..1 of the frame).
    None when the face models aren't installed, so callers can tell "nobody" from "didn't look"."""
    if not available():
        log.warning("face models missing: people detection skipped")
        return None
    import cv2

    det = rec = None
    tracks: list[_Track] = []
    done: list[_Track] = []
    prev_small = None
    W = H = 0
    for t, fr in _frames(path, duration):
        if should_cancel():
            raise ff.Canceled()
        if det is None:
            H, W = fr.shape[:2]
            det = cv2.FaceDetectorYN.create(str(model_path("yunet")), "", (W, H), MIN_SCORE)
            rec = cv2.FaceRecognizerSF.create(str(model_path("sface")), "")
        small = cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), (64, 36)).astype(np.float32)
        cut = prev_small is not None and float(np.mean(np.abs(small - prev_small))) > 28  # a new shot: new tracks
        prev_small = small
        if cut:
            done += tracks
            tracks = []
        _, faces = det.detect(fr)
        faces = [] if faces is None else sorted(faces, key=lambda f: -f[2] * f[3])
        # tracks that lost their face for over a second are finished
        still = [tr for tr in tracks if t - tr.last_t <= 1.0]
        done += [tr for tr in tracks if t - tr.last_t > 1.0]
        tracks = still
        free = list(tracks)
        for f in faces:
            if f[2] < W * 0.025:  # a face in the far background
                continue
            best = max(free, key=lambda tr: _iou(tr.last_box, f), default=None)
            near = best is not None and (_iou(best.last_box, f) > 0.15 or np.hypot(
                (best.last_box[0] + best.last_box[2] / 2) - (f[0] + f[2] / 2),
                (best.last_box[1] + best.last_box[3] / 2) - (f[1] + f[3] / 2)) < 0.7 * max(f[2], best.last_box[2]))
            if near:
                tr = best
                free.remove(tr)
            else:
                tr = _Track(t, f)
                tracks.append(tr)
            tr.add(t, f, W, H)
            quality = float(f[2] * f[3] * f[14])
            if len(tr.feats) < 3 or quality > min(q for q, _ in tr.feats):
                try:
                    feat = rec.feature(rec.alignCrop(fr, f)).flatten()
                except cv2.error:
                    continue
                tr.feats = sorted(tr.feats + [(quality, _unit(feat))], key=lambda x: -x[0])[:3]
    done += tracks
    good = [tr for tr in done if len(tr.pts) >= 3 and tr.feats]  # under ~0.75 s: a passer-by or a false hit
    # tracks -> people: greedily, longest track first, joined to the most similar person above the threshold
    people: list[dict] = []
    for tr in sorted(good, key=lambda x: -len(x.pts)):
        emb = _unit(np.mean([f for _, f in tr.feats], axis=0))
        match = max(people, key=lambda p: float(p["emb"] @ emb), default=None)
        if match is not None and float(match["emb"] @ emb) >= SAME_PERSON:
            match["tracks"].append(tr)
            match["emb"] = _unit(match["emb"] * len(match["tracks"]) + emb)
        else:
            people.append({"emb": emb, "tracks": [tr]})
    out: list[Person] = []
    for p in sorted(people, key=lambda p: min(tr.pts[0][0] for tr in p["tracks"])):
        trs = sorted(p["tracks"], key=lambda tr: tr.pts[0][0])
        out.append(Person(
            id=f"p{len(out) + 1}",
            tracks=[FaceTrack(start=tr.pts[0][0] - 0.5 / SAMPLE_FPS, end=tr.pts[-1][0] + 0.5 / SAMPLE_FPS,
                              pts=tr.pts) for tr in trs],
            emb=[round(float(v), 4) for v in p["emb"]],
        ))
    return out


def project_people(assets: list[AssetIndex]) -> dict[tuple[str, str], str]:
    """(asset_id, clip person id) -> project-wide person id ("P1", "P2" …), matching faces across clips. People are
    numbered in the order they first appear in the footage."""
    groups: list[dict] = []
    out: dict[tuple[str, str], str] = {}
    for a in assets:
        for p in a.people or []:
            emb = _unit(np.array(p.emb, dtype=np.float32))
            best = max(groups, key=lambda g: float(g["emb"] @ emb), default=None)
            if best is not None and float(best["emb"] @ emb) >= SAME_PERSON and \
                    not any(m[0] == a.asset_id for m in best["members"]):  # two people in one clip stay two
                best["members"].append((a.asset_id, p.id))
                best["emb"] = _unit(best["emb"] * (len(best["members"]) - 1) + emb)
            else:
                groups.append({"emb": emb, "members": [(a.asset_id, p.id)]})
    for i, g in enumerate(groups):
        for m in g["members"]:
            out[m] = f"P{i + 1}"
    return out


def head_at(person: Person, t: float) -> tuple[float, float, float, float] | None:
    """(cx, cy, w, h) of the head at source time t, interpolated between samples; None when off screen."""
    for tr in person.tracks:
        if tr.start <= t <= tr.end:
            ts = [p[0] for p in tr.pts]
            if t <= ts[0]:
                return tuple(tr.pts[0][1:5])  # type: ignore[return-value]
            if t >= ts[-1]:
                return tuple(tr.pts[-1][1:5])  # type: ignore[return-value]
            return tuple(float(np.interp(t, ts, [p[k] for p in tr.pts])) for k in range(1, 5))  # type: ignore
    return None


def best_moment(person: Person, start: float, end: float) -> float | None:
    """The source time in [start, end] where this person's face is biggest and steadiest: the frame to pause on."""
    best, score = None, -1.0
    for tr in person.tracks:
        pts = [p for p in tr.pts if start + 0.3 <= p[0] <= end - 0.1]
        for i, p in enumerate(pts):
            # prefer a large face that isn't moving (compared with its neighbours)
            nb = pts[max(0, i - 1):i + 2]
            move = max(abs(q[1] - p[1]) + abs(q[2] - p[2]) for q in nb)
            s = p[3] * (1.0 - min(0.8, move * 8)) + 0.002 * min(3.0, p[0] - tr.start)
            if s > score:
                best, score = p[0], s
    return best
