"""Contact sheets: N evenly spaced frames from each video in a folder, tiled with timestamps.

Usage: .venv/bin/python scripts/contact_sheet.py samples/runs/assemble [--frames 8]
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import settings  # noqa: E402

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def duration(p: Path) -> float:
    r = subprocess.run([settings.ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(p)],
                       capture_output=True, text=True, check=True)
    return float(json.loads(r.stdout)["format"]["duration"])


def has_drawtext() -> bool:
    r = subprocess.run([settings.ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True)
    return " drawtext " in r.stdout


DRAWTEXT = has_drawtext()


def sheet(video: Path, frames: int) -> Path:
    d = duration(video)
    out = video.with_suffix(".sheet.jpg")
    tmp = []
    for i in range(frames):
        t = d * (i + 0.5) / frames
        f = video.parent / f".frame_{video.stem}_{i}.jpg"
        draw = (f"drawtext=fontfile={FONT}:text='{int(t // 60)}\\:{t % 60:04.1f}':x=8:y=8:fontsize=22:"
                "fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=4") if DRAWTEXT and Path(FONT).exists() else "null"
        subprocess.run([settings.ffmpeg, "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                        "-vf", f"scale=-2:360,{draw}", str(f)], check=True)
        tmp.append(f)
    cols = min(frames, 8)
    inputs = sum((["-i", str(f)] for f in tmp), [])
    w_expr = []  # xstack layout: absolute offsets per tile
    for i in range(frames):
        cx = "+".join(["w0"] * (i % cols)) or "0"
        cy = "+".join(["h0"] * (i // cols)) or "0"
        w_expr.append(f"{cx}_{cy}")
    subprocess.run([settings.ffmpeg, "-v", "error", "-y", *inputs, "-filter_complex",
                    f"xstack=inputs={frames}:layout={'|'.join(w_expr)}:fill=black", "-q:v", "3", str(out)], check=True)
    for f in tmp:
        f.unlink()
    return out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("folder")
    ap.add_argument("--frames", type=int, default=8)
    a = ap.parse_args()
    for v in sorted(Path(a.folder).glob("*.mp4")):
        print(sheet(v, a.frames))


if __name__ == "__main__":
    main()
