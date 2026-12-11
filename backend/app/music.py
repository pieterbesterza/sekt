"""Bundled royalty-free music library (assets/music/manifest.json) plus the user's own uploaded audio.

Manifest entry: {"id", "file", "title", "moods": [...], "bpm", "beats": [...], "license", "source"}.
Drop CC0 / royalty-free tracks into assets/music and run `python -m app.music` to index them.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import os
from pathlib import Path

from .config import ROOT, settings

log = logging.getLogger(__name__)
MUSIC_DIR = ROOT / "assets" / "music"
MANIFEST = MUSIC_DIR / "manifest.json"
# The big public-domain library (scripts/fetch_music.py) lives in the bucket, not the image
# the staging copy reads the live bucket's library through a second, read-only mount
LIBRARY_DIR = Path(os.environ["SEKT_LIBRARY_DIR"]) if os.environ.get("SEKT_LIBRARY_DIR") else (Path(settings.media_mount) / "library" / "music") if settings.backend == "gcp" \
    else ROOT / "data" / "library" / "music"
MOOD_SYNONYMS = {
    "upbeat": {"upbeat", "happy", "energetic", "fun", "pop", "bright", "party", "dance", "fast"},
    "chill": {"chill", "calm", "relaxed", "lofi", "lo-fi", "soft", "mellow", "gentle"},
    "cinematic": {"cinematic", "epic", "emotional", "wedding", "inspiring", "dramatic", "film", "romantic"},
}
_cache: dict = {"at": 0.0, "tracks": []}
_lock = threading.Lock()
TTL = 300


def _read(manifest: Path, folder: Path, check_files: bool) -> list[dict]:
    try:
        tracks = json.loads(manifest.read_text())
    except (FileNotFoundError, NotADirectoryError, json.JSONDecodeError, OSError):
        return []
    out = []
    for t in tracks:
        if check_files and not (folder / t["file"]).exists():
            continue
        out.append({**t, "_dir": str(folder)})
    return out


def load() -> list[dict]:
    """SEKT's own tracks first, then the library. Cached: the library sits on the bucket mount, where every file
    check is a network call; its manifest only lists files that were uploaded."""
    with _lock:
        if time.monotonic() - _cache["at"] > TTL or not _cache["tracks"]:
            own = [{**t, "genre": t.get("genre") or "SEKT Originals"} for t in _read(MANIFEST, MUSIC_DIR, True)]
            seen = {t["id"] for t in own}
            lib = [t for t in _read(LIBRARY_DIR / "manifest.json", LIBRARY_DIR, False) if t["id"] not in seen]
            _cache.update(at=time.monotonic(), tracks=own + lib)
        return _cache["tracks"]


def reload() -> None:
    _cache["at"] = 0.0


def get(track_id: str) -> dict | None:
    return next((t for t in load() if t["id"] == track_id), None)


def path_for(track_id: str) -> Path | None:
    t = get(track_id)
    return Path(t["_dir"]) / t["file"] if t else None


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
        for t in tracks:  # "jazz", "electronic", "world": the genre names
            if m in (t.get("genre") or "").lower():
                return t["id"]
    return tracks[0]["id"]


def for_ai(per_genre: int = 5) -> list[dict]:
    """A fixed, balanced sample for the AI's context (the whole library would cost tokens on every edit): SEKT's own
    tracks plus a few per genre, spread from calm to energetic. Any other track is still reachable by mood or genre."""
    by_genre: dict[str, list[dict]] = {}
    for t in load():
        by_genre.setdefault(t.get("genre") or "Other", []).append(t)
    out = []
    order = {"calm": 0, "medium": 1, "energetic": 2}
    for genre, ts in by_genre.items():
        if genre == "SEKT Originals":
            out += ts
            continue
        ts = sorted(ts, key=lambda t: (order.get(t.get("energy", ""), 1), t["id"]))
        step = max(1, len(ts) / per_genre)
        out += [ts[int(i * step)] for i in range(min(per_genre, len(ts)))]
    return out


def genres() -> list[str]:
    return sorted({t.get("genre") or "Other" for t in load()})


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
