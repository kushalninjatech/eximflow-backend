"""#690 onboarding review

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    bank_account_service,
    get_company_service,
    get_current_user,
    get_numbering_service,
    get_party_service,
    get_product_service,
    get_tenant_context,
)
from app.core.access_policy import FieldClass, SensitiveResource, field_visible
from app.core.tenancy import TenantContext
from app.repositories.imports import MasterDataLookupRepository
from app.repositories.numbering import NumberingRepository
from app.repositories.onboarding_import import OnboardingRepositories
from app.schemas.auth import CurrentUser
from app.services.company_service import CompanyService
from app.services.numbering_service import NumberingService
from app.services.onboarding_review_service import (
    OnboardingReviewService,
    ReviewCreators,
)
from app.services.party_service import PartyService
from app.services.product_service import ProductService


def get_onboarding_review_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    parties: PartyService = Depends(get_party_service),
    products: ProductService = Depends(get_product_service),
    company: CompanyService = Depends(get_company_service),
    numbering: NumberingService = Depends(get_numbering_service),
) -> OnboardingReviewService:
    """Reviewing an onboarding import (ADR 0724): accepted proposals are created by the services
    manual entry uses, on the request's transaction; bank numbers show to `bank:reveal` only."""
    return OnboardingReviewService(
        ctx,
        db,
        OnboardingRepositories.on(db),
        ReviewCreators(
            lookup=MasterDataLookupRepository(db),
            parties=parties,
            products=products,
            company=company,
            banks=bank_account_service(db, ctx, reveal=False, permissions=current.permissions),
            numbering=numbering,
            series=NumberingRepository(db),
        ),
        permissions=current.permissions,
        reveal_bank=field_visible(current.policy, FieldClass.BANK, SensitiveResource.BANK_ACCOUNT),
    )
