"""Cut the recorded walkthrough (scripts/walkthrough_record.py) into a silent vertical YouTube Short.

Layout (1080x1920): captions in their own band at the top, the zoomed-in part of the app in a box in the middle,
and nothing that matters in YouTube's overlay zones (top icons, right-hand buttons, title and description at the
bottom). The background is a blurred, darkened copy of the same moment. No audio: music is added on YouTube.

Usage: .venv/bin/python scripts/walkthrough_short.py [RUN_DIR]
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.config import settings  # noqa: E402

FF, PROBE = settings.ffmpeg, settings.ffprobe
FPS = 30
BOX_X, BOX_Y, BOX_W, BOX_H = 90, 330, 850, 1040  # content box, clear of the Shorts overlays
OUTRO = 3.0

# (scene, which part: (from, to) as fractions of the scene, speed, crop x y w h on the 1920x1080 recording, caption)
STAGE = (575, 55, 840, 993)
CUTS = [
    ("beforeafter", (0.3, 0.85), 1.0, STAGE, "Raw clips → a finished video. Just by typing."),
    ("newproject", (0.45, 1.0), 1.0, (320, 170, 920, 900), "Pick what you’re making"),
    ("analysis", (0.0, 1.0), 16.0, (0, 0, 960, 1060), "SEKT watches every clip for you"),
    ("firstcut", (0.3, 0.9), 1.0, STAGE, "Your first cut, in your style"),
    ("chat", (0.0, 1.0), 1.6, (0, 200, 720, 851), "Then just say what you want"),
    ("aiedit", (0.0, 0.7), 1.0, STAGE, "The AI re-cuts it and adds your title"),
    ("export", (0.0, 1.0), 1.0, (466, 0, 988, 1080), "Export for Shorts, TikTok and Reels"),
]


def run(args: list[str]) -> None:
    r = subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])


def duration(p: Path) -> float:
    return float(subprocess.run([PROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                capture_output=True, text=True).stdout.strip())


def ass_time(t: float) -> str:
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Noto Sans,62,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,0,3,5,110,110,0,1
Style: Big,Noto Sans,104,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,1,0,1,0,5,5,80,80,0,1
Style: Sub,Noto Sans,54,&H00F0E0E8,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,3,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def main() -> None:
    run_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "samples/runs/walkthrough"
    rec = json.loads((run_dir / "recording.json").read_text())
    frames, scenes = rec["frames"], {s["name"]: s for s in rec["scenes"]}
    frames_dir, work = run_dir / "frames", run_dir / "short_work"
    work.mkdir(exist_ok=True)

    parts, events, t = [], [], 0.0
    for i, (name, (fa, fb), speed, (cx, cy, cw, ch), caption) in enumerate(CUTS):
        sc = scenes[name]
        start = sc["start"] + (sc["end"] - sc["start"]) * fa
        end = sc["start"] + (sc["end"] - sc["start"]) * fb
        before = [f for f in frames if f[0] <= start]
        seq = ([[start, before[-1][1]]] if before else []) + [f for f in frames if start < f[0] < end]
        lines = []
        for k, (ft, fname) in enumerate(seq):
            nxt = seq[k + 1][0] if k + 1 < len(seq) else end
            lines += [f"file '{(frames_dir / fname).resolve()}'", f"duration {max(0.001, nxt - ft):.4f}"]
        lines.append(f"file '{(frames_dir / seq[-1][1]).resolve()}'")
        (work / f"c{i}.txt").write_text("\n".join(lines) + "\n")
        out = work / f"c{i}.mp4"
        # background: the same moment, blurred and darkened, covering the frame; foreground: the crop, fitted
        # into the content box with a soft shadow edge
        run(["-f", "concat", "-safe", "0", "-i", str(work / f"c{i}.txt"), "-filter_complex",
             f"[0:v]setpts=(PTS-STARTPTS)/{speed},fps={FPS},split[a][b];"
             f"[a]scale=-2:1920,crop=1080:1920,boxblur=30:3,eq=brightness=-0.38:saturation=1.2[bg];"
             f"[b]crop={cw}:{ch}:{cx}:{cy},scale={BOX_W}:{BOX_H}:force_original_aspect_ratio=decrease:flags=lanczos,"
             f"pad=iw+8:ih+8:4:4:color=0x2C2E52[fg];"
             f"[bg][fg]overlay=x={BOX_X}+({BOX_W}-w)/2:y={BOX_Y}+({BOX_H}-h)/2,format=yuv420p[v]",
             "-map", "[v]", "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-an", str(out)])
        d = duration(out)
        events.append(f"Dialogue: 0,{ass_time(t + 0.1)},{ass_time(t + d - 0.05)},Cap,,0,0,0,,"
                      f"{{\\fad(150,150)\\pos(540,215)}}{caption}")
        parts.append(out)
        t += d

    # end card on the last frame's blur
    last = frames_dir / frames[-1][1]
    run(["-loop", "1", "-t", str(OUTRO), "-i", str(last), "-vf",
         f"scale=-2:1920,crop=1080:1920,boxblur=30:3,eq=brightness=-0.4:saturation=1.3,fps={FPS},format=yuv420p",
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", str(work / "outro.mp4")])
    parts.append(work / "outro.mp4")
    events += [f"Dialogue: 0,{ass_time(t + 0.15)},{ass_time(t + OUTRO)},Big,,0,0,0,,{{\\fad(250,0)\\pos(540,820)}}Try it free",
               f"Dialogue: 0,{ass_time(t + 0.35)},{ass_time(t + OUTRO)},Sub,,0,0,0,,{{\\fad(250,0)\\pos(540,960)}}sektvideo.com"]
    t += OUTRO

    (work / "all.txt").write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    run(["-f", "concat", "-safe", "0", "-i", str(work / "all.txt"), "-c", "copy", str(work / "joined.mp4")])
    (work / "captions.ass").write_text(HEADER + "\n".join(events) + "\n", encoding="utf-8")
    out = run_dir / "sekt_short.mp4"
    run(["-i", str(work / "joined.mp4"), "-vf", f"ass=filename='{work / 'captions.ass'}',fade=t=in:st=0:d=0.3",
         "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-profile:v", "high", "-pix_fmt", "yuv420p",
         "-r", str(FPS), "-an", "-movflags", "+faststart", str(out)])
    print(f"{out}  {duration(out):.1f}s")


if __name__ == "__main__":
    main()
