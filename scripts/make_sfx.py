"""The sound-effect library, synthesised from scratch so every sound is ours to ship (no licences to track). Short-form
editors put a whoosh on cuts, a pop on popups and a ding on a payoff; the AI can place any of these at any moment.

    .venv/bin/python scripts/make_sfx.py
"""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

SR = 48000
OUT = Path(__file__).resolve().parents[1] / "assets" / "sfx"
rng = np.random.default_rng(7)


def t(sec: float) -> np.ndarray:
    return np.arange(int(sec * SR)) / SR


def env(n: int, attack: float, decay: float) -> np.ndarray:
    x = np.arange(n) / SR
    return np.minimum(x / max(attack, 1e-4), 1) * np.exp(-x / decay)


def noise(sec: float) -> np.ndarray:
    return rng.standard_normal(int(sec * SR))


def bandpass(x: np.ndarray, lo: np.ndarray | float, hi: np.ndarray | float) -> np.ndarray:
    """A moving band-pass, frame by frame in the frequency domain."""
    n, hop = 1024, 256
    lo = np.broadcast_to(lo, x.shape)
    hi = np.broadcast_to(hi, x.shape)
    out = np.zeros(len(x) + n)
    win = np.hanning(n)
    freqs = np.fft.rfftfreq(n, 1 / SR)
    for i in range(0, len(x) - 1, hop):
        seg = np.zeros(n)
        chunk = x[i:i + n]
        seg[: len(chunk)] = chunk
        spec = np.fft.rfft(seg * win)
        k = min(i + n // 2, len(x) - 1)
        spec *= (freqs >= lo[k]) & (freqs <= hi[k])
        out[i:i + n] += np.fft.irfft(spec) * win
    return out[: len(x)] / 1.5


def sweep(f0: float, f1: float, sec: float, kind: str = "exp") -> np.ndarray:
    tt = t(sec)
    f = f0 * (f1 / f0) ** (tt / sec) if kind == "exp" else f0 + (f1 - f0) * tt / sec
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


def bell(f: float, sec: float = 1.2, decay: float = .35) -> np.ndarray:
    tt = t(sec)
    y = sum(a * np.sin(2 * np.pi * f * m * tt) * np.exp(-tt / (decay / m ** .5))
            for m, a in ((1, 1), (2.01, .5), (3.02, .25), (4.2, .12)))
    return y * np.minimum(tt / .002, 1)


def seq(*parts: tuple[float, np.ndarray], sec: float) -> np.ndarray:
    out = np.zeros(int(sec * SR))
    for at, x in parts:
        i = int(at * SR)
        n = min(len(x), len(out) - i)
        out[i:i + n] += x[:n]
    return out


def whoosh(sec: float = .55, lo: float = 300, hi: float = 5000) -> np.ndarray:
    n = int(sec * SR)
    shape = np.sin(np.pi * np.arange(n) / n) ** 2
    centre = lo * (hi / lo) ** (np.sin(np.pi * np.arange(n) / n))
    return bandpass(noise(sec), centre * .6, centre * 1.5) * shape * 2.2


def pop() -> np.ndarray:
    return sweep(900, 180, .09) * env(int(.09 * SR), .001, .03)


def click(f: float = 2400) -> np.ndarray:
    return (np.sin(2 * np.pi * f * t(.03)) + noise(.03) * .4) * env(int(.03 * SR), .0005, .006)


def thud(f: float = 60, sec: float = .8) -> np.ndarray:
    return sweep(f * 3, f, sec) * env(int(sec * SR), .002, sec / 4)


SOUNDS = {
    "whoosh": ("fast air past the mic: cuts, slides", lambda: whoosh()),
    "whoosh_long": ("a long sweep: big transitions", lambda: whoosh(1.1, 200, 4000)),
    "swipe": ("a short flick: popups sliding in", lambda: whoosh(.22, 900, 7000)),
    "pop": ("a clean bubble pop: text and popups", pop),
    "click": ("a soft UI click: buttons", click),
    "tick": ("a small tick: lists, counters", lambda: click(3400) * .7),
    "ding": ("a bright bell: a point lands", lambda: bell(1320)),
    "success": ("two rising bell notes: a win", lambda: seq((0, bell(880, .8)), (.11, bell(1320, 1.1)), sec=1.3)),
    "cash": ("a register ching: money", lambda: seq((0, click(1800)), (.05, click(2600)), (.1, bell(2100, .8, .22)), (.13, bell(3150, .7, .18) * .6), sec=1.0)),
    "notification": ("a phone notification", lambda: seq((0, bell(1046, .4, .1)), (.1, bell(1568, .5, .12)), sec=.7)),
    "riser": ("tension rising into a reveal", lambda: (sweep(200, 2400, 1.8) * .4 + bandpass(noise(1.8), 500, 7000) * .6) * (np.arange(int(1.8 * SR)) / (1.8 * SR)) ** 2.2),
    "boom": ("a deep cinematic hit", lambda: thud(45, 1.4) * 1.4 + bandpass(noise(1.4), 40, 400) * env(int(1.4 * SR), .002, .25) * .8),
    "impact": ("a tight punchy hit", lambda: thud(70, .5) + bandpass(noise(.5), 800, 6000) * env(int(.5 * SR), .001, .03) * .7),
    "bass_drop": ("a falling sub drop", lambda: sweep(160, 32, 1.2) * env(int(1.2 * SR), .005, .55)),
    "glitch": ("digital stutter", lambda: np.sign(np.sin(2 * np.pi * 110 * t(.35))) * (np.sin(2 * np.pi * 23 * t(.35)) > 0) * .4 + bandpass(noise(.35), 2000, 9000) * .4),
    "camera": ("a shutter: photos and freeze frames", lambda: seq((0, click(1500)), (.07, click(1100)), sec=.2)),
    "typing": ("keys tapping", lambda: seq(*[(i * .085 + rng.uniform(0, .02), click(rng.uniform(1400, 2400)) * .7) for i in range(7)], sec=.75)),
    "buzzer": ("a wrong-answer buzz", lambda: (np.sign(np.sin(2 * np.pi * 150 * t(.55))) * .4 + np.sign(np.sin(2 * np.pi * 153 * t(.55))) * .3) * env(int(.55 * SR), .005, .4)),
    "heartbeat": ("two low thumps", lambda: seq((0, thud(55, .3)), (.26, thud(50, .32) * .8), sec=.75)),
    "record_scratch": ("the record stops", lambda: bandpass(noise(.4), 300, 3500) * np.abs(np.sin(2 * np.pi * 9 * t(.4))) * 1.5),
}


def main() -> None:
    OUT.mkdir(exist_ok=True)
    manifest = []
    for name, (desc, make) in SOUNDS.items():
        y = np.asarray(make(), dtype=np.float64)
        y = y / (np.abs(y).max() + 1e-9) * .85
        fade = min(len(y) // 8, int(.01 * SR))
        y[-fade:] *= np.linspace(1, 0, fade)
        pcm = (y * 32767).astype("<i2")
        with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        manifest.append({"id": name, "file": f"{name}.wav", "description": desc, "seconds": round(len(y) / SR, 2)})
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"{len(manifest)} sounds -> {OUT}")


if __name__ == "__main__":
    main()
