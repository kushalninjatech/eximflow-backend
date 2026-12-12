"""#647 checklist check

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_compose_repositories,
    get_consistency_service,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.compose import ComposeRepositories
from app.repositories.customs import (
    CustomsChecklistFindingRepository,
    CustomsChecklistRepository,
    CustomsDeclarationRepository,
    CustomsJobRepository,
    CustomsLookupRepository,
)
from app.repositories.extraction import ExtractionRunRepository as _ExtractionRuns
from app.repositories.payments import IncentiveRepository as _Incentives
from app.services.consistency_service import ConsistencyService
from app.services.customs_checklist_check_service import (
    CustomsChecklistCheckService,
)


def get_customs_checklist_check_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
    consistency: ConsistencyService = Depends(get_consistency_service),
) -> CustomsChecklistCheckService:
    """The broker's checklist compared with our records (ADR 0720): deterministic, no AI."""
    return CustomsChecklistCheckService(
        ctx,
        CustomsJobRepository(db),
        CustomsChecklistRepository(db),
        CustomsChecklistFindingRepository(db),
        CustomsDeclarationRepository(db),
        CustomsLookupRepository(db),
        repos,
        consistency,
        _Incentives(db),
        _ExtractionRuns(db),
        AuditRepository(db),
        EventRepository(db),
    )
