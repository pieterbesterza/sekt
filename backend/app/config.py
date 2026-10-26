"""Runtime configuration. Everything machine-specific comes from env vars with local defaults."""
from __future__ import annotations

import os
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _find_tool(name: str) -> str:
    env = os.environ.get(name.upper())
    if env:
        return env
    local = ROOT / ".tools" / "ffmpeg" / name
    if local.exists():
        return str(local)
    found = shutil.which(name)
    return found or name


def _secret_key() -> str:
    env = os.environ.get("M007_SECRET_KEY")
    if env:
        return env
    path = ROOT / ".private" / "secret_key"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(secrets.token_urlsafe(48))
        path.chmod(0o600)
    return path.read_text().strip()


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(os.environ.get("M007_DATA", ROOT / "data")))
    database_url: str = os.environ.get("M007_DATABASE_URL", "")
    host: str = os.environ.get("M007_HOST", "127.0.0.1")
    port: int = int(os.environ.get("M007_PORT", "5077"))
    ffmpeg: str = field(default_factory=lambda: _find_tool("ffmpeg"))
    ffprobe: str = field(default_factory=lambda: _find_tool("ffprobe"))
    secret_key: str = field(default_factory=_secret_key)
    secure_cookies: bool = os.environ.get("M007_SECURE_COOKIES", "0") == "1"

    # Per-user limits (keep one user from hogging the machine)
    max_upload_bytes: int = int(os.environ.get("M007_MAX_UPLOAD_MB", "2048")) * 1024 * 1024
    max_asset_seconds: float = float(os.environ.get("M007_MAX_ASSET_MIN", "45")) * 60
    max_user_storage_bytes: int = int(os.environ.get("M007_MAX_USER_GB", "20")) * 1024**3
    max_assets_per_project: int = 80
    max_active_jobs_per_user: int = 6
    max_render_minutes_per_day: float = float(os.environ.get("M007_RENDER_MIN_PER_DAY", "120"))

    # AI
    planner: str = os.environ.get("M007_PLANNER", "claude_cli")  # claude_cli | rules
    planner_model: str = os.environ.get("M007_PLANNER_MODEL", "sonnet")
    whisper_model: str = os.environ.get("M007_WHISPER_MODEL", "small")
    whisper_device: str = os.environ.get("M007_WHISPER_DEVICE", "auto")  # auto | cpu | cuda

    # Subprocess safety
    ffmpeg_timeout: int = int(os.environ.get("M007_FFMPEG_TIMEOUT", "3600"))

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if not self.database_url:
            self.database_url = f"sqlite:///{self.data_dir / 'app.db'}"


settings = Settings()
