"""AI voiceover: turns a plan's voiceover lines into audio files (paid plans).

Google Cloud Text-to-Speech, Neural2 voices (the first million characters a month are free). Each spoken line is
stored once per project under voice/<hash>.mp3, keyed by voice and text, so re-saving or undoing never pays twice.
Each paid plan has a monthly character allowance, counted on the user document.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .config import settings
from .media import ffmpeg as ff
from .plan.schema import EditPlan, VoiceLine
from .plans import plan_for
from .store import USERS, db
from .storage import project_prefix, storage

log = logging.getLogger("sekt.tts")

# SEKT's narrator names -> Google voices
VOICES = {
    "aria": ("en-US-Neural2-F", "Aria", "warm, female"),
    "nova": ("en-US-Neural2-C", "Nova", "bright, female"),
    "leo": ("en-US-Neural2-D", "Leo", "calm, male"),
    "max": ("en-US-Neural2-J", "Max", "upbeat, male"),
}
CHARS_PER_SECOND = 15


class VoiceError(Exception):
    """Shown to the user as the reply. status 402: needs a plan or more allowance; 503: the voice service failed."""

    def __init__(self, msg: str, status: int = 503) -> None:
        super().__init__(msg)
        self.status = status


def month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def used_this_month(u: dict) -> int:
    v = u.get("voice_usage") or {}
    return int(v.get("chars", 0)) if v.get("month") == month() else 0


def allowance(u: dict) -> dict:
    cap = plan_for(u).limits.voice_chars_per_month
    used = used_this_month(u)
    return {"chars_per_month": cap, "used": used, "left": max(0, cap - used),
            "minutes_left": round(max(0, cap - used) / CHARS_PER_SECOND / 60, 1)}


def _key(uid: str, pid: str, line: VoiceLine) -> str:
    h = hashlib.sha256(f"{line.voice}\n{line.text}".encode()).hexdigest()[:20]
    return f"{project_prefix(uid, pid)}/voice/{h}.mp3"


def _google(text: str, voice: str) -> bytes:
    import google.auth
    import google.auth.transport.requests

    creds, project = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds.refresh(google.auth.transport.requests.Request())
    body = {"input": {"text": text}, "voice": {"languageCode": "en-US", "name": VOICES[voice][0]},
            "audioConfig": {"audioEncoding": "MP3", "sampleRateHertz": 44100, "effectsProfileId": ["headphone-class-device"]}}
    req = urllib.request.Request("https://texttospeech.googleapis.com/v1/text:synthesize", data=json.dumps(body).encode(),
                                 headers={"Authorization": f"Bearer {creds.token}", "Content-Type": "application/json",
                                          "x-goog-user-project": project or settings.gcp_project})
    with urllib.request.urlopen(req, timeout=60) as r:
        return base64.b64decode(json.load(r)["audioContent"])


def _fake(text: str, voice: str) -> bytes:
    """A soft tone as long as the line would take to say: lets everything around it be tested without Google."""
    secs = max(0.6, len(text) / CHARS_PER_SECOND)
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "v.mp3"
        ff.run([settings.ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", f"sine=frequency=220:duration={secs:.2f}",
                "-af", "volume=0.2", "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame", "-b:a", "96k", str(out)])
        return out.read_bytes()


def synthesize(text: str, voice: str) -> bytes:
    return _google(text, voice) if settings.tts == "google" else _fake(text, voice)


def _charge(uid: str, chars: int) -> None:
    """Take characters from this month's allowance, or refuse when there aren't enough."""
    state: dict = {}

    def fn(u: dict | None) -> dict | None:
        state.clear()
        if u is None:
            return None
        a = allowance(u)
        if chars > a["left"]:
            state["short"] = a
            return None
        u["voice_usage"] = {"month": month(), "chars": a["used"] + chars}
        return u

    db().transact_update(USERS, uid, fn)
    if "short" in state:
        a = state["short"]
        if not a["chars_per_month"]:
            raise VoiceError("AI voiceover comes with the Creator and Pro plans. Upgrade on the Pricing page to use it.", 402)
        raise VoiceError(f"That voiceover needs about {round(chars / CHARS_PER_SECOND)} seconds of narration and you have "
                         f"{round(a['left'] / CHARS_PER_SECOND)} seconds left this month. It renews on the 1st; Pro "
                         "includes three times as much.", 402)


def _refund(uid: str, chars: int) -> None:
    def fn(u: dict | None) -> dict | None:
        if u is None:
            return None
        u["voice_usage"] = {"month": month(), "chars": max(0, used_this_month(u) - chars)}
        return u
    db().transact_update(USERS, uid, fn)


def voice_plan(uid: str, pid: str, plan: EditPlan) -> int:
    """Make the audio for every voiceover line that doesn't have it yet. Returns the characters spoken."""
    todo: list[tuple[VoiceLine, str]] = []
    for line in plan.voiceover:
        key = _key(uid, pid, line)
        if line.audio == key and storage.exists(key):
            continue
        if storage.exists(key):  # said before in this project (an undo, or the same line again)
            _attach(line, key)
            continue
        todo.append((line, key))
    chars = sum(len(line.text) for line, _ in todo)
    if not chars:
        return 0
    _charge(uid, chars)
    done = 0
    try:
        for line, key in todo:
            audio = synthesize(line.text, line.voice)
            storage.local_path(key).write_bytes(audio)
            _attach(line, key)
            done += len(line.text)
    except Exception as e:
        _refund(uid, chars - done)
        log.exception("voiceover synthesis failed")
        raise VoiceError("The AI voice isn't responding right now, so I didn't add the voiceover. Try again in a "
                         "minute.") from e
    _settle_times(plan)
    return chars


def _attach(line: VoiceLine, key: str) -> None:
    line.audio = key
    try:
        line.duration = round(ff.probe(storage.local_path(key)).duration, 2)
    except Exception:  # noqa: BLE001 - an estimate is fine for placement
        line.duration = round(len(line.text) / CHARS_PER_SECOND, 2)


def _settle_times(plan: EditPlan) -> None:
    """Back-to-back lines placed by time were spaced by an estimate: now the real lengths are known, keep them from
    talking over each other."""
    lines = sorted((v for v in plan.voiceover if v.anchor == "time"), key=lambda v: v.start)
    for a, b in zip(lines, lines[1:]):
        end = a.start + a.duration + 0.15
        if b.start < end and b.start > a.start:
            b.start = round(end, 3)
