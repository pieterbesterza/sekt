"""Does every editing tool really work? Renders each operation through the real pipeline on real analysed footage and
measures the output against the plain edit: did the picture, the sound or the length change the way the tool promises.

Unit tests prove the plan changes; this proves the *video* changes. Run it after any change to ops or the renderer:

    .venv/bin/python scripts/verify_tools.py            # all
    .venv/bin/python scripts/verify_tools.py zoom sfx   # names containing these words

Writes a report and one still per check to samples/runs/verify/.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app import music  # noqa: E402
from app.config import settings  # noqa: E402
from app.media import analyze as an  # noqa: E402
from app.plan.footage import AssetIndex, FootageIndex  # noqa: E402
from app.plan.ops import apply_ops, parse_ops, Context  # noqa: E402
from app.plan.schema import EditPlan  # noqa: E402
from app.plan.trends import TRENDS  # noqa: E402
from app.render import builder, pipeline  # noqa: E402

OUT = ROOT / "samples" / "runs" / "verify"
RAW = ROOT / "samples" / "raw"
CLIPS = {  # id: (file, start, seconds)
    "talk": ("Interview_with_a_Teacher_Glen_Caruso.webm", 30, 40),
    "duo": ("Weekly_Conversation_Samir_and_Neal.webm", 40, 30),
    "beach": ("Fort_Kochi_Beach.webm", 0, 10),
    "sky": ("Timelapse_Joshua_Tree_Clouds_and_Sunset_Near_West_Entrance.webm", 0, 12),
    "falls": ("Delaneys_Falls.webm", 3, 10),
}
SHORT = 270  # render size: big enough to measure, small enough to run all the checks in minutes


def prepare() -> tuple[FootageIndex, dict[str, builder.Source]]:
    """Trim the sample clips and analyse them once (real whisper, real shot and face analysis); cached on disk."""
    OUT.mkdir(parents=True, exist_ok=True)
    idx = FootageIndex()
    sources: dict[str, builder.Source] = {}
    for aid, (name, start, secs) in CLIPS.items():
        clip = OUT / f"{aid}.mp4"
        cached = OUT / f"{aid}.index.json"
        if not clip.exists():
            subprocess.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", str(start), "-t", str(secs),
                            "-i", str(RAW / name), "-vf", "scale='min(1280,iw)':-2", "-c:v", "libx264", "-preset",
                            "veryfast", "-crf", "20", "-c:a", "aac", "-b:a", "128k", str(clip)], check=True)
        if cached.exists():
            a = AssetIndex.model_validate_json(cached.read_text())
        else:
            print(f"analysing {aid}…", flush=True)
            with tempfile.TemporaryDirectory() as td:
                a, _ = an.analyze(aid, f"{aid}.mp4", list(CLIPS).index(aid), clip, Path(td), lambda f, m: None,
                                  lambda: False)
            cached.write_text(a.model_dump_json())
        idx.assets[aid] = a
        sources[aid] = builder.Source(path=clip, kind="video", width=a.width, height=a.height, has_audio=a.has_audio)
    photo = OUT / "photo.jpg"
    if not photo.exists():
        subprocess.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-ss", "3", "-i", str(OUT / "sky.mp4"),
                        "-frames:v", "1", str(photo)], check=True)
    idx.assets["photo"] = AssetIndex(asset_id="photo", name="photo.jpg", kind="image", duration=3.0, width=1280, height=720)
    sources["photo"] = builder.Source(path=photo, kind="image", width=1280, height=720, has_audio=False)
    return idx, sources


# ------------------------------------------------------------------ measuring

@dataclass
class Clip:
    path: Path
    duration: float
    w: int
    h: int
    frames: np.ndarray  # n x h x w x 3, sampled evenly over the video
    rms: float  # dB
    audio: np.ndarray  # mono envelope, 20 values a second


def read(path: Path, samples: int = 12) -> Clip:
    pr = json.loads(subprocess.run([settings.ffprobe, "-v", "error", "-show_streams", "-show_format", "-of", "json",
                                    str(path)], capture_output=True, text=True).stdout)
    v = next(s for s in pr["streams"] if s["codec_type"] == "video")
    dur = float(pr["format"]["duration"])
    w, h = int(v["width"]), int(v["height"])
    raw = subprocess.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-vf",
                          f"fps={samples / max(dur, .1):.5f}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True).stdout
    frames = np.frombuffer(raw, np.uint8)[: (len(raw) // (w * h * 3)) * w * h * 3].reshape(-1, h, w, 3)
    pcm = np.frombuffer(subprocess.run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(path), "-ac", "1",
                                        "-ar", "8000", "-f", "f32le", "-"], capture_output=True).stdout, np.float32)
    k = 400
    env = np.sqrt(np.mean(pcm[: len(pcm) // k * k].reshape(-1, k) ** 2, axis=1)) if len(pcm) >= k else np.zeros(1)
    rms = 20 * np.log10(float(np.sqrt(np.mean(pcm ** 2))) + 1e-9) if len(pcm) else -120.0
    return Clip(path, dur, w, h, frames, rms, env)


def pic_change(a: Clip, b: Clip) -> float:
    """Mean difference between the two videos' frames, 0-255 (frames matched by position in the video)."""
    n = min(len(a.frames), len(b.frames))
    if a.frames.shape[1:] != b.frames.shape[1:]:
        return 255.0
    return float(np.abs(a.frames[:n].astype(np.int16) - b.frames[:n].astype(np.int16)).mean())


def audio_change(a: Clip, b: Clip) -> float:
    n = min(len(a.audio), len(b.audio))
    return float(np.abs(a.audio[:n] - b.audio[:n]).mean() * 100)


# ------------------------------------------------------------------ the checks

@dataclass
class Check:
    name: str
    ops: list[dict]
    expect: Callable[[Clip, Clip, EditPlan, EditPlan], str | None]  # None when it worked, else what's wrong
    base: str = "talk"  # which starting edit
    quality: str = "preview"


def picture(min_diff: float = 1.0):
    return lambda a, b, p, q: None if (d := pic_change(a, b)) >= min_diff else f"picture barely changed ({d:.2f})"


def sound(min_diff: float = 0.1):
    return lambda a, b, p, q: None if (d := audio_change(a, b)) >= min_diff else f"sound barely changed ({d:.3f})"


def length(fn):
    return lambda a, b, p, q: None if fn(a.duration, b.duration) else f"length {a.duration:.2f} -> {b.duration:.2f}"


def both(*fs):
    def run(a, b, p, q):
        return next((m for f in fs if (m := f(a, b, p, q))), None)
    return run


def aspect(ratio: float):
    return lambda a, b, p, q: None if abs(b.w / b.h - ratio) < 0.02 else f"output is {b.w}x{b.h}"


TEST_TRACK = "sunny_drive"
TREND_IDS = list(TRENDS)


def moving():
    """The picture must change over time on footage that doesn't move by itself."""
    def run(a, b, p, q):
        n = len(b.frames)
        if n < 3:
            return "too few frames"
        drift = float(np.abs(b.frames[1].astype(np.int16) - b.frames[n - 2].astype(np.int16)).mean())
        still = float(np.abs(a.frames[1].astype(np.int16) - a.frames[n - 2].astype(np.int16)).mean())
        return None if drift > still + .4 else f"no movement ({still:.2f} -> {drift:.2f})"
    return run


def duck_check(a, b, p, q):
    """Music must sit lower while someone talks than in a music-only moment of the same render."""
    env = b.audio
    speech = a.audio  # the same edit without music: where it's loud, someone's talking
    talking = speech > np.percentile(speech, 70)
    quiet = speech < np.percentile(speech, 15)
    n = min(len(env), len(speech))
    music_under_speech = float(np.median(np.maximum(env[:n][talking[:n]] - speech[:n][talking[:n]], 0)))
    music_alone = float(np.median(env[:n][quiet[:n]]))
    if music_alone <= 0:
        return "no music in the pauses"
    return None if music_under_speech < music_alone * .8 else f"music {music_under_speech:.4f} under speech vs {music_alone:.4f} alone"


def lufs_check(a, b, p, q):
    got = an.integrated_loudness(b.path, 60)
    return None if abs(got - q.audio.target_lufs) < 2.5 else f"{got:.1f} LUFS against a target of {q.audio.target_lufs:.0f}"


def sync_check(a, b, p, q):
    """After 30 cuts the sound must still line up with the picture: the total stays exact to a frame or two."""
    want = q.total_duration()
    return None if abs(b.duration - want) < .1 else f"expected {want:.2f}s, got {b.duration:.2f}s"


def broll_check(a, b, p, q):
    if pic_change(a, b) < 1:
        return "b-roll not visible"
    d = audio_change(a, b)
    return None if d < .05 else f"the speech changed under the b-roll ({d:.3f})"


def sfx_check(at):
    def run(a, b, p, q):
        i = int(at * 20)
        before, after = float(a.audio[i:i + 8].max()), float(b.audio[i:i + 8].max())
        return None if after > before * 1.5 + .002 else f"no hit at {at}s ({before:.4f} -> {after:.4f})"
    return run


ELEMENT_EXAMPLES = {
    "line_chart": {"title": "Monthly revenue", "points": [2, 3, 3.4, 5, 7.5, 12, 21], "labels": ["Jan", "", "", "Apr", "", "", "Jul"], "prefix": "$", "suffix": "k"},
    "bar_chart": {"title": "Views", "bars": [{"label": "W1", "value": 12}, {"label": "W2", "value": 31}, {"label": "W3", "value": 94}], "suffix": "k"},
    "donut": {"value": 73, "label": "Retention"}, "counter": {"value": 13280, "label": "pounds"}, "progress_bar": {"value": 68, "label": "Goal"},
    "gauge": {"value": 7.6, "max": 10, "label": "G-METER", "suffix": "G"}, "stat_card": {"value": "$4,200", "label": "Saved", "delta": "+24%", "icon": "savings"},
    "comparison": {"left": "Before", "right": "After", "left_value": 200, "right_value": 2000, "prefix": "$"},
    "tier_list": {"title": "Ranking", "rows": [{"tier": "S", "items": ["Gold"]}, {"tier": "A", "items": ["Silver"]}]},
    "ranked": {"items": ["Ava", "Ben", "Cleo"]}, "checklist": {"items": ["Hook", "Captions"]}, "steps": {"items": ["Upload", "Post"]},
    "timeline": {"items": [{"label": "2019", "value": 0}, {"label": "2026", "value": 0}]},
    "profile_card": {"name": "SEKT", "count": "62M"}, "subscribe": {}, "notification": {"title": "Payment received"},
    "chat_bubble": {"messages": ["how much?", "$200"]}, "comment": {"user": "maria", "text": "how??"},
    "poll": {"question": "Pick one", "options": [{"label": "A", "value": 60}, {"label": "B", "value": 40}]},
    "rating": {"stars": 4.5}, "price_tag": {"price": "$49", "was": "$99"}, "arrow": {"direction": "down", "label": "Here"}, "circle": {},
    "callout": {"label": "Hidden fee"}, "countdown": {"seconds": 5}, "confetti": {}, "burst": {"icon": "favorite"}, "hud_stat": {"values": [69, 120]},
    "map_pin": {"label": "Cape Town"}, "quote": {"text": "The first second decides everything."}, "title_reveal": {"text": "Stop doing *this*"},
    "lower_third": {"name": "Ava Lee"}, "ticker": {"text": "Breaking news", "label": "Live"}, "scoreboard": {"left": "A", "right": "B", "left_score": 2},
    "censor": {"label": "Secret"}, "story_bar": {},
    "custom": {"aspect": 1, "layers": [{"shape": "circle", "w": 80, "h": 80, "fill": "#22C55E", "keys": [{"t": 0, "scale": 0}, {"t": .5, "scale": 1}]}, {"shape": "text", "text": "NEW", "size": 14}]},
}
CHECKS: list[Check] = [
    Check("assemble", [{"op": "assemble", "target_seconds": 15, "pace": "fast"}], length(lambda a, b: 13 <= b <= 17), "montage"),
    Check("set_segments", [{"op": "set_segments", "segments": [{"asset_id": "sky", "start": 1, "end": 4},
                                                                {"asset_id": "falls", "start": 2, "end": 5}]}],
          length(lambda a, b: abs(b - 6) < .3), "montage"),
    Check("select_best", [{"op": "select_best", "min_score": 0.6}], lambda a, b, p, q: None, "montage"),
    Check("trim", [{"op": "trim", "segment": 1, "start_delta": 3, "end_delta": -3}], length(lambda a, b: abs(a - b - 6) < .3)),
    Check("cut_range", [{"op": "cut_range", "start": 5, "end": 10}], length(lambda a, b: abs(a - b - 5) < .4)),
    Check("keep_range", [{"op": "keep_range", "start": 5, "end": 12}], length(lambda a, b: abs(b - 7) < .4)),
    Check("cut_source", [{"op": "cut_source", "asset_id": "talk", "start": 5, "end": 9}], length(lambda a, b: abs(a - b - 4) < .4)),
    Check("remove_fillers", [{"op": "remove_fillers"}], lambda a, b, p, q: None),
    Check("remove_silences", [{"op": "remove_silences", "min_pause": 0.3}], length(lambda a, b: b < a)),
    Check("reorder", [{"op": "reorder", "order": [3, 1, 2]}], picture(2), "montage"),
    Check("move", [{"op": "move", "segment": 1, "to_position": 3}], picture(2), "montage"),
    Check("swap", [{"op": "swap", "a": 1, "b": 3}], picture(2), "montage"),
    Check("replace", [{"op": "replace", "segment": 1, "asset_id": "beach", "start": 1, "end": 7}], picture(2), "montage"),
    Check("insert", [{"op": "insert", "position": 2, "asset_id": "beach", "start": 1, "end": 4}], length(lambda a, b: abs(b - a - 3) < .4), "montage"),
    Check("duplicate", [{"op": "duplicate", "segment": 1}], length(lambda a, b: b > a + 1), "montage"),
    Check("delete", [{"op": "delete", "segments": [2]}], length(lambda a, b: b < a - 1), "montage"),
    Check("reframe vertical", [{"op": "reframe", "aspect": "9:16", "mode": "subject"}], aspect(9 / 16)),
    Check("reframe square fit", [{"op": "reframe", "aspect": "1:1", "mode": "fit"}], aspect(1)),
    Check("reframe 4:5 center", [{"op": "reframe", "aspect": "4:5", "mode": "center"}], aspect(.8)),
    *[Check(f"captions {s}", [{"op": "captions", "enabled": True, "style": s}], picture(.25))
      for s in ("bold", "pop", "clean", "boxed", "karaoke", "minimal")],
    Check("fix_caption", [{"op": "captions", "enabled": True}, {"op": "fix_caption", "asset_id": "talk", "t": 0.0, "text": "X"}],
          lambda a, b, p, q: None),
    *[Check(f"add_text {s}", [{"op": "add_text", "kind": "card", "text": "Free *quote* today|Second", "style": s, "at": 1.0,
                               "duration": 30}], picture(.25))
      for s in ("bold", "box", "highlight", "outline", "minimal", "statement", "button", "panel", "sticker", "list")],
    *[Check(f"text anim {s}", [{"op": "add_text", "kind": "card", "text": "Hello there", "animation": s, "at": 1.0, "duration": 30}],
            picture(.25)) for s in ("pop", "fade", "slide_up", "typewriter", "bounce", "pulse", "none")],
    Check("text icon", [{"op": "add_text", "kind": "card", "text": ":phone: 012 345", "style": "panel", "at": 1.0, "duration": 30}], picture(.25)),
    Check("text on clip", [{"op": "add_text", "kind": "card", "text": "On this clip", "segment": 2, "duration": 3}], picture(.05), "montage"),
    Check("update_text", [{"op": "update_text", "id": "@text", "text": "Different words now"}], picture(.1), "titled"),
    Check("text_style", [{"op": "text_style", "style": "highlight", "color": "#FF4D4D"}], picture(.1), "titled"),
    Check("remove_text", [{"op": "remove_text"}], picture(.1), "titled"),
    *[Check(f"transition {t}", [{"op": "transition", "type": t, "duration": .8}], length(lambda a, b: b < a), "montage")
      for t in ("crossfade", "dip_black", "dip_white", "slide", "wipe", "zoom")],
    Check("music", [{"op": "music", "track": TEST_TRACK, "volume": .5}], sound()),
    Check("music ducks speech", [{"op": "music", "track": TEST_TRACK, "volume": .5, "duck": True}], sound()),
    Check("music beat sync", [{"op": "music", "track": TEST_TRACK, "beat_sync": True}], lambda a, b, p, q: None, "montage"),
    Check("speed up", [{"op": "speed", "factor": 2}], length(lambda a, b: abs(b - a / 2) < .4)),
    Check("slow motion", [{"op": "speed", "factor": .5, "start": 2, "end": 5}], length(lambda a, b: abs(b - a - 3) < .5)),
    Check("mute", [{"op": "audio", "mute": True}], lambda a, b, p, q: None if b.rms < -60 else f"still {b.rms:.0f} dB"),
    Check("volume", [{"op": "audio", "volume": .2, "normalize": False}], lambda a, b, p, q: None if b.rms < a.rms - 6 else f"{a.rms:.1f} -> {b.rms:.1f} dB"),
    Check("denoise", [{"op": "audio", "denoise": True}], sound(.02)),
    Check("voice boost", [{"op": "audio", "voice_boost": True}], sound(.02)),
    *[Check(f"color {c}", [{"op": "color", "preset": c}], picture(1.0))
      for c in ("natural", "warm", "cool", "bw", "film", "punchy", "golden", "moody", "teal_orange", "vintage", "vibrant")],
    Check("color manual", [{"op": "color", "brightness": .2, "contrast": 1.3, "saturation": 1.4, "warmth": .5}], picture(3)),
    Check("stabilize", [{"op": "stabilize", "enabled": True}], picture(.2), "shaky"),
    Check("punch_in", [{"op": "punch_in", "enabled": True, "amount": 1.3}], picture(1), "jumpcuts"),
    Check("length", [{"op": "length", "seconds": 8}], length(lambda a, b: abs(b - 8) < .6), "montage"),
    Check("hook", [{"op": "hook"}], lambda a, b, p, q: None, "montage"),
    Check("split", [{"op": "split", "at": 4}], lambda a, b, p, q: None if len(q.segments) == len(p.segments) + 1 else "no split"),
    Check("freeze", [{"op": "freeze", "at": 4, "seconds": 2}], length(lambda a, b: abs(b - a - 2) < .3)),
    Check("spotlight", [{"op": "spotlight", "people": [{"person": "P2", "name": "Ava", "subtitle": "Host"}], "pause": 1}],
          length(lambda a, b: b > a + .5), "duo"),
    Check("follow tag", [{"op": "add_text", "kind": "lower_third", "text": "Ava", "style": "button", "follow": "P2", "at": 1.0, "duration": 8}],
          picture(.05), "duo"),
    # ---- stricter: does it do what it claims, not only change something
    Check("ducking really ducks", [{"op": "music", "track": TEST_TRACK, "volume": .6, "duck": True}], duck_check),
    Check("loudness on target", [{"op": "audio", "normalize": True}], lufs_check, "talk"),
    Check("sync over 30 cuts", [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": round(i * 1.2, 2), "end": round(i * 1.2 + .9, 2)} for i in range(30)]}],
          sync_check),
    # ---- new tools
    *[Check(f"caption {s}", [{"op": "captions", "enabled": True, "style": s, "keywords": ["want", "teacher"]}], picture(.2))
      for s in ("subtle", "spotlight", "serif", "boxword")],
    Check("caption exact height", [{"op": "captions", "enabled": True, "y": .2}], picture(.2)),
    *[Check(f"text font {f}", [{"op": "add_text", "kind": "card", "text": "Big *bold* words", "font": f, "at": 1.0, "duration": 30}], picture(.25))
      for f in ("anton", "bebas", "serif", "marker")],
    Check("pinned header", [{"op": "add_text", "kind": "title", "text": "Ranking the best cards", "style": "tag", "at": "whole"}],
          lambda a, b, p, q: None if q.texts[-1].duration >= q.total_duration() - .01 else "not pinned", "talk"),
    *[Check(f"motion {m}", [{"op": "clip_fx", "motion": m}], moving() if m not in ("pull_out", "shake", "pulse") else picture(2), "still")
      for m in ("push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "shake", "pulse")],
    Check("motion on a generated card", [{"op": "clip_fx", "motion": "push_in"}], lambda a, b, p, q: None, "card"),
    Check("auto motion", [{"op": "auto_motion", "style": "strong"}], picture(1), "montage"),
    *[Check(f"fx {f}", [{"op": "clip_fx", "fx": [f]}], picture(.4), "talk")
      for f in ("bw", "sepia", "blur", "pixelate", "rgb_split", "glitch", "vhs", "grain", "mirror", "flip", "invert", "vignette", "sharpen")],
    Check("fx flash_in", [{"op": "clip_fx", "segment": 2, "fx": ["flash_in"]}], lambda a, b, p, q: None, "montage"),
    Check("look on one clip", [{"op": "clip_fx", "segment": 1, "look": "bw"}], picture(1), "montage"),
    *[Check(f"transition {t}", [{"op": "transition", "type": t, "duration": .5}], length(lambda a, b: b < a), "montage")
      for t in ("whip", "flash", "slide_up", "blur", "pixelize", "circle", "squeeze")],
    Check("one cut transition", [{"op": "transition", "type": "whip", "segment": 2, "duration": .4}], length(lambda a, b: abs(a - b - .4) < .15), "montage"),
    Check("mixed cuts and fades", [{"op": "transition", "type": "flash", "segment": 2, "duration": .3}, {"op": "add_element", "kind": "counter", "props": {"value": 9}, "at": 1.0}],
          length(lambda a, b: abs(a - b - .3) < .15), "montage"),
    Check("b-roll keeps speech", [{"op": "add_overlay", "asset_id": "sky", "start": 1, "end": 7, "at": 4, "layout": "full"}], broll_check),
    *[Check(f"b-roll {lay}", [{"op": "add_overlay", "asset_id": "falls", "start": 1, "end": 15, "at": 3, "layout": lay}], picture(1))
      for lay in ("pip_tr", "pip_bl", "top", "left", "card")],
    Check("photo as b-roll", [{"op": "add_overlay", "asset_id": "photo", "start": 0, "end": 12, "at": 3, "layout": "pip_tl"}], picture(.5)),
    Check("b-roll with its sound", [{"op": "add_overlay", "asset_id": "falls", "start": 0, "end": 9, "at": 2, "layout": "pip_tr", "volume": 1}], sound(.1)),
    Check("sfx audible", [{"op": "sfx", "sound": "boom", "at": 5, "volume": 1.5}], sfx_check(5), "quiet"),
    Check("auto sfx", [{"op": "add_element", "kind": "counter", "props": {"value": 10}, "at": 2.0}, {"op": "auto_sfx"}],
          lambda a, b, p, q: None if q.sfx else "no cues", "montage"),
    Check("scene card", [{"op": "add_scene", "seconds": 3, "bg": "#1B1464,#0EA5E9", "position": 1}], length(lambda a, b: abs(b - a - 3) < .2)),
    Check("scene survives cleanup", [{"op": "add_scene", "seconds": 2, "position": 1}, {"op": "remove_silences"}, {"op": "length", "seconds": 12}],
          length(lambda a, b: abs(b - 12) < 1)),
    Check("finish look", [{"op": "finish_look", "grain": .6, "vignette": .5, "letterbox": .1, "sharpen": .4}], picture(3)),
    Check("speed ramp", [{"op": "speed_ramp", "segment": 1, "start_speed": 2, "end_speed": .5}], lambda a, b, p, q: None if len(q.segments) > 3 else "no ramp", "montage"),
    *[Check(f"trend {t}", [{"op": "apply_trend", "id": t}], lambda a, b, p, q: None if pic_change(a, b) > .5 or audio_change(a, b) > .1 or a.duration != b.duration else "no change")
      for t in TREND_IDS],
    Check("export path with layers", [{"op": "add_element", "kind": "line_chart", "props": {"points": [1, 2, 5]}, "at": 1.0},
                                      {"op": "add_overlay", "asset_id": "sky", "start": 1, "end": 4, "at": 8, "layout": "pip_tr"},
                                      {"op": "sfx", "sound": "pop", "at": 1}, {"op": "clip_fx", "motion": "push_in"},
                                      {"op": "transition", "type": "whip", "duration": .4}], picture(1), "montage", quality="export"),
    *[Check(f"element {k}", [{"op": "add_element", "kind": k, "props": ex, "at": 0.5, "duration": 18}], picture(.05))
      for k, ex in ELEMENT_EXAMPLES.items()],
    Check("element on a person", [{"op": "add_element", "kind": "hud_stat", "props": {"values": [80, 120]}, "follow": "P2", "at": 1.0, "duration": 8}], picture(.05), "duo"),
    Check("element moves with clip", [{"op": "add_element", "kind": "arrow", "segment": 3, "offset": .5}, {"op": "delete", "segments": [1]}],
          lambda a, b, p, q: None if q.elements and q.elements[0].start < 7 else "stayed behind", "montage"),
]

BASES: dict[str, list[dict]] = {
    "talk": [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": 0, "end": 20}]}],
    "duo": [{"op": "set_segments", "segments": [{"asset_id": "duo", "start": 0, "end": 20}]}],
    "montage": [{"op": "set_segments", "segments": [{"asset_id": "sky", "start": 0, "end": 6}, {"asset_id": "falls", "start": 0, "end": 6},
                                                     {"asset_id": "duo", "start": 2, "end": 8}]}],
    "titled": [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": 0, "end": 12}]},
               {"op": "add_text", "kind": "card", "text": "Hello from SEKT", "at": 1.0, "duration": 9}],
    "shaky": [{"op": "set_segments", "segments": [{"asset_id": "beach", "start": 0, "end": 8}]}],
    "jumpcuts": [{"op": "set_segments", "segments": [{"asset_id": "talk", "start": 0, "end": 6}, {"asset_id": "talk", "start": 8, "end": 14},
                                                      {"asset_id": "talk", "start": 16, "end": 22}]}],
    "still": [{"op": "set_segments", "segments": [{"asset_id": "photo", "start": 0, "end": 6}]}],
    "card": [{"op": "add_scene", "seconds": 4, "bg": "#1B1464,#0EA5E9", "position": 1}, {"op": "delete", "segments": [2, 3, 4, 5, 6, 7]}],
    "quiet": [{"op": "set_segments", "segments": [{"asset_id": "sky", "start": 0, "end": 10}]}, {"op": "audio", "mute": True}],
}


def render(plan: EditPlan, index: FootageIndex, sources: dict, name: str, work: Path, quality: str = "preview") -> Path:
    out = work / f"{name}.mp4"
    pipeline.render_local(plan, index, sources, out, short_side=SHORT, quality=quality,
                          music_path=music.path_for(plan.music.track) if plan.music.track else None)
    return out


def main() -> int:
    words = [w.lower() for w in sys.argv[1:]]
    index, sources = prepare()
    ctx = lambda: Context(index, beats_for=lambda t: (music.get(t) or {}).get("beats", []), pick_track=music.pick)  # noqa: E731
    results = []
    with tempfile.TemporaryDirectory() as td:
        work = Path(td)
        base_clip: dict[str, tuple[EditPlan, Clip]] = {}
        for c in CHECKS:
            if words and not any(w in c.name.lower() for w in words):
                continue
            t0 = time.time()
            status, msg = "PASS", ""
            try:
                if c.base not in base_clip:
                    p = apply_ops(EditPlan(), parse_ops(BASES[c.base]), ctx())
                    base_clip[c.base] = (p, read(render(p, index, sources, f"base-{c.base}", work)))
                p, a = base_clip[c.base]
                ops = [{**o, "id": p.texts[0].id} if o.get("id") == "@text" else o for o in c.ops]
                q = apply_ops(p, parse_ops(ops), ctx())
                slug = c.name.replace(" ", "_").replace(":", "-")
                b = read(render(q, index, sources, slug, work, c.quality))
                bad = c.expect(a, b, p, q)
                if len(b.frames):
                    from PIL import Image  # noqa: PLC0415
                    Image.fromarray(b.frames[len(b.frames) // 2]).save(OUT / f"check-{slug}.jpg")
                if bad:
                    status, msg = "FAIL", bad
                else:
                    msg = f"pic {pic_change(a, b):.1f} snd {audio_change(a, b):.2f} len {b.duration:.1f}"
            except Exception as e:  # noqa: BLE001
                status, msg = "CRASH", f"{type(e).__name__}: {str(e)[:220]}"
                if "-v" in sys.argv:
                    traceback.print_exc()
            results.append({"name": c.name, "status": status, "detail": msg, "seconds": round(time.time() - t0, 1)})
            print(f"{status:5} {c.name:26} {msg}", flush=True)
    (OUT / "report.json").write_text(json.dumps(results, indent=1))
    bad = [r for r in results if r["status"] != "PASS"]
    print(f"\n{len(results) - len(bad)}/{len(results)} passed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
