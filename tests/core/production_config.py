"""A fully valid staging/production `Settings` for the production-config tests (ADR 0260, #18)."""

from __future__ import annotations

from typing import Any

from app.core.config import Settings
from app.core.constants import AppEnv

# Synthetic secrets: none of them may appear in a problem message.
SECRETS = {
    "auth_webhook_secret": "whsec_synthetic_t18_webhook",
    "field_encryption_keys": "k1:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    "anthropic_api_key": "sk-ant-synthetic-t18",
    "clerk_secret_key": "sk_synthetic_t18_clerk",
}
APP_DSN = "postgresql+asyncpg://eximflow_app:cell-app-pw-t18@db.internal:5432/eximflow"
OWNER_DSN = "postgresql+asyncpg://eximflow_owner:cell-owner-pw-t18@db.internal:5432/eximflow"


def valid(app_env: AppEnv = AppEnv.PRODUCTION, **overrides: Any) -> Settings:
    """A fully valid cell configuration, independent of the test environment and any `.env`."""
    values: dict[str, Any] = {
        "app_env": app_env,
        "auth_provider": "clerk",
        "auth_issuer": "https://clerk.example.test",
        "auth_jwks_url": "https://clerk.example.test/.well-known/jwks.json",
        "auth_authorized_parties": ["https://app.example.test"],
        "messaging_provider": "composio",
        "mailer_provider": "none",
        "field_encryption_provider": "local",
        "vector_provider": "qdrant",
        "storage_provider": "s3",
        "stream_provider": "redis",
        "rate_limiter": "redis",
        "webhook_transport": "http",
        "llm_provider_mode": "live",
        "embedding_provider": "google",
        "speech_provider_mode": "live",
        "ocr_provider": "tesseract",
        "s3_access_key": None,
        "s3_secret_key": None,
        "postgres_dsn": APP_DSN,
        "postgres_migrate_dsn": OWNER_DSN,
        "cors_origins": ["https://app.example.test"],
        "hsts": None,
        "virus_scanner": "none",
        "ai_budget_store": "redis",
        "lock_store": "redis",
        "document_renderer": "pdfium",
        "composio_provider": "composio",
        "tracking_provider": "terminal49",
        "pdf_renderer": "weasyprint",
        "screening_lists": "us_csl,uk_sl,eu_fsf,ca_sema,au_dfat",
        **SECRETS,
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


LOCAL_APP_DSN = "postgresql+asyncpg://eximflow_app:eximflow_app@localhost:55432/eximflow"
LOCAL_OWNER_DSN = "postgresql+asyncpg://eximflow_owner:eximflow_owner@localhost:55432/eximflow"
