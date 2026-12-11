from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..plan.footage import FootageIndex
from ..plan.schema import EditPlan


@dataclass
class PlannerRequest:
    message: str
    plan: EditPlan
    index: FootageIndex
    version: int
    versions: list[dict[str, Any]]
    tracks: list[dict[str, Any]]
    history: list[dict[str, str]] = field(default_factory=list)
    scope_asset: str | None = None
    error: str | None = None  # set on the retry after invalid output
    env: Any = None  # the agent's tools (ai/agent.py AgentEnv)
    fence: str = ""  # marker around untrusted data: secret, stable per project so the cached prefix stays valid
    reference: dict | None = None  # the measured style of the project's reference video
    focus: dict | None = None  # where the user is looking: {"playhead", "clip_at_playhead", "selected_clip"}
    voice_allowed: bool = False  # AI voiceover is on the user's plan
    mode: str = "edit"  # "edit"; "outline": plan a beat sheet, change nothing; "build": cut the video to `outline`
    outline: list[dict] | None = None  # the beat sheet the user approved (build mode)
    taste: list[str] = field(default_factory=list)  # the user's saved editing preferences (taste.py)


@dataclass
class PlannerResult:
    reply: str = ""
    ops: list[dict[str, Any]] = field(default_factory=list)
    action: dict[str, Any] | None = None  # {"type": "undo"|"redo"|"revert"|"export", ...}
    question: dict[str, Any] | None = None  # {"text": str, "options": [str, ...]}
    suggestions: list[str] = field(default_factory=list)  # next steps the AI proposes, shown as chips
    outline: list[dict] | None = None  # outline mode: the beat sheet (ai/outline.py)
    preference: str | None = None  # when the user corrected an earlier choice: a rule they may want remembered
    source: str = "llm"
    seconds: float = 0.0
    usage: dict[str, Any] = field(default_factory=dict)


class Planner(Protocol):
    name: str

    def plan(self, req: PlannerRequest) -> PlannerResult: ...
