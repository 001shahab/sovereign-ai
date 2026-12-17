"""Central configuration.

Every setting can be overridden with an environment variable (or a `.env` file
in the project root). Defaults are deliberately privacy-first:

* the server binds to localhost only,
* PII is redacted before traces are written to disk,
* traces are deleted after a retention window,
* LiteLLM telemetry and remote cost-map downloads are disabled.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
FRONTEND_DIST = ROOT_DIR / "frontend" / "dist"
STATIC_DIR = ROOT_DIR / "static"


def _bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _list(name: str) -> list[str]:
    raw = os.getenv(name, "")
    return [item.strip() for item in raw.split(",") if item.strip()]


@dataclass
class Settings:
    # Server
    host: str = field(default_factory=lambda: os.getenv("SOVEREIGN_HOST", "127.0.0.1"))
    port: int = field(default_factory=lambda: _int("SOVEREIGN_PORT", 8000))

    # Database. Filled in by app.py when a managed local Postgres is started.
    database_url: str = field(default_factory=lambda: os.getenv("DATABASE_URL", ""))

    # Security
    admin_token: str = field(default_factory=lambda: os.getenv("SOVEREIGN_ADMIN_TOKEN", ""))
    require_api_key: bool = field(default_factory=lambda: _bool("SOVEREIGN_REQUIRE_API_KEY", False))
    cors_origins: list[str] = field(default_factory=lambda: _list("SOVEREIGN_CORS_ORIGINS"))

    # Privacy & data residency
    capture_content: bool = field(default_factory=lambda: _bool("SOVEREIGN_CAPTURE_CONTENT", True))
    redact_pii_in_traces: bool = field(default_factory=lambda: _bool("SOVEREIGN_REDACT_PII", True))
    retention_days: int = field(default_factory=lambda: _int("SOVEREIGN_RETENTION_DAYS", 30))
    data_region: str = field(default_factory=lambda: os.getenv("SOVEREIGN_DATA_REGION", "eu"))

    # AI providers
    ollama_base_url: str = field(
        default_factory=lambda: os.getenv("OLLAMA_API_BASE", "http://localhost:11434")
    )
    vllm_base_url: str = field(default_factory=lambda: os.getenv("VLLM_API_BASE", ""))
    vllm_model: str = field(default_factory=lambda: os.getenv("VLLM_MODEL", ""))
    request_timeout: int = field(default_factory=lambda: _int("SOVEREIGN_REQUEST_TIMEOUT", 120))

    # Tracing export (Langfuse v3 / OpenLIT / any OTLP collector)
    otlp_endpoint: str = field(default_factory=lambda: os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", ""))
    litellm_callbacks: list[str] = field(default_factory=lambda: _list("SOVEREIGN_LITELLM_CALLBACKS"))

    # Demo data
    seed_demo: bool = field(default_factory=lambda: _bool("SOVEREIGN_SEED_DEMO", True))

    # How long a session/agent counts as "active" in the live view.
    active_window_minutes: int = field(default_factory=lambda: _int("SOVEREIGN_ACTIVE_WINDOW", 15))

    def resolved_database_url(self) -> str:
        if self.database_url:
            url = self.database_url
            # Accept the common postgres:// form and use the psycopg3 driver.
            if url.startswith("postgres://"):
                url = "postgresql://" + url[len("postgres://"):]
            if url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://"):]
            return url
        DATA_DIR.mkdir(exist_ok=True)
        return f"sqlite:///{DATA_DIR / 'sovereign.db'}"


# app.py prepares the environment (database, .env) *before* importing this
# module, so a single module-level instance is sufficient.
settings = Settings()
