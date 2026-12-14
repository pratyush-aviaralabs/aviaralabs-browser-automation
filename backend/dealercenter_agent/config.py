from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env lives at the project root (one level above backend/), not inside
# backend/ itself — anchor to it absolutely so config loads the same way
# regardless of the process's current working directory (backend/,
# project root, or wherever a systemd unit later sets cwd to).
_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class LLMConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="LLM_", env_file=_ENV_FILE, extra="ignore")

    provider: Literal["openai", "anthropic", "google"] = "anthropic"
    model: str = "claude-sonnet-5"
    system_prompt_path: str = "prompts/recovery_agent.md"
    api_key: SecretStr = SecretStr("")


class BrowserConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BROWSER_", env_file=_ENV_FILE, extra="ignore")

    engine: Literal["playwright"] = "playwright"
    headless: bool = True
    auth_state_path: Path = Path("./.auth_state.json")
    # Testing-only escape hatch: makes "Login / Refresh Session" ignore
    # the real saved session (forcing a fresh DealerCenter login, and
    # with it MFA, on every click) and never persist what it gets —
    # the real .auth_state.json the headless queue depends on is left
    # completely untouched while this is on. Scoped to
    # run_login_refresh_session only; off by default.
    force_fresh_login: bool = False


class DBConfig(BaseSettings):
    """Connection details come straight from DATABASE_URL — Supabase in dev,
    Postgres/MySQL in prod. DB_BACKEND is a dialect label for behavior that
    might ever need to branch on it; it is never used to build the URL.

    database_schema (env DATABASE_SCHEMA) is for environments where this
    app's tables share a Postgres instance/database with another,
    unrelated application (confirmed 2026-12-09: the dev Supabase project
    also hosts a separate Twilio-calling app's users/organizations/calls/
    etc. tables in the same public schema) — set it there to isolate every
    one of this app's own tables into a dedicated schema via engine.py's
    schema_translate_map, with zero change to any model's __tablename__.
    Leave unset (the default) wherever this app owns its database
    outright, e.g. the Azure VM's dedicated browser-automation database."""

    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    db_backend: Literal["supabase", "postgresql", "mysql"] = "supabase"
    database_url: str = ""
    database_schema: str | None = None


class StorageConfig(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    storage_backend: Literal["local"] = "local"
    storage_local_path: Path = Path("./invoice_pdfs")


class QueueConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QUEUE_", env_file=_ENV_FILE, extra="ignore")

    redis_url: str = "redis://localhost:6379/0"


class AuthConfig(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AUTH_", env_file=_ENV_FILE, extra="ignore")

    jwt_secret: SecretStr = SecretStr("")
    jwt_lifetime_seconds: int = 3600
    google_client_id: str = ""
    google_client_secret: str = ""


class AppConfig:
    """Aggregates the four config slices. Each slice loads its own env vars
    independently (see each class's env_prefix), so this is just a
    convenience bundle, not a second source of truth."""

    def __init__(self) -> None:
        self.llm = LLMConfig()
        self.browser = BrowserConfig()
        self.db = DBConfig()
        self.storage = StorageConfig()
        self.queue = QueueConfig()
        self.auth = AuthConfig()
