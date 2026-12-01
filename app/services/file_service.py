"""Files on any record (W-07, ADR 0075).

A file is a document (stored, scanned, versioned and rendered by `DocumentService`) linked to a
record with an optional label. Documents that name a shipment, sales order or purchase order in
their own columns (ADR 0040) are listed as that record's files too. A file uploaded here is an
attachment: it is not given a trade-document subject column, so it never enters required-document
or check logic by accident (typed trade documents are uploaded through `POST /documents`).
Unlinking archives the link; the document itself stays.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Protocol

from app.core import clock, copy
from app.core.access_policy import cost_documents_visible
from app.core.constants import AuditAction
from app.core.document_constants import DocumentStatus
from app.core.exceptions import ConflictError, NotFoundError
from app.core.subjects import SubjectType
from app.core.tenancy import TenantContext
from app.models.file_link import FileLink
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.records import FileLinkRepository
from app.schemas.document import DocumentUploadMeta, UploadedFile
from app.schemas.pagination import Page
from app.schemas.records import FileLinkCreate, FileLinkUpdate, FileRead
from app.services.document_service import DocumentService
from app.services.subject_access import SubjectAccess


class _DocumentLike(Protocol):
    @property
    def id(self) -> uuid.UUID: ...
    @property
    def document_type_code(self) -> str: ...
    @property
    def status(self) -> str: ...
    @property
    def doc_number(self) -> str | None: ...
    @property
    def version(self) -> int: ...
    @property
    def is_current(self) -> bool: ...
    @property
    def original_filename(self) -> str: ...
    @property
    def mime_type(self) -> str: ...
    @property
    def size_bytes(self) -> int: ...
    @property
    def page_count(self) -> int | None: ...
    @property
    def created_at(self) -> datetime: ...
    @property
    def created_by(self) -> uuid.UUID | None: ...


def _read(
    doc: _DocumentLike, link: FileLink | None, subject_type: SubjectType, subject_id: uuid.UUID
) -> FileRead:
    return FileRead(
        link_id=link.id if link else None,
        via="link" if link else "document",
        subject_type=subject_type,
        subject_id=subject_id,
        label=link.label if link else None,
        document_id=doc.id,
        document_type_code=doc.document_type_code,
        status=DocumentStatus(doc.status),
        doc_number=doc.doc_number,
        version=doc.version,
        is_current=doc.is_current,
        original_filename=doc.original_filename,
        mime_type=doc.mime_type,
        size_bytes=doc.size_bytes,
        page_count=doc.page_count,
        linked_at=link.created_at if link else doc.created_at,
        linked_by=link.created_by if link else doc.created_by,
    )


class FileService:
    def __init__(
        self,
        ctx: TenantContext,
        access: SubjectAccess,
        links: FileLinkRepository,
        documents: DocumentService,
        audit: AuditRepository,
        events: EventRepository,
    ) -> None:
        self._ctx = ctx
        self._access = access
        self._links = links
        self._documents = documents
        self._audit = audit
        self._events = events

    async def list(
        self,
        subject_type: SubjectType,
        subject_id: uuid.UUID,
        *,
        cursor: str | None,
        limit: int | None,
    ) -> Page[FileRead]:
        await self._access.require(subject_type, subject_id)
        rows, next_cursor = await self._links.files_for(
            subject_type.value,
            subject_id,
            cursor=cursor,
            limit=limit,
            hide_cost=not cost_documents_visible(self._access.policy),
        )
        return Page(
            items=[_read(r.document, r.link, subject_type, subject_id) for r in rows],
            next_cursor=next_cursor,
        )

    async def upload(
        self,
        subject_type: SubjectType,
        subject_id: uuid.UUID,
        *,
        label: str | None,
        meta: DocumentUploadMeta,
        file: UploadedFile,
    ) -> tuple[FileRead, bool]:
        """Store the file and attach it; (file, created). The same bytes already attached to
        this record return the existing file (`created` False)."""
        await self._access.require(subject_type, subject_id, write=True)
        self._access.require_kind(SubjectType.DOCUMENT, write=True)
        result = await self._documents.upload(meta, file)
        existing = await self._links.find_live(result.document.id, subject_type.value, subject_id)
        if existing is not None:
            return _read(result.document, existing, subject_type, subject_id), False
        link = await self._link(
            result.document.id, result.document.original_filename, subject_type, subject_id, label
        )
        return _read(result.document, link, subject_type, subject_id), True

    async def link(self, data: FileLinkCreate) -> FileRead:
        await self._access.require(data.subject_type, data.subject_id, write=True)
        await self._access.require(SubjectType.DOCUMENT, data.document_id)
        if await self._links.find_live(data.document_id, data.subject_type.value, data.subject_id):
            raise ConflictError(copy.FILES["already_linked"], details={"code": "already_linked"})
        doc = await self._documents.get(data.document_id)
        link = await self._link(
            doc.id, doc.original_filename, data.subject_type, data.subject_id, data.label
        )
        return _read(doc, link, data.subject_type, data.subject_id)

    async def update(self, link_id: uuid.UUID, data: FileLinkUpdate) -> FileRead:
        link = await self._require(link_id)
        subject_type = SubjectType(link.subject_type)
        await self._access.require(subject_type, link.subject_id, write=True)
        doc = await self._documents.get(link.document_id)
        if data.label != link.label:
            before = link.label
            link.label = data.label
            link.updated_by = self._ctx.actor_id
            await self._links.flush()
            await self._record(
                link,
                doc.original_filename,
                "file.updated",
                AuditAction.UPDATE,
                {"label": {"from": before, "to": data.label}},
            )
        return _read(doc, link, subject_type, link.subject_id)

    async def unlink(self, link_id: uuid.UUID) -> None:
        link = await self._require(link_id)
        await self._access.require(SubjectType(link.subject_type), link.subject_id, write=True)
        doc = await self._documents.get(link.document_id)
        link.archived_at = clock.now()
        link.updated_by = self._ctx.actor_id
        await self._links.flush()
        await self._record(
            link,
            doc.original_filename,
            "file.unlinked",
            AuditAction.ARCHIVE,
            {"file": {"from": doc.original_filename, "to": None}},
        )

    # ---------------------------------------------------------------- helpers

    async def _require(self, link_id: uuid.UUID) -> FileLink:
        link = await self._links.get_live(link_id, lock=True)
        if link is None:
            raise NotFoundError(copy.FILES["link_not_found"], context={"link_id": str(link_id)})
        return link

    async def _link(
        self,
        document_id: uuid.UUID,
        file_name: str,
        subject_type: SubjectType,
        subject_id: uuid.UUID,
        label: str | None,
    ) -> FileLink:
        link = await self._links.add(
            FileLink(
                tenant_id=self._ctx.tenant_id,
                document_id=document_id,
                subject_type=subject_type.value,
                subject_id=subject_id,
                label=label,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._links.refresh(link)
        await self._record(
            link,
            file_name,
            "file.linked",
            AuditAction.CREATE,
            {"file": {"from": None, "to": file_name}},
        )
        return link

    async def _record(
        self,
        link: FileLink,
        file_name: str,
        event: str,
        action: AuditAction,
        changes: dict[str, dict[str, str | None]],
    ) -> None:
        line = copy.RECORD_EVENT_LINES[event].format(file_name=file_name)
        await self._audit.record(
            self._ctx,
            action=action,
            subject_type=link.subject_type,
            subject_id=link.subject_id,
            summary=line[:500],
            changes=dict(changes),
        )
        await self._events.append(
            self._ctx,
            type=event,
            subject_type=link.subject_type,
            subject_id=link.subject_id,
            payload={
                "link_id": str(link.id),
                "document_id": str(link.document_id),
                "file_name": file_name,
                "label": link.label,
            },
        )
