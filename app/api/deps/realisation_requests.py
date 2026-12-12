"""#283 realisation requests (ADR 0375)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    _amounts_visible,
    _payment_parts,
    get_approval_service,
    get_compose_service,
    get_current_user,
    get_numbering_service,
    get_shipping_bills,
    get_tenant_context,
)
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepository
from app.repositories.compose import GeneratedDocumentRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import PartyRepository
from app.repositories.realisation_request import RealisationRequestRepository
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService
from app.services.compose_service import ComposeService
from app.services.invoice_lifecycle_service import InvoiceLifecycleService
from app.services.realisation_request_service import (
    RealisationRequestRepositories,
    RealisationRequestService,
)
from app.services.realisation_service import RealisationService
from app.services.receivables_service import ReceivablesService


async def get_realisation_request_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    compose: ComposeService = Depends(get_compose_service),  # --- #291
    approvals: ApprovalService = Depends(get_approval_service),  # --- #291
) -> RealisationRequestService:
    """Extension, write-off and reduction requests: finance data, recorded only. An approved
    write-off or reduction books credit notes through the invoice-note service (ADR 0102); an
    approved extension moves realisation deadlines through the realisation service."""
    repos, lookups, signals = _payment_parts(db, ctx)
    numbering = await get_numbering_service(db, ctx)
    receivables = ReceivablesService(
        ctx,
        repos,
        lookups,
        numbering,
        amounts_visible=_amounts_visible(current),
        signals=signals,
    )
    return RealisationRequestService(
        ctx,
        RealisationRequestRepositories(
            requests=RealisationRequestRepository(db),
            tenants=TenantRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
            parties=PartyRepository(db),  # --- #291
            generated=GeneratedDocumentRepository(db),  # --- #291
            approvals=ApprovalRepository(db),  # --- #291
        ),
        numbering,
        InvoiceLifecycleService(ctx, repos, lookups, numbering, receivables, signals),
        RealisationService(
            ctx,
            repos,
            lookups,
            amounts_visible=True,
            signals=signals,
            shipping_bills=get_shipping_bills(db, ctx),
        ),
        drafter=compose,  # --- #291
        proposer=approvals,  # --- #291
    )
