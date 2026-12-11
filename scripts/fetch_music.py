"""Build the music library from FreePD.com's public-domain (CC0) catalogue.

FreePD.com closed in 2025; its files are mirrored on the Internet Archive (archive.org/details/freepd). That mirror
also holds stray uploads that are NOT public domain, so we only take tracks listed on FreePD's own genre pages (as
saved by the Wayback Machine). That list, with each track's genre, is scripts/freepd_catalog.json.

    .venv/bin/python scripts/fetch_music.py            # download + convert into data/library/music
    .venv/bin/python scripts/fetch_music.py --index    # then work out BPM, beats and energy (needs the backend)
    gcloud storage rsync -r data/library/music gs://sekt-ai.firebasestorage.app/library/music   # publish

Files are converted to 128 kbps MP3 (plenty for background music, about 1 MB a minute). Tracks over 10 minutes are
skipped.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "scripts" / "freepd_catalog.json"
OUT = ROOT / "data" / "library" / "music"
FFMPEG = str(ROOT / ".tools" / "ffmpeg" / "ffmpeg") if (ROOT / ".tools" / "ffmpeg" / "ffmpeg").exists() else "ffmpeg"
MAX_SECONDS = 600

# FreePD's page -> the genre shown in SEKT, and the moods the AI matches when someone asks for "chill music"
GENRES = {
    "upbeat": ("Upbeat", ["upbeat", "happy", "energetic", "pop"]),
    "epic": ("Epic", ["epic", "cinematic", "dramatic", "inspiring"]),
    "electronic": ("Electronic", ["electronic", "energetic", "dance"]),
    "romantic": ("Romantic", ["romantic", "emotional", "wedding", "soft"]),
    "world": ("World", ["world", "travel"]),
    "comedy": ("Fun & Quirky", ["fun", "happy", "quirky", "comedy"]),
    "scoring": ("Cinematic", ["cinematic", "film", "dramatic"]),
    "misc": ("Acoustic & Jazz", ["acoustic"]),
}


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:60]


def fetch(entry: dict) -> dict | None:
    name = Path(entry["name"]).stem
    tid = "fpd-" + slug(name)
    dest = OUT / f"{tid}.mp3"
    length = float(entry.get("length") or 0) if str(entry.get("length") or "").replace(".", "", 1).isdigit() else 0
    if length > MAX_SECONDS:
        return None
    if not dest.exists():
        url = "https://archive.org/download/freepd/" + urllib.parse.quote(entry["file"])
        tmp = OUT / f".{tid}.src"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "music-library-builder/1.0"})
            with urllib.request.urlopen(req, timeout=180) as r, open(tmp, "wb") as f:
                while chunk := r.read(1 << 16):
                    f.write(chunk)
            subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(tmp), "-vn", "-map_metadata", "-1", "-ac", "2",
                            "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "128k", str(dest)], check=True, timeout=300)
        except Exception as e:  # noqa: BLE001
            print(f"✘ {name}: {e}", file=sys.stderr)
            dest.unlink(missing_ok=True)
            return None
        finally:
            tmp.unlink(missing_ok=True)
    genre, moods = GENRES[entry["category"]]
    print(f"✔ {genre:16} {name}")
    return {"id": tid, "file": dest.name, "title": name, "genre": genre, "moods": moods,
            "license": "Public domain (CC0 1.0). No attribution needed; free for commercial use.",
            "source": f"FreePD.com ({entry['category']}), via archive.org/details/freepd"}


def download() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    catalog = json.loads(CATALOG.read_text())
    with ThreadPoolExecutor(4) as pool:
        tracks = [t for t in pool.map(fetch, catalog) if t]
    old = {t["id"]: t for t in (json.loads((OUT / "manifest.json").read_text()) if (OUT / "manifest.json").exists() else [])}
    # keep analysis results from an earlier --index run
    merged = [{**old.get(t["id"], {}), **t} for t in tracks]
    (OUT / "manifest.json").write_text(json.dumps(merged, indent=1))
    print(f"{len(merged)} tracks in {OUT}")


def index() -> None:
    """BPM, beat times, length and an energy level for every track (same analysis as uploaded music)."""
    sys.path.insert(0, str(ROOT / "backend"))
    from app.media.analyze import audio_envelope, detect_beats  # noqa: E402
    from app.media.ffmpeg import probe  # noqa: E402

    import numpy as np  # noqa: E402

    manifest = json.loads((OUT / "manifest.json").read_text())
    for t in manifest:
        if t.get("beats") is not None and t.get("energy"):
            continue
        f = OUT / t["file"]
        pr = probe(f)
        pcm, sr = audio_envelope(f, pr.duration)
        beats, bpm = detect_beats(pcm, sr)
        rms = float(np.sqrt(np.mean(np.square(pcm.astype(np.float64))))) if len(pcm) else 0.0
        t.update(duration=round(pr.duration, 2), bpm=bpm, beats=beats, rms=round(rms, 5))
        print(f"{t['title']}: {bpm:.0f} BPM, {pr.duration:.0f}s")
    # energy: a mix of tempo and loudness, split into thirds across the library
    score = {t["id"]: (t["bpm"] or 100) / 180 + t.get("rms", 0) * 4 for t in manifest}
    ranked = sorted(score, key=score.get)
    for t in manifest:
        r = ranked.index(t["id"]) / max(1, len(ranked) - 1)
        t["energy"] = "calm" if r < 1 / 3 else "medium" if r < 2 / 3 else "energetic"
        if t["genre"] == "Acoustic & Jazz":  # FreePD's "misc" page: give the AI a mood from the energy
            t["moods"] = ["acoustic", "chill" if t["energy"] == "calm" else "upbeat"]
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"indexed {len(manifest)} tracks")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", action="store_true")
    a = ap.parse_args()
    index() if a.index else download()
