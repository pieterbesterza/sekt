"""Safe ffmpeg/ffprobe execution: argument lists only (never a shell), timeouts, low priority, cancel."""
from __future__ import annotations

import json
import os
import resource
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from ..config import settings


class FFmpegError(RuntimeError):
    pass


class Canceled(RuntimeError):
    pass


def _limits() -> None:  # runs in the child before exec
    os.nice(10)
    # Hard cap on CPU seconds so a pathological input can't spin forever.
    cpu = settings.ffmpeg_timeout * 8
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))


def run(args: list[str], *, timeout: int | None = None, capture: bool = True) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=capture, timeout=timeout or settings.ffmpeg_timeout,
            preexec_fn=_limits, check=False,
        )
    except subprocess.TimeoutExpired as e:
        raise FFmpegError(f"{Path(args[0]).name} timed out") from e


def ffmpeg(args: list[str], *, duration: float = 0.0, on_progress: Callable[[float], None] | None = None,
           should_cancel: Callable[[], bool] | None = None, timeout: int | None = None) -> None:
    """Run ffmpeg with -progress parsing. `duration` (output seconds) turns out_time into a 0..1 fraction."""
    cmd = [settings.ffmpeg, "-hide_banner", "-nostdin", "-y", "-loglevel", "error", "-progress", "pipe:1", *args]
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, preexec_fn=_limits)
    stderr_buf: list[str] = []
    t = threading.Thread(target=lambda: stderr_buf.extend(proc.stderr), daemon=True)  # type: ignore[arg-type]
    t.start()
    deadline = time.monotonic() + (timeout or settings.ffmpeg_timeout)
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            if should_cancel and should_cancel():
                proc.kill()
                raise Canceled()
            if time.monotonic() > deadline:
                proc.kill()
                raise FFmpegError("ffmpeg timed out")
            if on_progress and duration > 0 and line.startswith("out_time_us="):
                try:
                    us = int(line.split("=", 1)[1])
                    on_progress(max(0.0, min(1.0, us / 1e6 / duration)))
                except ValueError:
                    pass
        proc.wait(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    t.join(timeout=5)
    if proc.returncode != 0:
        msg = "".join(stderr_buf).strip().splitlines()[-6:]
        if proc.returncode < 0:  # killed by a signal, usually the kernel's out-of-memory killer
            msg.append(f"killed by signal {-proc.returncode}" + (" (out of memory?)" if proc.returncode == -9 else ""))
        raise FFmpegError(f"ffmpeg failed (exit {proc.returncode}): " + " | ".join(msg))


@dataclass
class ProbeResult:
    kind: str  # video | audio | image
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    rotation: int
    creation_time: str
    video_codec: str
    audio_codec: str
    hdr: bool = False  # PQ or HLG (iPhones record HLG by default): needs tone mapping or it looks grey and flat


def _fps(rate: str) -> float:
    try:
        n, d = rate.split("/")
        return float(n) / float(d) if float(d) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


IMAGE_CODECS = {"mjpeg", "png", "webp", "bmp", "tiff", "gif"}
# Container formats a camera, phone, editor or image tool writes. Playlists and scripts (hls, concat, ...) are left
# out on purpose: they make ffmpeg read other files or URLs named inside them.
MEDIA_FORMATS = {
    "mov", "mp4", "m4a", "3gp", "3g2", "mj2", "matroska", "webm", "avi", "mpegts", "mpeg", "mp3", "wav", "flac",
    "ogg", "aac", "flv", "asf", "dv", "mxf", "caf", "aiff", "w64", "image2", "jpeg_pipe", "png_pipe", "webp_pipe",
    "gif", "gif_pipe", "bmp_pipe", "tiff_pipe", "heif", "jpegxl_pipe", "avif",
}


HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
# HDR -> SDR (BT.709). Hable keeps highlights and reads natural; run it on small frames, it's float maths per pixel.
TONEMAP = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
           "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")
SDR_TAGS = ["-colorspace", "bt709", "-color_trc", "bt709", "-color_primaries", "bt709", "-color_range", "tv"]


def is_hdr(path: Path) -> bool:
    """Whether a file's video is HDR (checked on the file itself, so older HDR proxies are caught too)."""
    r = run([settings.ffprobe, "-v", "error", "-protocol_whitelist", "file", "-select_streams", "v:0",
             "-show_entries", "stream=color_transfer", "-of", "csv=p=0", str(path)], timeout=30)
    return r.returncode == 0 and (r.stdout or b"").decode().strip() in HDR_TRANSFERS


def probe(path: Path) -> ProbeResult:
    """Identify a file by its content. Raises FFmpegError if it isn't usable media."""
    r = run([settings.ffprobe, "-v", "error", "-protocol_whitelist", "file", "-print_format", "json",
             "-show_format", "-show_streams", str(path)], timeout=60)
    if r.returncode != 0:
        raise FFmpegError("not a readable media file")
    info = json.loads(r.stdout or b"{}")
    streams = info.get("streams", [])
    fmt = info.get("format", {})
    if not set((fmt.get("format_name") or "").split(",")) & MEDIA_FORMATS:
        raise FFmpegError(f"unsupported file format ({(fmt.get('format_name') or 'unknown')[:40]})")
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not v and not a:
        raise FFmpegError("no audio or video streams found")
    duration = float(fmt.get("duration") or (v or a or {}).get("duration") or 0)
    rotation = 0
    if v:
        for sd in v.get("side_data_list", []) or []:
            if "rotation" in sd:
                rotation = int(float(sd["rotation"]))
        if not rotation and v.get("tags", {}).get("rotate"):
            rotation = int(v["tags"]["rotate"])
    w, h = (int(v.get("width", 0)), int(v.get("height", 0))) if v else (0, 0)
    if abs(rotation) % 180 == 90:
        w, h = h, w
    if v and (v.get("codec_name") in IMAGE_CODECS) and duration < 0.5:
        kind = "image"
    elif v:
        kind = "video"
    else:
        kind = "audio"
    return ProbeResult(
        kind=kind, duration=duration, width=w, height=h,
        fps=_fps(v.get("avg_frame_rate", "0/1")) if v else 0.0,
        has_audio=a is not None, rotation=rotation,
        creation_time=(fmt.get("tags", {}) or {}).get("creation_time", ""),
        video_codec=v.get("codec_name", "") if v else "", audio_codec=a.get("codec_name", "") if a else "",
        hdr=bool(v) and v.get("color_transfer") in HDR_TRANSFERS,
    )


def available() -> bool:
    try:
        return run([settings.ffmpeg, "-version"], timeout=10).returncode == 0
    except (FileNotFoundError, FFmpegError):
        return False
