"""Suggestion chips under the chat box, picked from the state of the edit. A chip is either a direct edit (ordinary
operations sent to /edit: no AI, free) or a chat prompt. A prompt that rules.py can do is free; any other one runs
the AI and costs a credit like any chat edit, so the chip says so (`ai`). Both are enforced by the endpoints the
chips call, not by this list."""
from __future__ import annotations

from ..ai.rules import try_rules
from .footage import FootageIndex
from .schema import EditPlan

MAX_CHIPS = 4


def _chat(cid: str, label: str, prompt: str, n: int) -> dict:
    return {"id": cid, "label": label, "kind": "chat", "prompt": prompt, "ai": try_rules(prompt, n) is None}


def suggestions(plan: EditPlan, index: FootageIndex, selected: str | None = None) -> list[dict]:
    if not plan.segments:
        return []
    n = len(plan.segments)
    out: list[dict] = []
    seg = next((s for s in plan.segments if s.id == selected), None)
    if seg:
        pos = plan.segments.index(seg) + 1
        if seg.speed < 1.9:
            out.append({"id": "speed", "label": "Speed up", "kind": "edit", "ai": False,
                        "ops": [{"op": "speed", "factor": round(min(4.0, seg.speed * 1.5), 2), "segment": seg.id}],
                        "edit_label": f"Sped up clip {pos}"})
        if seg.hold == 0:
            out.append({"id": "freeze", "label": "Freeze", "kind": "edit", "ai": False,
                        "ops": [{"op": "freeze", "segment": seg.id, "seconds": 1.5}], "edit_label": f"Froze the end of clip {pos}"})
        out.append(_chat("replace", "Replace", f"Replace clip {pos} with a better shot", n))
    speech = any(a.words for a in index.assets.values())
    if speech and not plan.captions.enabled:
        out.append(_chat("captions", "Add captions", "add captions", n))
    if plan.total_duration() > 60:
        out.append(_chat("short", "Cut to 45 s", "make it 45 seconds", n))
    if not plan.music.track:
        out.append(_chat("music", "Add music", "add upbeat music", n))
    if speech and not plan.cleanup.fillers:
        out.append(_chat("fillers", "Remove ums", "remove filler words", n))
    if not any(t.kind == "title" for t in plan.texts):
        out.append(_chat("hook", "Add a hook", "add a hook", n))
    if len(out) < MAX_CHIPS:
        out.append(_chat("punchier", "Make it punchier", "make it punchier and more engaging", n))
    return out[:MAX_CHIPS]
