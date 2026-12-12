"""#115 export-control API (ADR 0284)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB, _product_records, get_current_user, get_tenant_context
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.country_packs import WorkspaceCountryPackRepository
from app.repositories.document import DocumentRepository
from app.repositories.entity import LegalEntityRepository
from app.repositories.export_controls import (
    EndUserStatementRepository,
    ExportControlClassificationRepository,
    ExportLicenceDrawdownRepository,
    ExportLicenceRepository,
)
from app.repositories.identity import TenantRepository
from app.repositories.quality import QualityLookups
from app.schemas.auth import CurrentUser
from app.services.export_controls.classification_service import (
    ExportControlClassificationService,
)
from app.services.export_controls.licence_service import (
    ExportLicenceRepositories,
    ExportLicenceService,
)


def get_export_control_classification_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExportControlClassificationService:
    """A product's export-control classifications (master data)."""
    return ExportControlClassificationService(
        _product_records(db, ctx),
        ExportControlClassificationRepository(db),
        WorkspaceCountryPackRepository(db),
        TenantRepository(db),
        DocumentRepository(db),
        permissions=current.permissions,
    )


def get_export_licence_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
) -> ExportLicenceService:
    """The export licence register and end-user statements (trade data)."""
    return ExportLicenceService(
        ctx,
        ExportLicenceRepositories(
            licences=ExportLicenceRepository(db),
            drawdowns=ExportLicenceDrawdownRepository(db),
            statements=EndUserStatementRepository(db),
            packs=WorkspaceCountryPackRepository(db),
            tenants=TenantRepository(db),
            entities=LegalEntityRepository(db),
            documents=DocumentRepository(db),
            lookups=QualityLookups(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        ),
        permissions=current.permissions,
    )
