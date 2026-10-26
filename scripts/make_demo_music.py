"""Synthesise three original demo music tracks (numpy only) so the app has licence-clean music out of the box.

These are demo-grade. Replace or add real royalty-free tracks in assets/music/ and run
`.venv/bin/python -m app.music` (from backend/) to index them.

Usage: .venv/bin/python scripts/make_demo_music.py
"""
from __future__ import annotations

import json
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT = Path(__file__).resolve().parents[1] / "assets" / "music"
rng = np.random.default_rng(7)

NOTE = {"C": 0, "C#": 1, "D": 2, "D#": 3, "E": 4, "F": 5, "F#": 6, "G": 7, "G#": 8, "A": 9, "A#": 10, "B": 11}


def hz(name: str, octave: int) -> float:
    return 440.0 * 2 ** ((NOTE[name] + 12 * (octave + 1) - 69) / 12)


def chord(root: str, octave: int, kind: str) -> list[float]:
    ints = {"maj": [0, 4, 7], "min": [0, 3, 7], "maj7": [0, 4, 7, 11], "min7": [0, 3, 7, 10], "sus2": [0, 2, 7]}[kind]
    base = NOTE[root] + 12 * (octave + 1)
    return [440.0 * 2 ** ((base + i - 69) / 12) for i in ints]


def env(n: int, a: float, d: float, s: float, r: float) -> np.ndarray:
    a_n, d_n, r_n = int(a * SR), int(d * SR), int(r * SR)
    sus_n = max(0, n - a_n - d_n - r_n)
    e = np.concatenate([np.linspace(0, 1, max(1, a_n)), np.linspace(1, s, max(1, d_n)), np.full(sus_n, s),
                        np.linspace(s, 0, max(1, r_n))])
    return e[:n] if e.size >= n else np.pad(e, (0, n - e.size))


def additive(f: float, n: int, harmonics: int = 10, rolloff: float = 1.0, detune: float = 0.0) -> np.ndarray:
    t = np.arange(n) / SR
    out = np.zeros(n)
    for k in range(1, harmonics + 1):
        if f * k > SR / 2.2:
            break
        out += np.sin(2 * np.pi * f * k * t * (1 + detune * rng.uniform(-1, 1))) / k ** rolloff
    return out / 1.8


def lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    X = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(x.size, 1 / SR)
    X *= 1 / np.sqrt(1 + (freqs / cutoff) ** 4)
    return np.fft.irfft(X, n=x.size)


def highpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    X = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(x.size, 1 / SR)
    X *= 1 / np.sqrt(1 + (cutoff / np.maximum(freqs, 1)) ** 4)
    return np.fft.irfft(X, n=x.size)


def reverb(x: np.ndarray, seconds: float = 1.8, mix: float = 0.25) -> np.ndarray:
    n = int(seconds * SR)
    ir = rng.standard_normal(n) * np.exp(-np.linspace(0, 7, n))
    ir = lowpass(ir, 6000)
    size = x.size + n
    wet = np.fft.irfft(np.fft.rfft(x, size) * np.fft.rfft(ir, size), n=size)[: x.size]
    wet /= np.abs(wet).max() + 1e-9
    return x * (1 - mix) + wet * mix * np.abs(x).max()


def place(buf: np.ndarray, sig: np.ndarray, at: float, gain: float = 1.0) -> None:
    i = int(at * SR)
    if i >= buf.size:
        return
    j = min(buf.size, i + sig.size)
    buf[i:j] += sig[: j - i] * gain


def kick(punch: float = 1.0) -> np.ndarray:
    n = int(0.45 * SR)
    t = np.arange(n) / SR
    f = 45 + 110 * np.exp(-t * 28)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * np.exp(-t * 7) * punch + 0.3 * rng.standard_normal(n) * np.exp(-t * 200)


def snare(tone: float = 190) -> np.ndarray:
    n = int(0.3 * SR)
    t = np.arange(n) / SR
    noise = highpass(rng.standard_normal(n), 1500) * np.exp(-t * 18)
    return 0.6 * noise + 0.4 * np.sin(2 * np.pi * tone * t) * np.exp(-t * 25)


def hat(open_: bool = False) -> np.ndarray:
    n = int((0.25 if open_ else 0.05) * SR)
    t = np.arange(n) / SR
    return highpass(rng.standard_normal(n), 7000) * np.exp(-t * (12 if open_ else 80)) * 0.5


def master(stems: list[np.ndarray], fade_in: float, fade_out: float) -> np.ndarray:
    mix = np.sum(stems, axis=0)
    mix = np.tanh(mix / (np.percentile(np.abs(mix), 99.5) + 1e-9) * 0.9)  # soft clip / glue
    n = mix.size
    mix[: int(fade_in * SR)] *= np.linspace(0, 1, int(fade_in * SR))
    mix[n - int(fade_out * SR):] *= np.linspace(1, 0, int(fade_out * SR))
    return mix * 0.89


def write(name: str, left: np.ndarray, right: np.ndarray) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    data = np.stack([left, right], axis=1)
    data = (np.clip(data, -1, 1) * 32000).astype(np.int16)
    with wave.open(str(OUT / name), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())


def stereo(x: np.ndarray, width: float = 0.003) -> tuple[np.ndarray, np.ndarray]:
    d = int(width * SR)
    return x, np.concatenate([np.zeros(d), x[:-d]]) if d else x


# ------------------------------------------------------------------ track 1: upbeat

def upbeat() -> None:
    bpm, bars = 118, 32
    beat = 60 / bpm
    total = bars * 4 * beat + 2.0
    n = int(total * SR)
    prog = [("C", "maj"), ("G", "maj"), ("A", "min"), ("F", "maj")]
    drums, bass, pad, pluck = (np.zeros(n) for _ in range(4))
    pump = np.ones(n)
    for bar in range(bars):
        root, kind = prog[bar % 4]
        t_bar = bar * 4 * beat
        intro, outro = bar < 4, bar >= bars - 2
        for b in range(4):
            t = t_bar + b * beat
            if not intro:
                place(drums, kick(), t, 0.9)
                i = int(t * SR)
                k = int(beat * 0.6 * SR)
                pump[i:i + k] = np.minimum(pump[i:i + k], 0.35 + 0.65 * np.linspace(0, 1, min(k, n - i)))
            if b in (1, 3) and not intro:
                place(drums, snare(), t, 0.55)
            for h in range(2):
                place(drums, hat(open_=(h == 1 and b % 2 == 1)), t + h * beat / 2, 0.35 if h else 0.25)
        # pad: whole bar chord
        nb = int(4 * beat * SR)
        sig = sum(additive(f, nb, 14, 1.0, 0.002) for f in chord(root, 4, kind))
        place(pad, sig * env(nb, 0.05, 0.3, 0.8, 0.2), t_bar, 0.22)
        # bass: 8th notes on the root, octave jump on offbeats
        for e in range(8):
            if intro and e % 2:
                continue
            f = hz(root, 2) * (2 if e % 2 else 1)
            ne = int(beat / 2 * SR)
            place(bass, additive(f, ne, 6, 1.4) * env(ne, 0.005, 0.1, 0.6, 0.05), t_bar + e * beat / 2, 0.5)
        # pluck arpeggio 16ths
        if not outro:
            notes = chord(root, 5, kind)
            pattern = [0, 1, 2, 1, 0, 2, 1, 2]
            for s in range(16):
                f = notes[pattern[s % 8] % len(notes)] * (2 if s in (6, 14) else 1)
                ns = int(beat / 4 * SR * 1.6)
                place(pluck, additive(f, ns, 8, 1.6) * env(ns, 0.002, 0.12, 0.0, 0.05), t_bar + s * beat / 4, 0.16)
    pad = lowpass(pad, 2600) * pump
    bass = lowpass(bass, 900) * (0.5 + 0.5 * pump)
    pluck = reverb(lowpass(pluck, 5000), 1.2, 0.3)
    mix = master([drums, bass, pad, pluck], 0.05, 2.0)
    write("sunny_drive.wav", *stereo(mix, 0.0))


# ------------------------------------------------------------------ track 2: chill / lo-fi

def chill() -> None:
    bpm, bars = 84, 20
    beat = 60 / bpm
    total = bars * 4 * beat + 2.5
    n = int(total * SR)
    prog = [("F", "maj7"), ("E", "min7"), ("D", "min7"), ("C", "maj7")]
    drums, keys, bass = (np.zeros(n) for _ in range(3))
    swing = beat * 0.08
    for bar in range(bars):
        root, kind = prog[bar % 4]
        t_bar = bar * 4 * beat
        if bar >= 2:
            place(drums, kick(0.8), t_bar, 0.8)
            place(drums, kick(0.6), t_bar + 2.5 * beat, 0.6)
            place(drums, snare(170), t_bar + beat, 0.4)
            place(drums, snare(170), t_bar + 3 * beat, 0.4)
            for e in range(8):
                place(drums, hat(), t_bar + e * beat / 2 + (swing if e % 2 else 0), 0.18)
        nb = int(4 * beat * SR)
        t = np.arange(nb) / SR
        trem = 1 + 0.15 * np.sin(2 * np.pi * 4.5 * t)
        for k, f in enumerate(chord(root, 4, kind)):
            sig = additive(f, nb, 5, 2.2) * env(nb, 0.01, 1.2, 0.5, 0.6) * trem
            place(keys, sig, t_bar + k * 0.02, 0.2)
        nbass = int(2 * beat * SR)
        for half in range(2):
            place(bass, additive(hz(root, 2), nbass, 3, 2) * env(nbass, 0.01, 0.4, 0.6, 0.2),
                  t_bar + half * 2 * beat, 0.55)
    vinyl = highpass(rng.standard_normal(n), 3000) * 0.012 + (rng.random(n) > 0.9997) * rng.uniform(-0.3, 0.3, n)
    keys = reverb(lowpass(keys, 2200), 2.0, 0.35)
    drums = lowpass(drums, 6000)
    mix = master([drums, keys, lowpass(bass, 500), vinyl], 0.5, 3.0)
    write("lazy_afternoon.wav", *stereo(mix, 0.004))


# ------------------------------------------------------------------ track 3: cinematic

def cinematic() -> None:
    bpm, bars = 72, 18
    beat = 60 / bpm
    total = bars * 4 * beat + 4
    n = int(total * SR)
    prog = [("A", "min"), ("F", "maj"), ("C", "maj"), ("G", "maj")]
    strings, piano, perc, low = (np.zeros(n) for _ in range(4))
    for bar in range(bars):
        root, kind = prog[bar % 4]
        t_bar = bar * 4 * beat
        nb = int(4 * beat * SR * 1.1)
        intensity = min(1.0, 0.35 + bar / 10)
        for f in chord(root, 3, kind) + [chord(root, 4, kind)[1]]:
            place(strings, additive(f, nb, 12, 1.1, 0.004) * env(nb, 1.2, 0.5, 0.85, 1.0), t_bar, 0.12 * intensity)
        place(low, additive(hz(root, 1), nb, 4, 1.5) * env(nb, 0.6, 0.5, 0.8, 0.8), t_bar, 0.35 * intensity)
        notes = chord(root, 5, kind)
        for e in range(8):
            f = notes[[0, 1, 2, 1, 2, 0, 1, 2][e] % len(notes)]
            ne = int(beat * 1.5 * SR)
            place(piano, additive(f, ne, 7, 1.9) * env(ne, 0.003, 0.8, 0.0, 0.3), t_bar + e * beat / 2,
                  0.13 if bar >= 2 else 0.09)
        if bar >= 8:
            place(perc, kick(1.2), t_bar, 0.8)
            if bar % 2:
                place(perc, kick(1.0), t_bar + 2 * beat, 0.6)
    strings = reverb(lowpass(strings, 3000), 3.0, 0.45)
    piano = reverb(piano, 2.5, 0.4)
    perc = reverb(lowpass(perc, 3000), 2.0, 0.3)
    mix = master([strings, piano, perc, lowpass(low, 300)], 1.0, 4.0)
    write("first_light.wav", *stereo(mix, 0.006))


TRACKS = [
    {"id": "sunny_drive", "file": "sunny_drive.wav", "title": "Sunny Drive", "moods": ["upbeat", "happy", "energetic"],
     "bpm_known": 118, "first_beat_known": 0.0},
    {"id": "lazy_afternoon", "file": "lazy_afternoon.wav", "title": "Lazy Afternoon", "moods": ["chill", "calm", "lofi"],
     "bpm_known": 84, "first_beat_known": 0.0},
    {"id": "first_light", "file": "first_light.wav", "title": "First Light",
     "moods": ["cinematic", "emotional", "wedding", "inspiring"], "bpm_known": 72, "first_beat_known": 0.0},
]

if __name__ == "__main__":
    upbeat()
    chill()
    cinematic()
    manifest = OUT / "manifest.json"
    existing = json.loads(manifest.read_text()) if manifest.exists() else []
    keep = [t for t in existing if t["id"] not in {x["id"] for x in TRACKS}]
    for t in TRACKS:
        keep.append(t | {"license": "Original work generated by scripts/make_demo_music.py for this project "
                                    "(no third-party material); free to use.", "source": "generated"})
    manifest.write_text(json.dumps(keep, indent=1))
    print("wrote", [t["file"] for t in TRACKS])
