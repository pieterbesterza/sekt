"""Bundled royalty-free music library (assets/music/manifest.json) plus the user's own uploaded audio.

Manifest entry: {"id", "file", "title", "moods": [...], "bpm", "beats": [...], "license", "source"}.
Drop CC0 / royalty-free tracks into assets/music and run `python -m app.music` to index them.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from .config import ROOT

log = logging.getLogger(__name__)
MUSIC_DIR = ROOT / "assets" / "music"
MANIFEST = MUSIC_DIR / "manifest.json"
MOOD_SYNONYMS = {
    "upbeat": {"upbeat", "happy", "energetic", "fun", "pop", "bright", "party", "dance", "fast"},
    "chill": {"chill", "calm", "relaxed", "lofi", "lo-fi", "soft", "mellow", "gentle"},
    "cinematic": {"cinematic", "epic", "emotional", "wedding", "inspiring", "dramatic", "film", "romantic"},
}


def load() -> list[dict]:
    try:
        tracks = json.loads(MANIFEST.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    return [t for t in tracks if (MUSIC_DIR / t["file"]).exists()]


def get(track_id: str) -> dict | None:
    return next((t for t in load() if t["id"] == track_id), None)


def path_for(track_id: str) -> Path | None:
    t = get(track_id)
    return MUSIC_DIR / t["file"] if t else None


def pick(mood: str | None) -> str | None:
    tracks = load()
    if not tracks:
        return None
    if mood:
        m = mood.lower()
        wanted = next((k for k, syn in MOOD_SYNONYMS.items() if any(w in m for w in syn)), m)
        for t in tracks:
            if wanted in t.get("moods", []) or any(wanted in x for x in t.get("moods", [])):
                return t["id"]
    return tracks[0]["id"]


def titles() -> dict[str, str]:
    return {t["id"]: f'"{t["title"]}" ({", ".join(t.get("moods", []))}, {t.get("bpm", 0):.0f} BPM)' for t in load()}


def index_library() -> None:
    """(Re)compute bpm/beats for every audio file in assets/music."""
    from .media.analyze import audio_envelope, detect_beats
    from .media.ffmpeg import probe

    existing = {t["file"]: t for t in (json.loads(MANIFEST.read_text()) if MANIFEST.exists() else [])}
    out = []
    for f in sorted(MUSIC_DIR.iterdir()):
        if f.suffix.lower() not in (".mp3", ".m4a", ".wav", ".ogg", ".flac", ".aac"):
            continue
        meta = existing.get(f.name, {"id": f.stem, "file": f.name, "title": f.stem.replace("_", " ").title(),
                                     "moods": [], "license": "UNKNOWN - fill in", "source": ""})
        pr = probe(f)
        pcm, sr = audio_envelope(f, pr.duration)
        beats, bpm = detect_beats(pcm, sr)
        if meta.get("bpm_known"):
            bpm = meta["bpm_known"]
            first = meta.get("first_beat_known", beats[0] if beats else 0.0)
            beats = [round(first + i * 60 / bpm, 3) for i in range(int((pr.duration - first) * bpm / 60) + 1)]
        meta.update(duration=round(pr.duration, 2), bpm=bpm, beats=beats)
        out.append(meta)
        log.info("indexed %s: %.1f BPM, %d beats", f.name, bpm, len(beats))
    MANIFEST.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    index_library()
    print(json.dumps([{k: v for k, v in t.items() if k != "beats"} for t in load()], indent=1))
