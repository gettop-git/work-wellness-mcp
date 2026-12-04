"""Configuration, read once from environment variables and an optional .env file.

Both processes (the tracker and the MCP server) build their Settings from the
same .env, so they always point at the same database file.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Load KEY=VALUE lines into os.environ without overriding real env vars.

    Uses python-dotenv when installed, otherwise a minimal built-in parser,
    so the project has no hard dependency on it.
    """
    if not path.exists():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
        return
    except ImportError:
        pass
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


class Settings(BaseModel):
    # Storage
    db_path: Path = PROJECT_ROOT / "data" / "activity.db"
    retention_days: int = Field(60, ge=1, le=3650)

    # Tracking rhythm
    sample_interval_sec: int = Field(5, ge=1, le=60)
    idle_gap_min: int = Field(5, ge=1, le=60, description="Inactivity longer than this is a break.")
    ignored_apps: list[str] = Field(default_factory=list, description="Process names never recorded.")

    # Coaching thresholds (minutes)
    stretch_after_min: int = Field(50, ge=10, le=240)
    walk_after_min: int = Field(120, ge=20, le=480)
    meal_after_min: int = Field(180, ge=30, le=600)
    deep_focus_min: int = Field(60, ge=10, le=240)

    # Notifications from the tracker
    notifications_enabled: bool = True
    notify_cooldown_min: int = Field(20, ge=1, le=240)

    # Daily e-mail report
    report_hour: int = Field(18, ge=0, le=23)
    report_to_email: str = ""
    from_email: str = ""
    smtp_host: str = ""
    smtp_port: int = Field(587, ge=1, le=65535)
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_use_ssl: bool = False  # True for port 465, False for STARTTLS on 587
    smtp_timeout_sec: int = Field(20, ge=1, le=120)

    user_name: str = ""

    @property
    def email_configured(self) -> bool:
        return bool(self.smtp_host and self.report_to_email and (self.from_email or self.smtp_username))


def _env_list(value: str) -> list[str]:
    return [item.strip().lower() for item in value.split(",") if item.strip()]


def build_settings(env_file: Path | None = None) -> Settings:
    """Build Settings from the environment (after loading .env)."""
    _load_dotenv(env_file or PROJECT_ROOT / ".env")
    values: dict = {}
    for name, field in Settings.model_fields.items():
        raw = os.environ.get(name.upper())
        if raw is None or raw == "":
            continue
        if name == "ignored_apps":
            values[name] = _env_list(raw)
        elif field.annotation is bool:
            values[name] = raw.strip().lower() in ("1", "true", "yes", "on")
        else:
            values[name] = raw
    settings = Settings(**values)
    if not settings.db_path.is_absolute():
        settings.db_path = PROJECT_ROOT / settings.db_path
    return settings
