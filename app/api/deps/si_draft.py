"""#233 si draft (ADR 0353)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_compose_repositories, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.compose import ComposeRepositories
from app.repositories.si_draft import SiDraftRepository
from app.services.si_draft_service import SiDraftService


def get_si_draft_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
) -> SiDraftService:
    """The shipping instructions draft; its master values come from the compose loader."""
    return SiDraftService(ctx, SiDraftRepository(db), repos)
