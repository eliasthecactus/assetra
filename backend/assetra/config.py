"""Process configuration from environment variables.

Secrets support a ``<NAME>_FILE`` variant (Docker/Kubernetes secrets). Everything else
(auth sources, modules, roles) lives in the database and is managed through the admin API, or declared in
the optional ``assetra.yaml`` (``ASSETRA_CONFIG_FILE``) that is applied at start.
"""

from __future__ import annotations

import logging
import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url

log = logging.getLogger(__name__)

_FILE_VARIANTS = ("DATABASE_PASSWORD", "ASSETRA_SECRET_KEY")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", populate_by_name=True)

    database_url: str = Field("sqlite+aiosqlite:///./data/assetra.db", alias="DATABASE_URL")
    database_password: SecretStr | None = Field(None, alias="DATABASE_PASSWORD")
    secret_key: SecretStr | None = Field(None, alias="ASSETRA_SECRET_KEY")
    base_url: str = Field("http://localhost:8000", alias="ASSETRA_BASE_URL")
    data_dir: Path = Field(Path("./data"), alias="ASSETRA_DATA_DIR")
    static_dir: Path | None = Field(None, alias="ASSETRA_STATIC_DIR")
    trusted_proxies: Annotated[list[str], NoDecode] = Field(
        default_factory=list, alias="ASSETRA_TRUSTED_PROXIES"
    )
    log_level: str = Field("INFO", alias="ASSETRA_LOG_LEVEL")
    log_json: bool = Field(True, alias="ASSETRA_LOG_JSON")
    metrics_enabled: bool = Field(False, alias="ASSETRA_METRICS")
    session_idle_minutes: int = Field(60, alias="ASSETRA_SESSION_IDLE_MINUTES")
    session_absolute_hours: int = Field(12, alias="ASSETRA_SESSION_ABSOLUTE_HOURS")
    reauth_window_minutes: int = Field(10, alias="ASSETRA_REAUTH_WINDOW_MINUTES")
    max_import_bytes: int = Field(20 * 1024 * 1024, alias="ASSETRA_MAX_IMPORT_BYTES")
    run_migrations_on_start: bool = Field(True, alias="ASSETRA_MIGRATE_ON_START")
    # Configuration as code: optional assetra.yaml applied at every start (see assetra.config_as_code).
    config_file: Path | None = Field(None, alias="ASSETRA_CONFIG_FILE")
    config_strict: bool = Field(True, alias="ASSETRA_CONFIG_STRICT")
    # Job runner and outbox (since 1.2, see ADR 0007).
    jobs_enabled: bool = Field(True, alias="ASSETRA_JOBS_ENABLED")
    jobs_concurrency: int = Field(2, ge=1, le=64, alias="ASSETRA_JOBS_CONCURRENCY")
    jobs_poll_seconds: float = Field(5.0, gt=0, le=300, alias="ASSETRA_JOBS_POLL_SECONDS")
    jobs_lease_seconds: int = Field(60, ge=10, le=3600, alias="ASSETRA_JOBS_LEASE_SECONDS")
    jobs_shutdown_grace_seconds: float = Field(
        20.0, ge=0, le=600, alias="ASSETRA_JOBS_SHUTDOWN_GRACE_SECONDS"
    )
    jobs_retention_days: int = Field(30, ge=1, alias="ASSETRA_JOBS_RETENTION_DAYS")
    events_retention_days: int = Field(7, ge=1, alias="ASSETRA_EVENTS_RETENTION_DAYS")
    connector_run_retention_days: int = Field(90, ge=1, alias="ASSETRA_CONNECTOR_RUN_RETENTION_DAYS")
    timezone: str = Field("UTC", alias="ASSETRA_TIMEZONE")
    outbound_deny_cidrs: Annotated[list[str], NoDecode] = Field(
        default_factory=list, alias="ASSETRA_OUTBOUND_DENY_CIDRS"
    )
    worker_id: str | None = Field(None, alias="ASSETRA_WORKER_ID")

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, v: str) -> str:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(v)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError(f"unknown time zone {v!r}") from None
        return v

    @field_validator("outbound_deny_cidrs", mode="before")
    @classmethod
    def _split_cidrs(cls, v: object) -> object:
        if isinstance(v, str):
            v = [p.strip() for p in v.split(",") if p.strip()]
        if isinstance(v, list):
            import ipaddress

            for item in v:
                ipaddress.ip_network(str(item), strict=False)
        return v

    @field_validator("worker_id", mode="before")
    @classmethod
    def _empty_worker(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("config_file", mode="before")
    @classmethod
    def _empty_path(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("trusted_proxies", mode="before")
    @classmethod
    def _split_proxies(cls, v: object) -> object:
        if isinstance(v, str):
            return [p.strip() for p in v.split(",") if p.strip()]
        return v

    @property
    def cookie_secure(self) -> bool:
        return urlsplit(self.base_url).scheme == "https"

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    def effective_database_url(self) -> str:
        """DATABASE_URL with DATABASE_PASSWORD injected (never logged)."""
        url = make_url(self.database_url)
        if self.database_password is not None:
            url = url.set(password=self.database_password.get_secret_value())
        if url.get_backend_name() == "sqlite" and url.database and url.database != ":memory:":
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        return url.render_as_string(hide_password=False)

    def secret_key_bytes(self) -> bytes:
        if self.secret_key is None:
            raise RuntimeError("secret key not loaded; call ensure_secret_key() first")
        return self.secret_key.get_secret_value().encode()

    def ensure_secret_key(self) -> None:
        """Use ASSETRA_SECRET_KEY, or generate and persist one under the data dir (standalone mode)."""
        if self.secret_key is not None:
            return
        key_file = self.data_dir / "secret_key"
        if key_file.exists():
            self.secret_key = SecretStr(key_file.read_text().strip())
            return
        self.data_dir.mkdir(parents=True, exist_ok=True)
        key = secrets.token_urlsafe(48)
        key_file.write_text(key)
        key_file.chmod(0o600)
        # Logs the key file path, never the key itself (semgrep: logger-credential-disclosure).
        # nosemgrep
        log.warning(
            "ASSETRA_SECRET_KEY not set; generated %s. Back this key up separately from the database.",
            key_file,
        )
        self.secret_key = SecretStr(key)


def _apply_file_variants() -> None:
    for name in _FILE_VARIANTS:
        path = os.environ.get(f"{name}_FILE")
        if path and name not in os.environ:
            os.environ[name] = Path(path).read_text().strip()


@lru_cache
def get_settings() -> Settings:
    _apply_file_variants()
    settings = Settings()
    settings.ensure_secret_key()
    return settings
