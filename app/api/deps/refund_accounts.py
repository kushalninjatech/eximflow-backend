"""#880 refund account status: the service and its collaborators."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_bank_account_service,
    get_incentive_service,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.company import CompanyBankAccountRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.repositories.payments import IncentiveRepository
from app.services.bank_account_service import BankAccountService
from app.services.incentive_service import IncentiveService
from app.services.refund_account_service import RefundAccountService


def get_refund_account_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    bank: BankAccountService = Depends(get_bank_account_service),
    incentives: IncentiveService = Depends(get_incentive_service),
) -> RefundAccountService:
    """The account read goes through the bank-account service (masking as on every bank route);
    the claims are re-evaluated by the incentive service, in the request's transaction."""
    return RefundAccountService(
        ctx,
        accounts=CompanyBankAccountRepository(db),
        entities=LegalEntityRepository(db),
        tenants=TenantRepository(db),
        claims=IncentiveRepository(db),
        incentives=incentives,
        bank=bank,
        audit=AuditRepository(db),
        events=EventRepository(db),
    )
