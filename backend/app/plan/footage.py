"""The footage index: what analysis learned about each uploaded file (cached as JSON per asset)."""
from __future__ import annotations

from pydantic import BaseModel, Field


class Word(BaseModel):
    w: str
    s: float
    e: float
    p: float = 1.0


class Sentence(BaseModel):
    s: float
    e: float
    text: str


class Shot(BaseModel):
    start: float
    end: float
    sharpness: float = 0.0
    brightness: float = 0.5
    motion: float = 0.0
    shake: float = 0.0
    faces: float = 0.0  # fraction of sampled frames with a face
    face_x: float | None = None  # 0..1, median horizontal face centre
    face_y: float | None = None
    speech: float = 0.0  # fraction of the shot covered by words
    loudness: float = -60.0
    score: float = 0.5
    flags: list[str] = Field(default_factory=list)
    desc: str = ""  # what is in the shot, from the vision pass (ai/vision.py)
    hook: float | None = None  # 0-1: how well it would open a short video (vision pass)
    vis: list[str] = Field(default_factory=list)  # 2-4 CLIP frame vectors, int8 base64 (media/embed.py)

    @property
    def duration(self) -> float:
        return self.end - self.start


class FaceTrack(BaseModel):
    """One unbroken stretch of a person on screen: [t, cx, cy, w, h] samples (source seconds, 0..1 of the frame)."""
    start: float
    end: float
    pts: list[list[float]] = Field(default_factory=list)


class Person(BaseModel):
    """Someone seen in a clip (media/people.py). `emb` is the face fingerprint used to match them across clips."""
    id: str
    tracks: list[FaceTrack] = Field(default_factory=list)
    emb: list[float] = Field(default_factory=list)

    @property
    def screen_time(self) -> float:
        return sum(t.end - t.start for t in self.tracks)


class AssetIndex(BaseModel):
    asset_id: str
    name: str
    kind: str = "video"
    position: int = 0
    duration: float
    width: int = 0
    height: int = 0
    fps: float = 0.0
    has_audio: bool = False
    creation_time: str = ""
    language: str = ""
    words: list[Word] = Field(default_factory=list)
    sentences: list[Sentence] = Field(default_factory=list)
    shots: list[Shot] = Field(default_factory=list)
    silences: list[tuple[float, float]] = Field(default_factory=list)
    loudness: float = -60.0
    speech_ratio: float = 0.0
    beats: list[float] = Field(default_factory=list)
    bpm: float = 0.0
    flags: list[str] = Field(default_factory=list)
    description: str = ""
    people: list[Person] | None = None  # None: not looked for yet (clips analysed before people detection)

    @property
    def aspect(self) -> float:
        return self.width / self.height if self.width and self.height else 16 / 9

    @property
    def is_speech(self) -> bool:
        return self.speech_ratio >= 0.35 and len(self.words) >= 15

    def shot_at(self, t: float) -> Shot | None:
        for sh in self.shots:
            if sh.start <= t < sh.end:
                return sh
        return self.shots[-1] if self.shots else None

    def shots_in(self, start: float, end: float) -> list[Shot]:
        return [sh for sh in self.shots if sh.end > start and sh.start < end]

    def words_in(self, start: float, end: float) -> list[Word]:
        return [w for w in self.words if w.e > start and w.s < end]


class FootageIndex(BaseModel):
    assets: dict[str, AssetIndex] = Field(default_factory=dict)

    def get(self, asset_id: str) -> AssetIndex:
        if asset_id not in self.assets:
            raise KeyError(f"unknown clip {asset_id!r}")
        return self.assets[asset_id]

    def ordered(self, kinds: tuple[str, ...] = ("video", "image")) -> list[AssetIndex]:
        """Sensible default order: recording time when every clip has it, otherwise upload order."""
        items = [a for a in self.assets.values() if a.kind in kinds]
        if items and all(a.creation_time for a in items) and len({a.creation_time for a in items}) > 1:
            return sorted(items, key=lambda a: (a.creation_time, a.position))
        return sorted(items, key=lambda a: a.position)
