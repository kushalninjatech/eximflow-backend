"""#329 accounting integrations API (ADR 0395)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_current_user, get_session_factory, get_tenant_context
from app.clients.accounting.factory import get_accounting_provider
from app.clients.accounting.oauth import get_accounting_oauth
from app.clients.kms.factory import get_key_encryption_keys
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.accounting import (
    AccountingRepositories,
    AccountingSyncLogRepository,
)
from app.schemas.auth import CurrentUser
from app.services.accounting.service import (
    AccountingOAuthCallback,
    AccountingService,
    OAuthFor,
    ProviderFor,
)


def get_accounting_providers() -> ProviderFor:
    """The provider port per key (overridden in tests with the fake)."""
    return get_accounting_provider


def get_accounting_oauth_port() -> OAuthFor:
    """The vendors' sign-in, built when first needed (overridden in tests with the fake)."""
    return get_accounting_oauth


def get_accounting_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    providers: ProviderFor = Depends(get_accounting_providers),
    oauth: OAuthFor = Depends(get_accounting_oauth_port),
) -> AccountingService:
    return AccountingService(
        ctx,
        AccountingRepositories.on(db),
        AccountingSyncLogRepository(db),
        providers=providers,
        oauth=oauth,
        keys=get_key_encryption_keys(),
        member_id=current.user_id,
    )


def get_accounting_oauth_callback(
    sessions: SessionMaker = Depends(get_session_factory),
    oauth: OAuthFor = Depends(get_accounting_oauth_port),
) -> AccountingOAuthCallback:
    """The unauthenticated callback: it opens its own tenant sessions from the state."""
    return AccountingOAuthCallback(
        sessions,
        oauth=oauth,
        keys=get_key_encryption_keys(),
        web_app_url=get_settings().web_app_url,
    )
