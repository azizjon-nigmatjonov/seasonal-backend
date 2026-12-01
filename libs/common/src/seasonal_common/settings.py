"""Settings every service reads. One ``.env`` at the workspace root."""

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def _workspace_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "services").is_dir() and (parent / "libs").is_dir():
            return parent
    return Path.cwd()


ROOT = _workspace_root()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=os.environ.get("SEASONAL_ENV_FILE", ROOT / ".env"), extra="ignore"
    )

    env: Literal["development", "production", "test"] = "development"
    app_url: str = "http://localhost:3100"
    # One SQLite file per service: <data_dir>/<service>.db
    data_dir: Path = ROOT / "data"
    timezone: str = "Asia/Tashkent"

    # Services trust each other's calls only with this token. The gateway adds it.
    internal_token: str = Field(default="dev-internal-token-change-me", min_length=16)
    # The agent authenticates to the gateway's GraphQL API with this one.
    agent_token: str = Field(default="dev-agent-token-change-me", min_length=16)
    # Signs session tokens: identity issues them, the gateway checks them.
    jwt_secret: str = Field(default="dev-insecure-secret-change-me-please!", min_length=32)
    session_days: int = 30
    cookie_name: str = "seasonal_session"
    cookie_secure: bool = False

    identity_url: str = "http://127.0.0.1:8421"
    content_url: str = "http://127.0.0.1:8422"
    market_url: str = "http://127.0.0.1:8423"
    community_url: str = "http://127.0.0.1:8424"
    agent_url: str = "http://127.0.0.1:8430"

    # --- identity ---
    admin_username: str = ""
    admin_password: str = ""
    email_backend: Literal["console", "smtp", "resend"] = "console"
    email_from: str = "Seasonal <noreply@seasonal.local>"
    smtp_host: str = "localhost"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    resend_api_key: str = ""

    # --- content: community rules (see docs/ARCHITECTURE.md) ---
    article_debate_hours: int = 24
    article_min_approvals: int = 5
    alert_confirmations: int = 5
    complaint_supporters: int = 5
    complaint_vote_hours: int = 48
    scheduler_enabled: bool = True

    # --- community: notifications in Telegram, off without a token ---
    telegram_bot_token: SecretStr = SecretStr("")
    telegram_api: str = "https://api.telegram.org"

    # --- gateway ---
    # When set, only requests carrying it are answered. The website's server adds it,
    # so nobody can skip the website through the public tunnel address.
    edge_token: str = ""
    # Addresses or networks of our own proxies, which may set X-Forwarded-For.
    trusted_proxies: str = "127.0.0.1,::1"
    chat_per_day_guest: int = 10
    chat_per_day_user: int = 50

    def database_url(self, service: str) -> str:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{self.data_dir / f'{service}.db'}"

    def check_production(self) -> None:
        """Refuse to run in production with the development secrets."""
        if self.env != "production":
            return
        weak = [
            name
            for name in ("internal_token", "agent_token", "jwt_secret")
            if getattr(self, name) == Settings.model_fields[name].default
        ]
        if weak or not self.cookie_secure:
            problems = [*weak, *([] if self.cookie_secure else ["cookie_secure=false"])]
            raise RuntimeError(f"Unsafe production settings: {', '.join(problems)}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
