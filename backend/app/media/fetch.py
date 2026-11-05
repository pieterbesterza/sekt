"""Get a public video from a link, so its editing style can be studied. The file goes in a temp folder and is gone as
soon as the study is done; nothing from it reaches anyone's edit.

A link is whatever a stranger typed, so everything here is a fence: only the sites in SITES, only https, only yt-dlp's
extractors for those sites (its catch-all "generic" one would follow a link anywhere, including our own network), no
shell, no config files, no account cookies, none of our secrets in the child's environment, and hard limits on bytes
and time. Sites change without warning, so every failure is expected and ends in a message telling people to upload.
"""
from __future__ import annotations

import logging
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

from ..config import settings

log = logging.getLogger(__name__)

SITES = {"youtube.com": "YouTube", "youtu.be": "YouTube", "tiktok.com": "TikTok", "instagram.com": "Instagram",
         "facebook.com": "Facebook", "fb.watch": "Facebook", "x.com": "X", "twitter.com": "X"}
EXTRACTORS = "youtube.*,tiktok.*,vm.tiktok,instagram.*,facebook.*,twitter.*"
SUPPORTED = "Instagram, Facebook or X"  # YouTube and TikTok refuse our servers, so we only promise these
TIME_LIMIT = 300  # seconds for the whole download
MAX_BYTES = 1024**3  # 720p is plenty to measure an edit; this also has to fit in the worker's memory-backed /tmp
UPLOAD_INSTEAD = "Save the video to your device and choose Upload instead."


class LinkError(Exception):
    """Written for the person who pasted the link."""


def clean_link(raw: str) -> tuple[str, str]:
    """(safe https URL, site name), or LinkError. Takes the link out of pasted text like "look at this https://...",
    and rebuilds it from its parts so that nothing but a plain address on an allowed host is passed on."""
    found = re.search(r"https?://\S+", raw, re.I)
    text = found.group(0) if found else raw.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        u = urlsplit(text)
        host, port = (u.hostname or "").lower().rstrip("."), u.port
    except ValueError:
        raise LinkError("That doesn't look like a link.") from None
    site = next((name for domain, name in SITES.items() if host == domain or host.endswith(f".{domain}")), None)
    if (u.scheme.lower() not in ("http", "https") or site is None or u.username or u.password
            or port not in (None, 80, 443)):
        raise LinkError(f"Paste a link to a video on {SUPPORTED}.")
    if u.path.strip("/") == "":
        raise LinkError(f"That's the {site} home page. Paste the link to one video.")
    return urlunsplit(("https", host, u.path, u.query, "")), site


def _command(url: str, folder: Path, max_seconds: float) -> list[str]:
    return [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-cache-dir", "--no-progress", "--no-playlist",
        "--playlist-items", "1", "--use-extractors", EXTRACTORS, "--match-filters",
        f"!is_live & duration<=?{int(max_seconds)}",
        # res is the frame's short side, so a vertical video gets the same quality as a wide one
        "-f", "bv*+ba/b", "-S", "res:720,ext:mp4:m4a", "--merge-output-format", "mp4",
        "--ffmpeg-location", settings.ffmpeg, "--socket-timeout", "20", "--retries", "2", "--fragment-retries", "2",
        "--no-mtime", "-o", str(folder / "video.%(ext)s"), "--", url,
    ]


def _folder_bytes(folder: Path) -> int:
    total = 0
    for f in folder.iterdir():
        try:
            total += f.stat().st_size
        except OSError:  # yt-dlp renames its part files as it goes
            pass
    return total


def _explain(log_text: str, site: str, max_seconds: float) -> str:
    t = log_text.lower()
    if "does not pass filter" in t or "live event" in t or "is live" in t:
        return f"That video is live or longer than {max_seconds / 60:.0f} minutes, so I can't study it."
    if "not a bot" in t or "impersonat" in t:  # the site refused our server, whatever the video is
        return f"{site} is blocking downloads from our servers, so I can't open this link. {UPLOAD_INSTEAD}"
    if any(w in t for w in ("private", "login", "log in", "sign in", "rate-limit", "rate limit", "cookies",
                                "age-restricted", "age restricted", "confirm your age")):
        return f"{site} wouldn't let me open that video. It may be private or restricted. {UPLOAD_INSTEAD}"
    if any(w in t for w in ("no video", "unavailable", "not found", "404", "removed", "deleted", "unsupported url")):
        return f"I couldn't find a video at that link. Check it's right and public, or upload the video instead."
    return f"I couldn't get that video from {site}. {UPLOAD_INSTEAD}"


def download(url: str, site: str, folder: Path, *, max_seconds: float, max_bytes: int = MAX_BYTES,
             canceled: Callable[[], bool] = lambda: False, time_limit: float = TIME_LIMIT) -> Path:
    """Fetch one video into an empty folder and return its path. LinkError with a readable reason if it can't.
    Raises InterruptedError if the job is canceled; the caller's temp folder takes any bytes with it."""
    report = folder / "yt-dlp.log"
    env = {"PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}", "HOME": str(folder),
           "LANG": "C.UTF-8"}
    with report.open("wb") as out:
        proc = subprocess.Popen(_command(url, folder, max_seconds), stdin=subprocess.DEVNULL, stdout=out,
                                stderr=subprocess.STDOUT, cwd=folder, env=env, start_new_session=True)
        stop_reason, deadline = "", time.monotonic() + time_limit
        while proc.poll() is None:
            time.sleep(0.5)
            if canceled():
                stop_reason = "canceled"
            elif _folder_bytes(folder) > max_bytes:
                stop_reason = "big"
            elif time.monotonic() > deadline:
                stop_reason = "slow"
            if stop_reason:
                try:  # the whole group: yt-dlp may be running ffmpeg
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
                break
    if stop_reason == "canceled":
        raise InterruptedError("canceled")
    if stop_reason == "big":
        raise LinkError(f"That video is too big to fetch from a link. {UPLOAD_INSTEAD}")
    if stop_reason == "slow":
        raise LinkError(f"{site} took too long to send that video. {UPLOAD_INSTEAD}")
    videos = [f for f in folder.glob("video.*") if f.suffix not in (".part", ".ytdl", ".temp")
              and ".part" not in f.name and not re.search(r"\.f\d+", f.name)]
    text = report.read_text("utf-8", "replace")
    if proc.returncode != 0 or len(videos) != 1:
        log.warning("link fetch failed (%s, exit %s): %s", site, proc.returncode, text[-800:])
        raise LinkError(_explain(text, site, max_seconds))
    return videos[0]
