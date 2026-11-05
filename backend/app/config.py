"""Runtime configuration. Everything machine-specific comes from env vars with local defaults.

SEKT_BACKEND=local  -> SQLite + local disk + in-process worker threads (development)
SEKT_BACKEND=gcp    -> Firestore + Cloud Storage (FUSE mount) + Cloud Tasks -> worker service (production)
"""
from __future__ import annotations

import os
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Test sign-in accepts unverified "test:<uid>:<email>" tokens. Never on Google Cloud, whatever the env says.
if os.environ.get("SEKT_AUTH") == "test" and os.environ.get("SEKT_BACKEND") == "gcp":
    raise RuntimeError("SEKT_AUTH=test is not allowed with SEKT_BACKEND=gcp")

# Bump these when the legal text changes; users are asked to accept again.
TERMS_VERSION = "2026-10-27"
PRIVACY_VERSION = "2026-10-27b"


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def _find_tool(name: str) -> str:
    env = os.environ.get(name.upper())
    if env:
        return env
    local = ROOT / ".tools" / "ffmpeg" / name
    if local.exists():
        return str(local)
    return shutil.which(name) or name


def _local_secret(name: str, generate) -> str:  # noqa: ANN001
    path = ROOT / ".private" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text(generate())
        path.chmod(0o600)
    return path.read_text().strip()


@dataclass
class Settings:
    backend: str = _env("SEKT_BACKEND", "local")  # local | gcp
    role: str = _env("SEKT_ROLE", "all")  # all | api | worker
    data_dir: Path = field(default_factory=lambda: Path(_env("SEKT_DATA", str(ROOT / "data"))))
    host: str = _env("SEKT_HOST", "127.0.0.1")
    port: int = int(_env("SEKT_PORT", "5077"))
    public_origins: list[str] = field(default_factory=lambda: [o for o in _env(
        "SEKT_ORIGINS", "http://127.0.0.1:5077,http://localhost:5077,http://localhost:5078").split(",") if o])
    ffmpeg: str = field(default_factory=lambda: _find_tool("ffmpeg"))
    ffprobe: str = field(default_factory=lambda: _find_tool("ffprobe"))

    # Secrets: env on Cloud Run (from Secret Manager), generated files under .private/ locally
    app_secret: str = field(default_factory=lambda: _env("SEKT_APP_SECRET") or _local_secret(
        "app_secret", lambda: secrets.token_urlsafe(48)))

    # Google Cloud
    gcp_project: str = _env("SEKT_GCP_PROJECT", "sekt-ai")
    gcp_region: str = _env("SEKT_GCP_REGION", "us-central1")
    bucket: str = _env("SEKT_BUCKET", "sekt-ai.firebasestorage.app")
    media_mount: str = _env("SEKT_MEDIA_MOUNT", "/mnt/media")
    tasks_queue: str = _env("SEKT_TASKS_QUEUE", "sekt-jobs")
    worker_url: str = _env("SEKT_WORKER_URL", "")
    service_account: str = _env("SEKT_SERVICE_ACCOUNT", "")
    admin_emails: list[str] = field(default_factory=lambda: [e.strip().lower() for e in _env(
        "SEKT_ADMIN_EMAILS", "admin@example.com").split(",") if e.strip()])

    # Beta limits (keep the free tier free and stop one user hogging the machine)
    max_upload_bytes: int = int(_env("SEKT_MAX_UPLOAD_MB", "1024")) * 1024 * 1024
    max_asset_seconds: float = float(_env("SEKT_MAX_ASSET_MIN", "20")) * 60
    max_user_storage_bytes: int = int(float(_env("SEKT_MAX_USER_GB", "1")) * 1024**3)
    max_raw_minutes_per_day: float = float(_env("SEKT_RAW_MIN_PER_DAY", "15"))
    max_assets_per_project: int = 40
    max_active_jobs_per_user: int = 4
    max_render_minutes_per_day: float = float(_env("SEKT_RENDER_MIN_PER_DAY", "30"))
    original_retention_days: int = int(_env("SEKT_ORIGINAL_DAYS", "7"))
    require_verified_email: bool = _env("SEKT_REQUIRE_VERIFIED", "1") == "1"
    strikes_to_suspend: int = 3

    # AI
    # SEKT's own Anthropic keys: AI edits are paid for with credits (1 per Sonnet edit, 2 per Opus edit).
    # Free (sign-up) credits and paid credits run in separate pools, each with its own key and daily budget, so
    # abuse of free credits can never pause AI for paying users.
    anthropic_key: str = _env("SEKT_ANTHROPIC_KEY")  # free pool (and paid, until a paid key is set)
    anthropic_paid_key: str = _env("SEKT_ANTHROPIC_PAID_KEY")
    signup_credits: int = int(_env("SEKT_SIGNUP_CREDITS", "5"))
    signup_grants_per_day: int = int(_env("SEKT_SIGNUP_GRANTS_PER_DAY", "100"))
    signup_grants_per_ip_per_day: int = int(_env("SEKT_SIGNUP_GRANTS_PER_IP", "2"))
    free_ai_daily_budget_usd: float = float(_env("SEKT_FREE_AI_DAILY_BUDGET", "0.5"))
    ai_daily_budget_usd: float = float(_env("SEKT_AI_DAILY_BUDGET", "3"))  # paid pool
    planner: str = _env("SEKT_PLANNER", "claude_cli" if _env("SEKT_BACKEND", "local") == "local" else "credits")
    planner_model: str = _env("SEKT_PLANNER_MODEL", "sonnet")  # for the local claude CLI only
    default_model: str = _env("SEKT_DEFAULT_MODEL", "claude-sonnet-5-5")
    whisper_model: str = _env("SEKT_WHISPER_MODEL", "small")
    whisper_device: str = _env("SEKT_WHISPER_DEVICE", "auto")

    # Email (verification codes). Google Cloud has no mail-sending service, so this is any SMTP provider (default:
    # Resend's free tier). Without a password the site falls back to Firebase's verification link.
    mail: str = _env("SEKT_MAIL", "smtp" if _env("SEKT_SMTP_PASSWORD") else
                     ("log" if _env("SEKT_BACKEND", "local") == "local" else "off"))  # smtp | log | off
    smtp_host: str = _env("SEKT_SMTP_HOST", "smtp.resend.com")
    smtp_port: int = int(_env("SEKT_SMTP_PORT", "465"))
    smtp_user: str = _env("SEKT_SMTP_USER", "resend")
    smtp_password: str = _env("SEKT_SMTP_PASSWORD")
    mail_from: str = _env("SEKT_MAIL_FROM", "SEKT <no-reply@sektvideo.com>")

    # Paid plans are listed on /pricing but can't be bought until this is switched on (admins can always test in
    # the PayFast sandbox)
    billing_enabled: bool = _env("SEKT_BILLING", "0") == "1"
    # Google Play Billing in the Android app (api/play.py): on once the products exist in Play Console. The RTDN key
    # is the secret in the Pub/Sub push URL that tells us about renewals, cancellations and refunds.
    play_billing: bool = _env("SEKT_PLAY_BILLING", "0") == "1"
    play_package: str = _env("SEKT_PLAY_PACKAGE", "sekt.ai")
    play_rtdn_key: str = _env("SEKT_PLAY_RTDN_KEY", "")
    billing_testers: list[str] = field(default_factory=lambda: [e.strip().lower() for e in _env(
        "SEKT_BILLING_TESTERS", "tester@example.com").split(",") if e.strip()])  # may check out before launch
    public_api: str = _env("SEKT_PUBLIC_API", "http://127.0.0.1:5077")  # where PayFast posts payment notifications
    payfast_mode: str = _env("SEKT_PAYFAST", "sandbox")  # sandbox | live
    # Live values come from Secret Manager; the defaults are PayFast's public sandbox merchant
    payfast_merchant_id: str = _env("SEKT_PAYFAST_MERCHANT_ID", "10000100")
    payfast_merchant_key: str = _env("SEKT_PAYFAST_MERCHANT_KEY", "46f0cd694581a")
    payfast_passphrase: str = _env("SEKT_PAYFAST_PASSPHRASE", "jt7NOE43FZPn")

    ffmpeg_timeout: int = int(_env("SEKT_FFMPEG_TIMEOUT", "3000"))
    auth_mode: str = _env("SEKT_AUTH", "firebase")  # firebase | test

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)

    @property
    def verify_mode(self) -> str:
        return "link" if self.mail == "off" else "code"


settings = Settings()
