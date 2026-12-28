"""Environment-based configuration.

All configuration comes from environment variables (optionally loaded from the
project-level ``.env`` file). Secrets are typed as ``SecretStr`` so they are never
rendered by ``repr()``/logging by accident.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from forgeops.paths import DEFAULT_ENV_FILE, PLACEHOLDER, PROJECT_ROOT

__all__ = ["DEFAULT_ENV_FILE", "PLACEHOLDER", "PROJECT_ROOT", "Settings", "get_settings"]


def _env_file() -> Path:
    """Allow an alternative env file (useful when an MCP client launches the server)."""
    override = os.environ.get("FORGEOPS_ENV_FILE")
    return Path(override) if override else DEFAULT_ENV_FILE


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="FORGEOPS_",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- runtime ---
    env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["console", "json"] = "console"

    # --- database ---
    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "forgeops"
    db_test_name: str = "forgeops_test"
    db_owner_user: str = "forgeops_owner"
    db_owner_password: SecretStr = SecretStr("")
    db_app_user: str = "forgeops_app"
    db_app_password: SecretStr = SecretStr("")
    db_readonly_user: str = "forgeops_readonly"
    db_readonly_password: SecretStr = SecretStr("")
    db_pool_size: int = 5
    db_max_overflow: int = 5

    # --- api / security ---
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    api_base_url: str = "http://127.0.0.1:8000"
    ui_port: int = 8501
    cors_origins: str = "http://localhost:8501,http://127.0.0.1:8501"
    jwt_secret: SecretStr = SecretStr("")
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = Field(60, ge=5, le=24 * 60)
    max_failed_logins: int = Field(5, ge=1, le=50)
    lockout_minutes: int = Field(15, ge=1, le=24 * 60)

    # --- demo data ---
    demo_user_password: SecretStr = SecretStr("ForgeOps-Demo-2026!")
    seed: int = 42

    # --- partnersync ---
    partner_master_secret: SecretStr = SecretStr("")
    inbound_dir: str = "data/inbound"
    scheduler_enabled: bool = False
    scheduler_interval_seconds: int = Field(300, ge=10)
    partner_simulator_enabled: bool = True

    # --- sql lab ---
    sql_statement_timeout_ms: int = Field(15000, ge=500, le=120000)
    sql_max_rows: int = Field(5000, ge=10, le=100000)

    # --- resolveiq ---
    llm_provider: Literal["offline", "anthropic"] = "offline"
    anthropic_api_key: SecretStr = Field(
        SecretStr(""), validation_alias=AliasChoices("ANTHROPIC_API_KEY", "FORGEOPS_ANTHROPIC_API_KEY")
    )
    anthropic_model: str = "claude-opus-5-5"
    llm_effort: Literal["low", "medium", "high", "xhigh", "max"] = "high"
    llm_max_tokens: int = Field(16000, ge=1024, le=64000)
    llm_timeout_seconds: int = Field(180, ge=10, le=900)
    llm_max_tool_rounds: int = Field(10, ge=1, le=30)
    llm_enable_fallbacks: bool = True
    llm_fallback_to_offline: bool = True

    # --- mcp ---
    mcp_service_username: str = "svc.resolveiq-mcp"

    @field_validator("cors_origins")
    @classmethod
    def _strip_origins(cls, value: str) -> str:
        return ",".join(o.strip() for o in value.split(",") if o.strip())

    # ------------------------------------------------------------------ helpers
    @property
    def cors_origin_list(self) -> list[str]:
        return [o for o in self.cors_origins.split(",") if o]

    @property
    def is_production(self) -> bool:
        return self.env == "production"

    @property
    def inbound_path(self) -> Path:
        path = Path(self.inbound_dir)
        return path if path.is_absolute() else PROJECT_ROOT / path

    def _url(self, user: str, password: SecretStr, database: str | None = None) -> str:
        db = database or self.db_name
        return (
            f"postgresql+psycopg://{quote(user, safe='')}:{quote(password.get_secret_value(), safe='')}"
            f"@{self.db_host}:{self.db_port}/{quote(db, safe='')}"
        )

    def app_database_url(self, database: str | None = None) -> str:
        return self._url(self.db_app_user, self.db_app_password, database)

    def owner_database_url(self, database: str | None = None) -> str:
        return self._url(self.db_owner_user, self.db_owner_password, database)

    def readonly_database_url(self, database: str | None = None) -> str:
        return self._url(self.db_readonly_user, self.db_readonly_password, database)

    def configuration_problems(self) -> list[str]:
        """Return human-readable configuration problems (empty list = OK)."""
        problems: list[str] = []
        for name in (
            "db_owner_password",
            "db_app_password",
            "db_readonly_password",
            "jwt_secret",
            "partner_master_secret",
        ):
            value = getattr(self, name).get_secret_value()
            if not value or value == PLACEHOLDER:
                problems.append(f"FORGEOPS_{name.upper()} is not set (run: python -m forgeops.cli init-env)")
        if len(self.jwt_secret.get_secret_value()) < 32:
            problems.append("FORGEOPS_JWT_SECRET must be at least 32 characters long")
        if self.is_production and self.demo_user_password.get_secret_value() == "ForgeOps-Demo-2026!":
            problems.append("The default demo password must not be used when FORGEOPS_ENV=production")
        if self.llm_provider == "anthropic" and not self.anthropic_model:
            problems.append("FORGEOPS_ANTHROPIC_MODEL must be set when FORGEOPS_LLM_PROVIDER=anthropic")
        return problems

    def safe_summary(self) -> dict[str, object]:
        """Configuration view that is safe to display (secrets masked)."""

        def mask(secret: SecretStr) -> str:
            raw = secret.get_secret_value()
            return "not set" if not raw or raw == PLACEHOLDER else "set (hidden)"

        return {
            "environment": self.env,
            "log_level": self.log_level,
            "database": f"{self.db_host}:{self.db_port}/{self.db_name}",
            "db_roles": {
                "owner": self.db_owner_user,
                "app": self.db_app_user,
                "readonly": self.db_readonly_user,
            },
            "db_passwords": {
                "owner": mask(self.db_owner_password),
                "app": mask(self.db_app_password),
                "readonly": mask(self.db_readonly_password),
            },
            "api_base_url": self.api_base_url,
            "jwt_secret": mask(self.jwt_secret),
            "jwt_expire_minutes": self.jwt_expire_minutes,
            "partner_master_secret": mask(self.partner_master_secret),
            "scheduler_enabled": self.scheduler_enabled,
            "partner_simulator_enabled": self.partner_simulator_enabled,
            "sql_statement_timeout_ms": self.sql_statement_timeout_ms,
            "sql_max_rows": self.sql_max_rows,
            "llm_provider": self.llm_provider,
            "anthropic_model": self.anthropic_model,
            "anthropic_api_key": mask(self.anthropic_api_key),
            "llm_effort": self.llm_effort,
            "llm_fallback_to_offline": self.llm_fallback_to_offline,
            "mcp_service_username": self.mcp_service_username,
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    env_file = _env_file()
    return Settings(_env_file=env_file if env_file.exists() else None)  # type: ignore[call-arg]
