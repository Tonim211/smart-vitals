"""Runtime settings — read from environment variables / the git-ignored .env file (R7: no secrets in code).

In ``SV_ENV=production`` the service refuses to start without ``SV_SECRET_KEY`` and ``SV_DEVICE_API_KEY``.
In development, missing secrets are replaced by random per-process values and a warning is logged,
so nothing secret ever has to be written into the repository.
"""
from __future__ import annotations

import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
log = logging.getLogger("smartvitals.config")

try:                                  # optional: load .env for local runs (docker-compose passes env directly)
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class Settings:
    env: str = field(default_factory=lambda: os.getenv("SV_ENV", "development"))
    secret_key: str = field(default_factory=lambda: os.getenv("SV_SECRET_KEY", ""))
    device_api_key: str = field(default_factory=lambda: os.getenv("SV_DEVICE_API_KEY", ""))
    demo_password: str = field(default_factory=lambda: os.getenv("SV_DEMO_PASSWORD", ""))
    token_minutes: int = field(default_factory=lambda: int(os.getenv("SV_TOKEN_MINUTES", "30")))
    database_url: str = field(default_factory=lambda: os.getenv("SV_DATABASE_URL", f"sqlite:///{ROOT / 'data' / 'smartvitals.db'}"))
    model_dir: Path = field(default_factory=lambda: Path(os.getenv("SV_MODEL_DIR", str(ROOT / "models"))))
    mqtt_enabled: bool = field(default_factory=lambda: _bool("SV_MQTT_ENABLED", True))
    mqtt_host: str = field(default_factory=lambda: os.getenv("SV_MQTT_HOST", "localhost"))
    mqtt_port: int = field(default_factory=lambda: int(os.getenv("SV_MQTT_PORT", "1883")))
    mqtt_topic: str = field(default_factory=lambda: os.getenv("SV_MQTT_TOPIC", "medlink/+/+/vitals"))
    control_topic: str = field(default_factory=lambda: os.getenv("SV_CONTROL_TOPIC", "medlink/control/faults"))
    sim_control_enabled: bool = field(default_factory=lambda: _bool("SV_SIM_CONTROL", True))
    cors_origins: list[str] = field(default_factory=lambda: [o.strip() for o in os.getenv(
        "SV_CORS_ORIGINS", "http://localhost:5173,http://localhost:8080,http://127.0.0.1:5173").split(",") if o.strip()])
    escalate_after_min: int = field(default_factory=lambda: int(os.getenv("SV_ESCALATE_AFTER_MIN", "5")))
    attribution: bool = field(default_factory=lambda: _bool("SV_ATTRIBUTION", True))

    def __post_init__(self):
        if self.env == "production":
            missing = [n for n, v in (("SV_SECRET_KEY", self.secret_key), ("SV_DEVICE_API_KEY", self.device_api_key)) if not v]
            if missing:
                raise RuntimeError(f"Missing required secrets in production: {', '.join(missing)}")
            if len(self.secret_key) < 32:
                raise RuntimeError("SV_SECRET_KEY must be at least 32 characters")
        if not self.secret_key:
            self.secret_key = secrets.token_urlsafe(48)
            log.warning("SV_SECRET_KEY not set — using a random per-process key (tokens reset on restart)")
        if not self.device_api_key:
            self.device_api_key = secrets.token_urlsafe(24)
            log.warning("SV_DEVICE_API_KEY not set — HTTP device ingest disabled until one is configured")
        if not self.demo_password:
            self.demo_password = secrets.token_urlsafe(9)
            log.warning("SV_DEMO_PASSWORD not set — demo clinicians got a random password: %s", self.demo_password)


settings = Settings()
