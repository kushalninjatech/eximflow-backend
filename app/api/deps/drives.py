"""#332 drives: cloud drives (ADR 0418)

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import (
    DB,
    approval_settings,
    get_composio_client,
    get_document_record_service,
    get_subject_access,
    get_tenant_context,
)
from app.clients.composio.base import ComposioClient
from app.clients.drives.base import DriveClients
from app.clients.drives.factory import get_drive_clients as _drive_clients
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.approval import ApprovalRepositories
from app.repositories.drive import DriveRepositories
from app.repositories.reliability import OutboxRepository
from app.services.approval_service import ApprovalService
from app.services.document_record_service import DocumentRecordService
from app.services.drive_service import DriveService, DriveSettings
from app.services.subject_access import SubjectAccess


def get_drive_clients() -> DriveClients:
    """Overridden in tests with an in-memory drive."""
    return _drive_clients()


def get_drive_service(
    db: AsyncSession = DB,
    ctx: TenantContext = Depends(get_tenant_context),
    access: SubjectAccess = Depends(get_subject_access),
    composio: ComposioClient = Depends(get_composio_client),
    drives: DriveClients = Depends(get_drive_clients),
) -> DriveService:
    settings = get_settings()
    return DriveService(
        ctx,
        DriveRepositories.on(db),
        approvals=ApprovalService(ctx, ApprovalRepositories.on(db), settings=approval_settings()),
        approval_rows=ApprovalRepositories.on(db).approvals,
        outbox=OutboxRepository(db),
        audit=AuditRepository(db),
        events=EventRepository(db),
        access=access,
        composio=composio,
        drives=drives,
        settings=DriveSettings(
            auth_configs=settings.composio_auth_configs,
            callback_url=settings.composio_callback_url,
            document_max_bytes=settings.document_max_bytes,
        ),
    )


def get_drive_import_service(
    service: DriveService = Depends(get_drive_service),
    documents: DocumentRecordService = Depends(get_document_record_service),
) -> DriveService:
    """The drive service with the normal document upload path (scan, size cap, versions)."""
    return service.with_documents(documents)
