"""#702 checklist correction note

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_approval_service, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepository
from app.repositories.customs import (
    CustomsChecklistRepository,
    CustomsJobRepository,
    CustomsLookupRepository,
)
from app.repositories.entity import LegalEntityRepository
from app.repositories.identity import TenantRepository
from app.repositories.party import ContactRepository
from app.services.approval_service import ApprovalService
from app.services.customs_correction_note_service import (
    CustomsCorrectionNoteService,
)


def get_customs_correction_note_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    approvals: ApprovalService = Depends(get_approval_service),
) -> CustomsCorrectionNoteService:
    return CustomsCorrectionNoteService(
        ctx,
        CustomsJobRepository(db),
        CustomsChecklistRepository(db),
        CustomsLookupRepository(db),
        ContactRepository(db),
        TenantRepository(db),
        LegalEntityRepository(db),
        ApprovalRepository(db),
        approvals,
        AuditRepository(db),
        EventRepository(db),
    )
