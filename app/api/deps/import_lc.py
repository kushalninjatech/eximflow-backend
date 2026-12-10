"""#349 import lc (ADR 0397)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_approval_service,
    get_current_user,
    get_letter_of_credit_service,
)
from app.core.tenancy import TenantContext
from app.repositories.letter_of_credit import LCTradeRepository
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService
from app.services.import_lc_service import ImportLCService, LCApplicationApplier
from app.services.letter_of_credit_service import LetterOfCreditService


def _lc_application_applier(db: AsyncSession, ctx: TenantContext) -> LCApplicationApplier:
    """Applied by the approving person, in the approval's transaction."""
    return LCApplicationApplier(get_letter_of_credit_service(db, ctx))


def get_lc_member_service(
    service: LetterOfCreditService = Depends(get_letter_of_credit_service),
    current: CurrentUser = Depends(get_current_user),
) -> LetterOfCreditService:
    """The LC service checking the member's permissions per LC role (ADR 0397 §6)."""
    return service.for_member(current.permissions)


def get_import_lc_service(
    db: AsyncSession = DB,
    lcs: LetterOfCreditService = Depends(get_lc_member_service),
    approvals: ApprovalService = Depends(get_approval_service),
) -> ImportLCService:
    return ImportLCService(lcs, LCTradeRepository(db), approvals)
