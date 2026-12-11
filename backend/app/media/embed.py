"""Visual search: a small CLIP model (ViT-B/32, int8 ONNX) that puts frames and words in the same space, on the CPU.

At analysis every shot gets 2-4 frame vectors (Shot.vis). The agent's find_visual tool then finds "the shot with the
dog", a calmer or brighter take of a shot, or near-duplicates, with no API cost. The models are baked into the image at
/opt/models (Dockerfile), like the face models; locally they live in data/models.

Vectors are stored L2-normalised and quantised to int8 (512 bytes, base64), so the footage index stays small.
"""
from __future__ import annotations

import base64
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from ..config import settings
from ..plan.footage import AssetIndex, FootageIndex, Shot

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[3]
FILES = {"vision": "clip-vision.onnx", "text": "clip-text.onnx", "tokenizer": "clip-tokenizer.json"}
SIZE = 224
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], dtype=np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], dtype=np.float32)
CONTEXT = 77  # CLIP's text length
MAX_FRAMES_PER_CLIP = 240
DIM = 512


def model_file(kind: str) -> Path | None:
    for d in (Path("/opt/models"), settings.data_dir / "models", ROOT / "data" / "models"):
        if (d / FILES[kind]).exists():
            return d / FILES[kind]
    return None


class Embedder(Protocol):
    def images(self, frames: list[np.ndarray]) -> np.ndarray: ...  # (n, 224, 224, 3) uint8 RGB -> (n, DIM) unit

    def text(self, query: str) -> np.ndarray: ...  # -> (DIM,) unit


class ClipEmbedder:
    """Loads each half of the model on first use: the API process only ever needs the text half."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._vision = self._text = self._tok = None

    def _session(self, kind: str):  # noqa: ANN202
        import onnxruntime as ort  # noqa: PLC0415 - heavy, and only some requests need it

        path = model_file(kind)
        if path is None:
            raise RuntimeError(f"the {kind} model isn't installed")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        return ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])

    def images(self, frames: list[np.ndarray]) -> np.ndarray:
        with self._lock:
            if self._vision is None:
                self._vision = self._session("vision")
        x = (np.stack(frames).astype(np.float32) / 255.0 - MEAN) / STD
        out = []
        for i in range(0, len(x), 16):
            out.append(self._vision.run(["image_embeds"], {"pixel_values": x[i:i + 16].transpose(0, 3, 1, 2)})[0])
        return _unit(np.concatenate(out))

    def text(self, query: str) -> np.ndarray:
        with self._lock:
            if self._text is None:
                from tokenizers import Tokenizer  # noqa: PLC0415

                tok_path = model_file("tokenizer")
                if tok_path is None:
                    raise RuntimeError("the text tokenizer isn't installed")
                self._tok = Tokenizer.from_file(str(tok_path))
                self._text = self._session("text")
        ids = self._tok.encode(query.lower()).ids[:CONTEXT]
        if ids and ids[-1] != 49407:  # truncated: keep the end-of-text token CLIP pools on
            ids[-1] = 49407
        vec = self._text.run(["text_embeds"], {"input_ids": np.array([ids], dtype=np.int64)})[0]
        return _unit(vec)[0]


_backend: Embedder | None = None


def backend() -> Embedder:
    global _backend
    if _backend is None:
        _backend = ClipEmbedder()
    return _backend


def set_backend(e: Embedder | None) -> None:
    """Tests swap in a fake embedder."""
    global _backend
    _backend = e


def available() -> bool:
    if _backend is not None and not isinstance(_backend, ClipEmbedder):
        return True
    return all(model_file(k) is not None for k in FILES)


# ---------------------------------------------------------------- vectors <-> text

def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32)
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-8)


def pack(v: np.ndarray) -> str:
    q = np.clip(np.round(_unit(v) * 127), -127, 127).astype(np.int8)
    return base64.b64encode(q.tobytes()).decode()


def unpack(s: str) -> np.ndarray:
    return _unit(np.frombuffer(base64.b64decode(s), dtype=np.int8).astype(np.float32))


def shot_vectors(shot: Shot) -> np.ndarray | None:
    if not shot.vis:
        return None
    try:
        return np.stack([unpack(s) for s in shot.vis])
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------- analysis

def frame_times(shot: Shot) -> list[float]:
    """2 frames for a short shot, 3 for a medium one, 4 for a long one, away from the cut points."""
    n = 2 if shot.duration < 3 else 3 if shot.duration < 8 else 4
    return [shot.start + shot.duration * (k + 1) / (n + 1) for k in range(n)]


def grab(src: Path, t: float) -> np.ndarray | None:
    """One frame, resized and centre-cropped to 224x224 RGB, the way CLIP was trained."""
    vf = f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=increase:flags=bicubic,crop={SIZE}:{SIZE}"
    cmd = [settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-ss", f"{max(0.0, t):.2f}", "-i", str(src),
           "-frames:v", "1", "-vf", vf, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        r = subprocess.run(cmd, check=True, timeout=60, capture_output=True)
    except (subprocess.SubprocessError, OSError):
        return None
    if len(r.stdout) != SIZE * SIZE * 3:
        return None
    return np.frombuffer(r.stdout, dtype=np.uint8).reshape(SIZE, SIZE, 3)


def embed_asset(idx: AssetIndex, src: Path, deadline: float | None = None,
                grab_frame: Callable[[Path, float], np.ndarray | None] = grab) -> bool:
    """Fill shot.vis for every shot of a clip in place. False when it couldn't (no model, no frames, out of time)."""
    if idx.kind not in ("video", "image") or not idx.shots or not available():
        return False
    plan: list[tuple[int, float]] = []
    for i, sh in enumerate(idx.shots):
        times = [sh.start] if idx.kind == "image" else frame_times(sh)
        plan += [(i, min(t, max(0.0, idx.duration - 0.05))) for t in times]
    if len(plan) > MAX_FRAMES_PER_CLIP:  # a very long clip: one frame from the middle of each shot
        plan = [(i, (sh.start + sh.end) / 2) for i, sh in enumerate(idx.shots)]
        plan = plan[::-(-len(plan) // MAX_FRAMES_PER_CLIP)]
    frames: list[np.ndarray] = []
    owners: list[int] = []
    for i, t in plan:
        if deadline is not None and time.monotonic() > deadline:
            return False
        f = grab_frame(src, t)
        if f is not None:
            frames.append(f)
            owners.append(i)
    if not frames:
        return False
    vecs = backend().images(frames)
    by_shot: dict[int, list[str]] = {}
    for i, v in zip(owners, vecs):
        by_shot.setdefault(i, []).append(pack(v))
    for i, sh in enumerate(idx.shots):
        sh.vis = by_shot.get(i, [])
    return True


# ---------------------------------------------------------------- search

PREFERS = ("similar", "calmer", "busier", "brighter", "darker", "duplicates")
DUPLICATE = 0.92  # image-to-image cosine above which two shots look the same


def _ref_shot(index: FootageIndex, aid: str, t: float) -> tuple[str, Shot]:
    a = index.get(aid)
    shot = next((s for s in a.shots if s.start <= t <= s.end), None) or min(a.shots, key=lambda s: abs(s.start - t))
    return a.asset_id, shot


def search(index: FootageIndex, *, query: str = "", like: tuple[str, float] | None = None, prefer: str = "similar",
           limit: int = 8) -> dict:
    """Rank this project's shots. query: words (text-to-image). like: (asset_id, source second) of a shot to compare
    against; prefer says how the answer should differ from it."""
    prefer = prefer if prefer in PREFERS else "similar"
    shots = [(a.asset_id, s, v) for a in index.ordered() if a.kind in ("video", "image")
             for s in a.shots if (v := shot_vectors(s)) is not None]
    if not shots:
        return {"results": [], "note": "no visual index for this footage yet"}
    tvec = backend().text(query) if query.strip() else None
    ref = None
    if like is not None:
        raid, rshot = _ref_shot(index, *like)
        rv = shot_vectors(rshot)
        if rv is None:
            raise ValueError("that shot has no visual index yet")
        ref = (raid, rshot, _unit(rv.mean(axis=0)))
    if tvec is None and ref is None:
        if prefer != "duplicates":
            raise ValueError("give a query, or like:{asset_id,time} of a shot to compare with")
        return {"duplicates": _all_duplicates(shots, limit)}
    scored = []
    for aid, s, v in shots:
        if ref is not None and aid == ref[0] and abs(s.start - ref[1].start) < 1e-6:
            continue
        score, extra = 0.0, {}
        if tvec is not None:
            words = text_match(float((v @ tvec).max()))
            score += words * 2
            extra["words_match"] = round(words, 2)
        if ref is not None:
            sim = float(_unit(v.mean(axis=0)) @ ref[2])
            extra["looks_like"] = round(sim, 2)
            r = ref[1]
            if prefer == "duplicates":
                if sim < DUPLICATE:
                    continue
            elif prefer == "calmer":
                if s.motion >= r.motion - 0.03:
                    continue
                sim += 0.5 * (r.motion - s.motion)
            elif prefer == "busier":
                if s.motion <= r.motion + 0.03:
                    continue
                sim += 0.5 * (s.motion - r.motion)
            elif prefer == "brighter":
                if s.brightness <= r.brightness + 0.04:
                    continue
                sim += 0.8 * (s.brightness - r.brightness)
            elif prefer == "darker":
                if s.brightness >= r.brightness - 0.04:
                    continue
                sim += 0.8 * (r.brightness - s.brightness)
            score += sim
        elif prefer in ("calmer", "busier", "brighter", "darker"):  # words only: lean the ranking that way
            score += {"calmer": -s.motion, "busier": s.motion, "brighter": s.brightness, "darker": -s.brightness}[prefer] * .3
        score += 0.05 * s.score  # a sharp, steady shot wins a tie
        scored.append((score, aid, s, extra))
    scored.sort(key=lambda x: -x[0])
    out: dict = {"results": [{"asset_id": aid, "start": round(s.start, 2), "end": round(s.end, 2), **extra,
                              "quality": round(s.score, 2), "motion": round(s.motion, 2),
                              "brightness": round(s.brightness, 2), "desc": s.desc}
                             for _sc, aid, s, extra in scored[:max(1, min(limit, 20))]]}
    if tvec is not None:
        out["note"] = "words_match under 0.3: probably not in the footage. Say so rather than use a weak match."
    return out


def text_match(cos: float) -> float:
    """CLIP's text-to-frame cosines sit in a narrow band: about 0.21 for unrelated, 0.27+ for a clear match."""
    return max(0.0, min(1.0, (cos - 0.21) / 0.08))


def _all_duplicates(shots: list, limit: int) -> list[dict]:
    means = np.stack([_unit(v.mean(axis=0)) for _a, _s, v in shots])
    sims = means @ means.T
    pairs = []
    for i in range(len(shots)):
        for j in range(i + 1, len(shots)):
            if sims[i, j] >= DUPLICATE:
                pairs.append((float(sims[i, j]), i, j))
    pairs.sort(key=lambda x: -x[0])
    out = []
    for sim, i, j in pairs[:max(1, min(limit, 20))]:
        (a1, s1, _), (a2, s2, _) = shots[i], shots[j]
        out.append({"same_look": round(sim, 3), "a": [a1, round(s1.start, 2), round(s1.end, 2), round(s1.score, 2)],
                    "b": [a2, round(s2.start, 2), round(s2.end, 2), round(s2.score, 2)]})
    return out
