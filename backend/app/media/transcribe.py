"""Speech to text with word timings (faster-whisper). CUDA if it works, otherwise CPU int8."""
from __future__ import annotations

import logging
import threading
from typing import Callable

import numpy as np

from ..config import settings

log = logging.getLogger(__name__)
_model = None
_lock = threading.Lock()
# Whisper tends to "clean up" disfluencies; this prompt nudges it to keep ums and uhs so we can cut them.
FILLER_PROMPT = "Umm, so, uh, I was like, hmm, you know... Okay. Uh, let me think. Um."


def _load():
    global _model
    if _model is not None:
        return _model
    from faster_whisper import WhisperModel

    device = settings.whisper_device
    if device in ("auto", "cuda"):
        # Pascal cards (GTX 10xx) have no fast fp16, so try int8 then float32 before giving up on the GPU
        for compute in ("int8_float16", "int8", "float32"):
            try:
                m = WhisperModel(settings.whisper_model, device="cuda", compute_type=compute)
                # 4 GB cards fail lazily; a real tiny inference proves it works
                list(m.transcribe(np.zeros(16000, dtype="float32"), language="en")[0])
                _model = m
                log.info("whisper on CUDA (%s)", compute)
                return _model
            except Exception as e:  # noqa: BLE001 - any CUDA failure falls back silently
                log.info("whisper CUDA %s unavailable (%s)", compute, str(e)[:120])
        log.info("whisper using CPU")
    _model = WhisperModel(settings.whisper_model, device="cpu", compute_type="int8", cpu_threads=6)
    return _model


def transcribe(audio: "np.ndarray", duration: float, on_progress: Callable[[float], None] | None = None,
               should_cancel: Callable[[], bool] | None = None) -> dict:
    with _lock:  # one transcription at a time: RAM is the constraint on this machine
        model = _load()
        segments, info = model.transcribe(
            audio, word_timestamps=True, vad_filter=True, vad_parameters={"min_silence_duration_ms": 400},
            initial_prompt=FILLER_PROMPT, condition_on_previous_text=False, beam_size=5,
        )
        words, sentences = [], []
        for seg in segments:
            if should_cancel and should_cancel():
                raise InterruptedError()
            seg_words = [w for w in (seg.words or []) if w.word.strip()]
            for w in seg_words:
                words.append({"w": w.word.strip(), "s": round(float(w.start), 3), "e": round(float(w.end), 3),
                              "p": round(float(w.probability), 3)})
            if seg_words and seg.text.strip():
                sentences.append({"s": round(float(seg_words[0].start), 3), "e": round(float(seg_words[-1].end), 3),
                                  "text": seg.text.strip()})
            if on_progress and duration:
                on_progress(min(1.0, seg.end / duration))
        return {"language": info.language, "language_probability": round(info.language_probability, 3),
                "words": words, "sentences": sentences}
