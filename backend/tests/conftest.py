from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

_tmp = tempfile.mkdtemp(prefix="m007-test-")
os.environ["SEKT_DATA"] = _tmp
os.environ["SEKT_PLANNER"] = "rules"
os.environ["SEKT_AUTH"] = "test"
os.environ["SEKT_BACKEND"] = "local"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.plan.footage import AssetIndex, FootageIndex, Sentence, Shot, Word  # noqa: E402


def _words(text: str, start: float, gap: float = 0.05, dur: float = 0.3) -> list[Word]:
    out, t = [], start
    for w in text.split():
        out.append(Word(w=w, s=round(t, 3), e=round(t + dur, 3)))
        t += dur + gap
    return out


@pytest.fixture
def index() -> FootageIndex:
    """Three montage clips + one talking head with fillers and a long pause."""
    fi = FootageIndex()
    for i, (dur, score_offset) in enumerate([(12.0, 0.0), (8.0, 0.2), (15.0, -0.1)]):
        shots = []
        t = 0.0
        k = 0
        while t < dur:
            e = min(dur, t + 4.0)
            shots.append(Shot(start=t, end=e, sharpness=100 + k * 10, brightness=0.5, motion=0.3,
                              score=max(0.05, min(0.95, 0.5 + score_offset + (0.1 if k % 2 else -0.1))),
                              faces=0.6 if i == 1 else 0.0, face_x=0.7 if i == 1 else None,
                              face_y=0.4 if i == 1 else None))
            t, k = e, k + 1
        aid = f"clip{i + 1}"
        fi.assets[aid] = AssetIndex(asset_id=aid, name=f"clip{i + 1}.mp4", position=i, duration=dur, width=1920,
                                    height=1080, fps=30, has_audio=True, shots=shots)
    words = _words("Hello everyone um welcome to the show", 0.5)
    words += _words("today we talk about uh gardening", 6.0)  # pause of ~3s before this
    words += _words("let me start again", 9.0)
    words += _words("tomatoes need sun and water", 11.0)
    sentences = [Sentence(s=0.5, e=3.0, text="Hello everyone um welcome to the show"),
                 Sentence(s=6.0, e=8.0, text="today we talk about uh gardening"),
                 Sentence(s=9.0, e=10.4, text="let me start again"),
                 Sentence(s=11.0, e=12.8, text="tomatoes need sun and water")]
    fi.assets["talk"] = AssetIndex(asset_id="talk", name="talk.mp4", position=3, duration=14.0, width=1920,
                                   height=1080, fps=30, has_audio=True, words=words, sentences=sentences,
                                   speech_ratio=0.7, shots=[Shot(start=0, end=14.0, score=0.7, faces=0.9,
                                                                 face_x=0.45, face_y=0.35)])
    return fi
