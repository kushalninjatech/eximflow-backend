"""Application settings — pydantic-settings, the single source of config truth."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.constants import AppEnv


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # App
    app_env: AppEnv = AppEnv.DEVELOPMENT
    app_version: str = "0.1.0"
    log_level: str = "INFO"
    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    # Cell (ADR 0003): which regional stack this process belongs to. On every log line and trace.
    cell_id: str = "local-1"
    region: str = "local"

    # Postgres. The app role has no BYPASSRLS and owns nothing; the owner role runs migrations only
    # (ADR 0006).
    postgres_dsn: SecretStr = SecretStr(
        "postgresql+asyncpg://eximflow_app:eximflow_app@localhost:55432/eximflow"
    )
    postgres_migrate_dsn: SecretStr = SecretStr(
        "postgresql+asyncpg://eximflow_owner:eximflow_owner@localhost:55432/eximflow"
    )
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout_s: float = 10.0
    db_statement_timeout_ms: int = 15_000
    # A transaction-mode pooler (PgBouncer) routes statements across server connections, which
    # breaks asyncpg's prepared-statement caches. Turn this on when one sits in front of Postgres.
    db_transaction_pooler: bool = False

    # Redis: cache, locks, rate limits, SSE fan-out. The Celery broker uses its own db.
    redis_url: SecretStr = SecretStr("redis://localhost:56379/0")
    celery_broker_url: SecretStr = SecretStr("redis://localhost:56379/1")

    # Vectors (ADR 0005): qdrant | fake
    vector_provider: str = "qdrant"
    qdrant_url: str = "http://localhost:6333"
    qdrant_api_key: SecretStr | None = None

    # Object storage: s3 | fake. RustFS locally (ADR 0007), S3 in cells.
    storage_provider: str = "s3"
    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_region: str = "us-east-1"
    s3_bucket: str = "eximflow-local"
    s3_access_key: SecretStr = SecretStr("rustfsadmin")
    s3_secret_key: SecretStr = SecretStr("rustfsadmin")

    # Auth: fake (development/test only) | clerk | oidc. Clerk is OIDC with Clerk's claim layout.
    auth_provider: str = "fake"
    auth_issuer: str | None = (
        None  # Clerk: your Frontend API URL, e.g. https://<app>.clerk.accounts.dev
    )
    auth_jwks_url: str | None = None  # Clerk: <issuer>/.well-known/jwks.json
    auth_audience: str | None = None
    # Dotted claim paths for the organization id, tried in order (Clerk v2 `o.id`, v1 `org_id`).
    auth_org_claims: list[str] = Field(default_factory=lambda: ["o.id", "org_id"])
    auth_authorized_parties: list[str] = Field(default_factory=list)
    auth_leeway_s: int = 10
    # Clerk webhooks (Svix) signing secret, for user/org provisioning.
    auth_webhook_secret: SecretStr | None = None

    # Tracing: OTLP/HTTP export only when an endpoint is set.
    otel_service_name: str = "eximflow"
    otel_exporter_otlp_endpoint: str | None = None

    # Readiness: how long each dependency check may take.
    readiness_timeout_s: float = 2.0

    @property
    def is_prod(self) -> bool:
        return self.app_env is AppEnv.PRODUCTION

    @property
    def allows_fakes(self) -> bool:
        return self.app_env in (AppEnv.DEVELOPMENT, AppEnv.TEST)


@lru_cache
def get_settings() -> Settings:
    return Settings()
