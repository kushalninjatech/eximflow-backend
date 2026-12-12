"""#350 import lc presentations (ADR 0397 §9)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_approval_service,
    get_current_user,
    get_outgoing_payment_service,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.lc_presentation_received import (
    LCPresentationReceivedRepository,
)
from app.repositories.reliability import TimerRepository
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService
from app.services.lc_presentation_received_service import (
    LCDiscrepancyAcceptanceApplier,
    LCPresentationReceivedService,
)
from app.services.outgoing_payment_service import OutgoingPaymentService


def _lc_presentation_service(
    db: AsyncSession,
    ctx: TenantContext,
    *,
    approvals: ApprovalService | None = None,
    payments: OutgoingPaymentService | None = None,
    actor: CurrentUser | None = None,
) -> LCPresentationReceivedService:
    return LCPresentationReceivedService(
        ctx,
        LCPresentationReceivedRepository(db),
        TimerRepository(db),
        AuditRepository(db),
        EventRepository(db),
        approvals=approvals,
        payments=payments,
        actor=actor,
    )


def _lc_discrepancy_applier(db: AsyncSession, ctx: TenantContext) -> LCDiscrepancyAcceptanceApplier:
    """Applied by the approving person, in the approval's transaction."""
    return LCDiscrepancyAcceptanceApplier(_lc_presentation_service(db, ctx))


def get_lc_presentation_received_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
    payments: OutgoingPaymentService = Depends(get_outgoing_payment_service),
    current: CurrentUser = Depends(get_current_user),
) -> LCPresentationReceivedService:
    return _lc_presentation_service(db, ctx, approvals=approvals, payments=payments, actor=current)
