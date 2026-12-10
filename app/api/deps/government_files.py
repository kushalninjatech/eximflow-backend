"""#339 government files

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    get_document_service,
    get_file_service,
    get_subject_access,
    get_tenant_context,
)
from app.api.deps.invoice_tax_treatment_and_e_invoice_refe import get_invoice_tax_service
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.compose import ComposeRepositories
from app.repositories.entity import LegalEntityRepository
from app.repositories.gov_file import GovFileRepository
from app.repositories.unit_of_work import UnitOfWork
from app.services.compose.loader import SnapshotLoader
from app.services.document_service import DocumentService
from app.services.file_service import FileService
from app.services.gov_files.inputs import InputAssembler
from app.services.gov_files.service import GovFileService
from app.services.invoice_tax.service import InvoiceTaxService
from app.services.subject_access import SubjectAccess


def get_gov_file_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    documents: DocumentService = Depends(get_document_service),
    files: FileService = Depends(get_file_service),
    invoice_tax: InvoiceTaxService = Depends(get_invoice_tax_service),
) -> GovFileService:
    """Government data files (ADR 0396): drafted from records, responses read back."""
    runs = GovFileRepository(db)
    entities = LegalEntityRepository(db)
    return GovFileService(
        ctx,
        access,
        runs,
        entities,
        InputAssembler(runs, entities, SnapshotLoader(ComposeRepositories.on(db), ctx.tenant_id)),
        documents,
        files,
        invoice_tax,
        UnitOfWork(db),
        AuditRepository(db),
        EventRepository(db),
    )
