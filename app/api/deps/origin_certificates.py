"""#317 origin certificates (ADR 0359)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.origin_certificate import (
    OriginCertificateLineRepository,
    OriginCertificateLookups,
    OriginCertificateRepository,
)
from app.repositories.shipment import ShipmentRepositories
from app.services.origin_certificate_service import (
    OriginCertificateRepositories,
    OriginCertificateService,
)
from app.services.shipments.coordinator import ShipmentCoordinator
from app.services.shipments.signals import TrackSignals


def get_origin_certificate_service(
    db: AsyncSession = DB, ctx: TenantContext = Depends(get_tenant_context)
) -> OriginCertificateService:
    """Issuing a certificate re-derives the shipment's tracks through the coordinator."""
    return OriginCertificateService(
        ctx,
        OriginCertificateRepositories(
            certificates=OriginCertificateRepository(db),
            lines=OriginCertificateLineRepository(db),
            lookups=OriginCertificateLookups(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        shipment_facts=TrackSignals(
            ShipmentCoordinator(ctx, ShipmentRepositories.from_session(db))
        ),
    )
