"""#325 legalisation (ADR 0361)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.legalisation import LegalisationRepository
from app.repositories.party_document_requirement import PartyDocumentRequirementRepository
from app.repositories.reliability import TimerRepository
from app.repositories.shipment import ShipmentRepository
from app.repositories.shipment_requirement import ShipmentDocRequirementRepository
from app.services.legalisation_service import (
    LegalisationRepositories,
    LegalisationService,
)


def get_legalisation_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
) -> LegalisationService:
    """Legalisation jobs on a shipment's documents (ADR 0361)."""
    return LegalisationService(
        ctx,
        LegalisationRepositories(
            jobs=LegalisationRepository(db),
            shipments=ShipmentRepository(db),
            rules=PartyDocumentRequirementRepository(db),
            timers=TimerRepository(db),
            requirements=ShipmentDocRequirementRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
    )
