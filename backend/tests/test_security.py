"""Regression tests for the security review (2026-10-28)."""
from __future__ import annotations

import json
import subprocess
from types import SimpleNamespace

import pytest

from app import security
from app.config import settings
from app.crypto import sign, verify
from app.media import ffmpeg as ff
from app.render.captions import esc
from app.storage import original_key


def _req(xff: str, peer: str = "10.0.0.1"):
    return SimpleNamespace(headers={"x-forwarded-for": xff}, client=SimpleNamespace(host=peer))


def test_client_ip_ignores_forged_forwarded_for(monkeypatch):
    monkeypatch.setattr(settings, "backend", "gcp")
    # the client sent "1.2.3.4"; Google's front end appended the address it really saw
    assert security.client_ip(_req("1.2.3.4, 203.0.113.9")) == "203.0.113.9"
    assert security.client_ip(_req("203.0.113.9")) == "203.0.113.9"
    monkeypatch.setattr(settings, "backend", "local")
    assert security.client_ip(_req("1.2.3.4")) == "10.0.0.1"  # no proxy locally: the header means nothing


@pytest.mark.parametrize("ext,stored", [(".mp4", ".mp4"), (".MOV", ".mov"), (".m3u8", ".bin"), (".ffconcat", ".bin"),
                                        (".txt", ".bin"), ("", ".bin"), (".mp4/../x", ".bin")])
def test_uploads_keep_only_media_extensions(ext, stored):
    assert original_key("u1", "a1", ext).endswith("a1" + stored)


def _fake_probe(monkeypatch, format_name: str):
    out = {"format": {"format_name": format_name, "duration": "5"},
           "streams": [{"codec_type": "video", "codec_name": "h264", "width": 640, "height": 360,
                        "avg_frame_rate": "30/1"}]}
    monkeypatch.setattr(ff, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, json.dumps(out).encode(), b""))


@pytest.mark.parametrize("fmt", ["hls", "concat", "tty", "lavfi"])
def test_probe_rejects_playlists_and_scripts(monkeypatch, fmt):
    _fake_probe(monkeypatch, fmt)
    with pytest.raises(ff.FFmpegError, match="unsupported file format"):
        ff.probe(__import__("pathlib").Path("/x"))


def test_probe_accepts_camera_formats(monkeypatch):
    _fake_probe(monkeypatch, "mov,mp4,m4a,3gp,3g2,mj2")
    assert ff.probe(__import__("pathlib").Path("/x")).kind == "video"


def test_caption_text_cannot_start_new_subtitle_lines():
    out = esc("hi\r[Script Info]\nDialogue: x {\\pos(1,1)}")
    assert "\r" not in out and "\n" not in out and " " not in out and "{" not in out and "\\" not in out


def test_signature_check_survives_junk():
    good = sign("a", "b")
    assert verify(good, "a", "b")
    assert not verify("ünïcödé", "a", "b")  # used to raise TypeError -> 500
    assert not verify("", "a", "b")


def test_test_auth_refused_on_gcp():
    r = subprocess.run([__import__("sys").executable, "-c", "import app.config"], capture_output=True, text=True,
                       env={**__import__("os").environ, "SEKT_AUTH": "test", "SEKT_BACKEND": "gcp"},
                       cwd=__import__("pathlib").Path(__file__).resolve().parents[1])
    assert r.returncode != 0 and "not allowed" in r.stderr
