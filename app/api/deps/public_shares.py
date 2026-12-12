"""#222 public share view (POR-01): the unauthenticated share page's service."""

from __future__ import annotations

from datetime import timedelta

from fastapi import Depends

from app.api.deps.base import (
    get_object_storage,
    get_queue,
    get_session_factory,
    get_upload_scanner,
)
from app.clients.queue.base import TaskQueue
from app.clients.scanning.base import VirusScanner
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.document import DocumentRepositories
from app.services.document_service import DocumentService, DocumentSettings
from app.services.public_share_service import MAX_URL_TTL, PublicShareService


def get_public_share_service(
    sessions: SessionMaker = Depends(get_session_factory),
    storage: ObjectStorage = Depends(get_object_storage),
    scanner: VirusScanner = Depends(get_upload_scanner),
    queue: TaskQueue = Depends(get_queue),
) -> PublicShareService:
    """No user: the service opens its own system and tenant sessions (the webhook pattern)."""
    settings = get_settings()
    ttl = min(timedelta(seconds=settings.document_signed_url_ttl_s), MAX_URL_TTL)

    def documents(ctx: TenantContext, repos: DocumentRepositories) -> DocumentService:
        # The link's own rules picked the document already; nothing here is hidden by role.
        return DocumentService(
            ctx,
            repos,
            storage,
            scanner,
            queue,
            DocumentSettings(
                max_bytes=settings.document_max_bytes,
                signed_url_ttl=ttl,
                api_prefix=settings.api_v1_prefix,
            ),
            costs_visible=True,
            finance_visible=False,
        )

    return PublicShareService(sessions, storage, documents)
