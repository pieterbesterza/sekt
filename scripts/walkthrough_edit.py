"""Edit the recorded walkthrough (scripts/walkthrough_record.py) into a YouTube-ready video: scenes at their speeds,
title and outro cards, lower-third captions and music. 1920x1080, 30 fps, H.264 + AAC.

Usage: .venv/bin/python scripts/walkthrough_edit.py [RUN_DIR]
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
INTRO, OUTRO = 4.0, 5.0
MUSIC = ROOT / "assets/music/sunny_drive.wav"


def run(args: list[str]) -> None:
    r = subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", *args], capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stderr[-2000:])


def duration(p: Path) -> float:
    return float(subprocess.run([PROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                capture_output=True, text=True).stdout.strip())


def ass_time(t: float) -> str:
    h, m, s = int(t // 3600), int(t % 3600 // 60), t % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def ass_header() -> str:
    return """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Noto Sans,40,&H00FFFFFF,&H00FFFFFF,&H00241418,&H7A140A1E,1,0,0,0,100,100,0,0,3,18,0,1,90,90,70,1
Style: Title,Noto Sans,118,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,2,0,1,0,6,5,100,100,0,1
Style: Sub,Noto Sans,46,&H00F0E0E8,&H00FFFFFF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,4,5,100,100,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def main() -> None:
    run_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "samples/runs/walkthrough"
    rec = json.loads((run_dir / "recording.json").read_text())
    frames, scenes = rec["frames"], rec["scenes"]
    frames_dir, work = run_dir / "frames", run_dir / "work"
    work.mkdir(exist_ok=True)

    # 1) one clip per scene: frames held until the next frame (screencasts only send changes), then sped up
    clips, timeline = [], []
    for i, sc in enumerate(scenes):
        start, end = sc["start"], sc["end"]
        before = [f for f in frames if f[0] <= start]
        inside = [f for f in frames if start < f[0] < end]
        seq = ([[start, before[-1][1]]] if before else []) + inside
        if not seq:
            continue
        lines = []
        for k, (t, name) in enumerate(seq):
            nxt = seq[k + 1][0] if k + 1 < len(seq) else end
            lines += [f"file '{(frames_dir / name).resolve()}'", f"duration {max(0.001, nxt - t):.4f}"]
        lines.append(f"file '{(frames_dir / seq[-1][1]).resolve()}'")
        (work / f"s{i:02d}.txt").write_text("\n".join(lines) + "\n")
        out = work / f"s{i:02d}.mp4"
        run(["-f", "concat", "-safe", "0", "-i", str(work / f"s{i:02d}.txt"),
             "-vf", f"setpts=(PTS-STARTPTS)/{sc['speed']},fps={FPS},scale=1920:1080:flags=lanczos,format=yuv420p",
             "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-an", str(out)])
        d = duration(out)
        clips.append(out)
        timeline.append((sc, d))

    # 2) title and outro cards on a blurred, darkened frame of the landing page
    bg = frames_dir / frames[min(len(frames) - 1, 5)][1]
    for name, secs in (("intro", INTRO), ("outro", OUTRO)):
        run(["-loop", "1", "-t", str(secs), "-i", str(bg), "-vf",
             f"scale=1920:1080,boxblur=28:3,eq=brightness=-0.32:saturation=1.3,fps={FPS},format=yuv420p",
             "-c:v", "libx264", "-preset", "medium", "-crf", "17", str(work / f"{name}.mp4")])
    parts = [work / "intro.mp4", *clips, work / "outro.mp4"]
    (work / "all.txt").write_text("".join(f"file '{p.resolve()}'\n" for p in parts))
    run(["-f", "concat", "-safe", "0", "-i", str(work / "all.txt"), "-c", "copy", str(work / "joined.mp4")])
    total = duration(work / "joined.mp4")

    # 3) captions and cards (one caption per scene that has one; repeated captions continue)
    ev = [f"Dialogue: 0,{ass_time(0.3)},{ass_time(INTRO - 0.2)},Title,,0,0,0,,{{\\fad(300,300)\\pos(960,470)}}SEKT",
          f"Dialogue: 0,{ass_time(0.7)},{ass_time(INTRO - 0.2)},Sub,,0,0,0,,{{\\fad(300,300)\\pos(960,590)}}"
          "Raw footage in. Finished video out."]
    t = INTRO
    current, cap_start = "", t
    for sc, d in timeline:
        if sc["caption"] != current:
            if current:
                ev.append(f"Dialogue: 0,{ass_time(cap_start + 0.15)},{ass_time(t - 0.1)},Cap,,0,0,0,,{{\\fad(200,200)}}{current}")
            current, cap_start = sc["caption"], t
        t += d
    if current:
        ev.append(f"Dialogue: 0,{ass_time(cap_start + 0.15)},{ass_time(t - 0.1)},Cap,,0,0,0,,{{\\fad(200,200)}}{current}")
    ev += [f"Dialogue: 0,{ass_time(t + 0.3)},{ass_time(total - 0.2)},Title,,0,0,0,,{{\\fad(300,400)\\pos(960,450)}}Try it free",
           f"Dialogue: 0,{ass_time(t + 0.6)},{ass_time(total - 0.2)},Sub,,0,0,0,,{{\\fad(300,400)\\pos(960,580)}}"
           "sektvideo.com"]
    (work / "captions.ass").write_text(ass_header() + "\n".join(ev) + "\n", encoding="utf-8")

    # 4) burn captions, add music (looped, faded, -16 LUFS-ish level) and finish
    out = run_dir / "sekt_walkthrough.mp4"
    run(["-i", str(work / "joined.mp4"), "-stream_loop", "-1", "-i", str(MUSIC),
         "-filter_complex",
         f"[0:v]ass=filename='{work / 'captions.ass'}',fade=t=in:st=0:d=0.6,fade=t=out:st={total - 0.8:.2f}:d=0.8[v];"
         f"[1:a]atrim=duration={total:.3f},volume=0.55,afade=t=in:st=0:d=1.2,"
         f"afade=t=out:st={total - 2.5:.2f}:d=2.5,loudnorm=I=-16:TP=-1.5:LRA=11[a]",
         "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-profile:v", "high",
         "-pix_fmt", "yuv420p", "-r", str(FPS), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
         "-movflags", "+faststart", "-t", f"{total:.3f}", str(out)])
    print(f"{out}  {duration(out):.1f}s")
    for sc, d in timeline:
        print(f"  {sc['name']:11} x{sc['speed']:<4} {d:5.1f}s  {sc['caption']}")


if __name__ == "__main__":
    main()
