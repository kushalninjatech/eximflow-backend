"""#648 shipping bill proposal (ADR 0720): the export declaration proposed from its document."""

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
from app.repositories.compose import ComposeRepositories
from app.repositories.customs import (
    CustomsDeclarationLineRepository,
    CustomsDeclarationRepository,
    CustomsLookupRepository,
)
from app.repositories.document import (
    DocumentFieldRepository,
    DocumentRepository,
    FieldEvidenceRepository,
)
from app.repositories.extraction import ExtractionRunRepository
from app.repositories.payments import IncentiveRepository
from app.repositories.tax_return import TaxReturnLineRepository, TaxReturnRepository
from app.services.consistency_service import ConsistencyService
from app.services.customs_our_records import OurRecords
from app.services.declaration_proposal_service import DeclarationProposalService


def get_declaration_proposal_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    repos: ComposeRepositories = Depends(get_compose_repositories),
    consistency: ConsistencyService = Depends(get_consistency_service),
) -> DeclarationProposalService:
    """Read-only: maps a filed export declaration's fields; no write, no AI (ADR 0720)."""
    declarations = CustomsDeclarationRepository(db)
    return DeclarationProposalService(
        ctx,
        DocumentRepository(db),
        DocumentFieldRepository(db),
        FieldEvidenceRepository(db),
        ExtractionRunRepository(db),
        CustomsLookupRepository(db),
        declarations,
        CustomsDeclarationLineRepository(db),
        OurRecords(ctx, repos, consistency, declarations, IncentiveRepository(db)),
        TaxReturnLineRepository(db),
        TaxReturnRepository(db),
    )
